"""Structured reply repair should also handle missing final JSON."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import jsonschema  # Load the Rust extension before test fixture module stubs.
from test_audit_round2 import idle_status
from test_nodes import core, nodes


SCHEMA = {'type':'object', 'required':['answer'], 'properties':{'answer':{'type':'string'}}}
GOOD = '{"answer":"usable"}'
REMINDER = 'Return valid JSON only, matching every required field and its type.'


def completion(content, *, reasoning='', finish='stop', refusal=None, usage=None):
    message={'content':content, 'reasoning_content':reasoning}
    if refusal is not None:
        message['refusal']=refusal
    choice={'message':message}
    if finish is not None:
        choice['finish_reason']=finish
    return {'choices':[choice], 'usage':usage or {'completion_tokens':4}}


class TwentiethAudit(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='Strata structured repair fixture ')
        self.addCleanup(directory.cleanup)
        isolated=mock.patch.object(core,'HOME',Path(directory.name))
        isolated.start()
        self.addCleanup(isolated.stop)
        core.save_profile('audit',{'mode':'external','url':'http://127.0.0.1:8080'})
        self.connection=core.Connection('audit')

    def mock_transport(self, *responses):
        self.posts=[]
        pending=iter(responses)
        def answer(path,body=None,**kwargs):
            if path=='/v1/status':
                return idle_status()
            self.assertEqual(path,'/v1/chat/completions')
            self.posts.append(body)
            value=next(pending)
            if isinstance(value,Exception):
                raise value
            return value
        return mock.patch.object(core,'Client',return_value=mock.Mock(request=mock.Mock(side_effect=answer)))

    def structured(self, retries=1, system=''):
        return nodes.StrataStructured().run(self.connection,'Say hello',schema=json.dumps(SCHEMA),
                                           system=system,repair_attempts=retries)

    def test_r11_whitespace_content_uses_one_requested_repair(self):
        with self.mock_transport(completion('  \n\t'),completion(GOOD)):
            data,shots,texts,usage=self.structured()
        self.assertEqual((json.loads(data),shots,texts,json.loads(usage)),({'answer':'usable'},[],[],{'completion_tokens':4}))
        self.assertEqual(len(self.posts),2)
        self.assertEqual(self.posts[0]['messages'],[{'role':'user','content':'Say hello'}])
        self.assertEqual(self.posts[1]['messages'],[{'role':'system','content':REMINDER},{'role':'user','content':'Say hello'}])

    def test_r12_reasoning_without_json_uses_repair_with_the_same_schema(self):
        with self.mock_transport(completion(None,reasoning='Thinking only'),completion(GOOD,usage={'completion_tokens':7})):
            data,_,_,usage=self.structured()
        self.assertEqual(json.loads(data),{'answer':'usable'})
        self.assertEqual(json.loads(usage),{'completion_tokens':7})
        self.assertEqual(self.posts[0]['response_format'],self.posts[1]['response_format'])
        self.assertEqual(self.posts[0]['model'],self.posts[1]['model'])

    def test_r13_second_repair_does_not_repeat_the_system_reminder(self):
        with self.mock_transport(completion(''),completion(None),completion(GOOD)):
            data,_,_,_=self.structured(2,'Use plain language.')
        self.assertEqual(json.loads(data),{'answer':'usable'})
        self.assertEqual(len(self.posts),3)
        self.assertEqual(self.posts[0]['messages'][0]['content'],'Use plain language.')
        self.assertEqual([p['messages'][0]['content'] for p in self.posts[1:]],['Use plain language.\n'+REMINDER]*2)

    def test_r14_repair_exhaustion_stops_after_selected_limit(self):
        with self.mock_transport(completion(''),completion(' '),completion(None)):
            with self.assertRaisesRegex(core.StructuredServiceError,'no final JSON'):
                self.structured(2)
        self.assertEqual(len(self.posts),3)

    def test_r15_repair_disabled_reports_structured_blank_without_retry(self):
        with self.mock_transport(completion('',finish=None)):
            with self.assertRaisesRegex(core.StructuredServiceError,'no final JSON'):
                self.structured(0)
        self.assertEqual(len(self.posts),1)

    def test_r16_free_text_still_reports_missing_answer_without_retry(self):
        with self.mock_transport(completion(None,reasoning='Thinking only')):
            with self.assertRaisesRegex(core.StrataError,'no final answer') as caught:
                nodes.StrataText().run(self.connection,'Say hello')
        self.assertNotIsInstance(caught.exception,core.StructuredServiceError)
        self.assertEqual(len(self.posts),1)

    def test_r17_non_text_content_is_protocol_error_not_repairable_blank(self):
        with self.mock_transport(completion([])):
            with self.assertRaisesRegex(core.StrataError,'text/reasoning/usage types') as caught:
                self.structured(2)
        self.assertNotIsInstance(caught.exception,core.StructuredServiceError)
        self.assertEqual(len(self.posts),1)

    def test_r18_explicit_refusal_or_filter_does_not_trigger_repair(self):
        for value in (completion(None,refusal='Request declined'),completion(None,finish='content_filter')):
            with self.subTest(value=value),self.mock_transport(value):
                with self.assertRaises(core.StrataError) as caught:
                    self.structured(2)
            self.assertNotIsInstance(caught.exception,core.StructuredServiceError)
            self.assertEqual(len(self.posts),1)

    def test_r19_empty_video_summary_does_not_trigger_length_specific_retry(self):
        request=nodes.request('Summarize the clip')
        request['response_format']={'type':'json_schema','json_schema':{'name':'video_summary','schema':SCHEMA}}
        with self.mock_transport(completion('')),mock.patch.object(core,'interrupted') as stop:
            next_stage=mock.Mock()
            shorter=mock.Mock()
            with self.assertRaisesRegex(core.StrataError,'no final (answer|JSON)'):
                core.generate_video_pipeline(self.connection,[request],next_stage,shorter_summary=shorter)
        next_stage.assert_not_called()
        shorter.assert_not_called()
        self.assertTrue(stop.called)
        self.assertEqual(len(self.posts),1)

    def test_r20_actual_loopback_http_repairs_a_blank_structured_reply(self):
        payloads=[]
        class Server(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def reply(self,obj):
                body=json.dumps(obj).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def do_GET(self):
                if self.path!='/v1/status':
                    return self.send_error(404)
                self.reply(idle_status())
            def do_POST(self):
                if self.path!='/v1/chat/completions':
                    return self.send_error(404)
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                payloads.append(body)
                self.reply(dict(completion(None,reasoning='No final JSON yet') if len(payloads)==1 else
                                completion(GOOD,usage={'completion_tokens':8}),model=body['model']))
        server=ThreadingHTTPServer(('127.0.0.1',0),Server)
        self.addCleanup(server.server_close)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,5)
        self.addCleanup(server.shutdown)
        core.save_profile('audit',{'mode':'external','url':f'http://127.0.0.1:{server.server_port}'})
        data,_,_,usage=self.structured()
        self.assertEqual(len(payloads),2)
        self.assertTrue(all(body['stream'] is False for body in payloads))
        self.assertEqual([body['messages'][-1]['content'] for body in payloads],['Say hello']*2)
        self.assertEqual(payloads[1]['messages'][0]['content'],REMINDER)
        self.assertEqual(json.loads(data),{'answer':'usable'})
        self.assertEqual(json.loads(usage),{'completion_tokens':8})
