"""Fresh connection and structured-completion boundaries for the Qwen4 node."""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest import mock

import test_nodes as fixture
from test_audit_round2 import idle_status

core, nodes = fixture.core, fixture.nodes
SCHEMA = {'type':'object','required':['answer'],'properties':{'answer':{'type':'string'}}}
SCHEMA_TEXT = json.dumps(SCHEMA)
PROMPT = 'Preserve this exact user message.\nDo not edit it.'
RESULT = [('{"answer":"kept"}','','{}')]


def completion(content='{"answer":"kept"}', **choice_fields):
    return {'choices':[{'message':{'content':content},**choice_fields}]}


class Qwen4SeventhAudit(unittest.TestCase):
    setUp = fixture.OwnedProcesses.setUp

    def loopback(self, replies, *, lifecycle=False, name='test'):
        observed=[]
        remaining=iter(replies)
        def respond(handler, data):
            payload=json.dumps(data).encode()
            handler.send_response(200)
            handler.send_header('Content-Type','application/json')
            handler.send_header('Content-Length',str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                observed.append((self.path,None))
                respond(self,idle_status(model='fixture-original'))
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                observed.append((self.path,body))
                respond(self,next(remaining) if self.path=='/v1/chat/completions' else {'status':'unloaded'})
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        core.save_profile(name,{'mode':'external','url':f'http://127.0.0.1:{server.server_port}',
            'allow_lifecycle':lifecycle,'timeout_s':2,'cleanup_timeout_s':1})
        return core.Connection(name),observed

    def test_r11_empty_system_repair_preserves_user_prompt_bytes(self):
        snapshots=[]
        def run(_connection,requests):
            snapshots.append(copy.deepcopy(requests[0]))
            return [('not json','','{}')] if len(snapshots)==1 else RESULT
        with mock.patch.object(core,'generate',side_effect=run):
            answer=nodes.StrataStructured().run(core.Connection('test'),PROMPT,schema=SCHEMA_TEXT,repair_attempts=1)
        self.assertEqual(json.loads(answer[0]),{'answer':'kept'})
        self.assertEqual(snapshots[0]['messages'],[{'role':'user','content':PROMPT}])
        messages=snapshots[1]['messages']
        self.assertEqual([msg['role'] for msg in messages],['system','user'])
        self.assertEqual(messages[-1]['content'],PROMPT)
        self.assertIn('Return valid JSON only',messages[0]['content'])

    def test_r12_second_schema_repair_does_not_repeat_or_mutate_prior_messages(self):
        observed=[];before=[]
        def run(_connection,requests):
            observed.append(requests[0]);before.append(copy.deepcopy(requests[0]))
            return [('not json','','{}')] if len(observed)<3 else RESULT
        with mock.patch.object(core,'generate',side_effect=run):
            nodes.StrataStructured().run(core.Connection('test'),PROMPT,schema=SCHEMA_TEXT,system='Original rule',repair_attempts=2)
        self.assertEqual(observed,before)
        self.assertEqual([row['messages'][0]['content'].count('Return valid JSON only') for row in before],[0,1,1])
        self.assertTrue(all(row['messages'][-1]['content']==PROMPT for row in before))
        self.assertTrue(all(row['response_format']==before[0]['response_format'] for row in before))

    def test_r13_actual_http_valid_json_with_length_is_not_a_complete_structured_answer(self):
        conn,calls=self.loopback([completion(finish_reason='length')])
        with self.assertRaisesRegex(core.StrataError,'finish_reason=length'):
            nodes.StrataStructured().run(conn,PROMPT,schema=SCHEMA_TEXT)
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/chat/completions'])

    def test_r14_structured_200_length_gets_one_shorter_retry_within_pipeline(self):
        conn,calls=self.loopback([completion(finish_reason='length'),completion(finish_reason='stop')])
        req=nodes.request(PROMPT,response_format={'type':'json_schema','json_schema':{'name':'fixture','schema':SCHEMA}})
        continuations=[]
        done=lambda answers,status:continuations.append((answers,status['model']))
        def shorter(request):
            return dict(request,messages=[{'role':'user','content':'Use a shorter valid answer.'}])
        output=core.generate_pipeline(conn,[req],done,shorter_summary=shorter)
        self.assertEqual(output,RESULT)
        self.assertEqual(continuations,[(RESULT,'fixture-original')])
        sent=[b for p,b in calls if p=='/v1/chat/completions']
        self.assertEqual([b['messages'][0]['content'] for b in sent],[PROMPT,'Use a shorter valid answer.'])
        self.assertEqual(sent[0]['response_format'],sent[1]['response_format'])

    def test_r15_other_structured_nonstop_finishes_do_not_retry(self):
        for i,reason in enumerate(('content_filter','tool_calls',None)):
            with self.subTest(reason=reason):
                conn,calls=self.loopback([completion(finish_reason=reason)],name=f'finish-{i}')
                with self.assertRaisesRegex(core.StrataError,'Structured model response did not complete normally'):
                    nodes.StrataStructured().run(conn,PROMPT,schema=SCHEMA_TEXT,repair_attempts=2)
                self.assertEqual([path for path,_ in calls].count('/v1/chat/completions'),1)

    def test_r16_nonstring_or_blank_success_content_is_rejected_with_precise_reason(self):
        profile={'mode':'external','url':'http://127.0.0.1:8080'}
        for invalid,error in ((0,'Malformed chat completion'),(False,'Malformed chat completion'),
                             ([], 'Malformed chat completion'),(' \r\n\t\u00a0','no final answer')):
            with self.subTest(value=invalid):
                client=mock.Mock()
                client.request.side_effect=[idle_status(),completion(invalid)]
                with mock.patch.object(core,'read_profile',return_value=profile),mock.patch.object(core,'Client',return_value=client):
                    with self.assertRaisesRegex(core.StrataError,error):
                        nodes.StrataText().run(core.Connection('test'),PROMPT)

    def test_r17_actual_http_switch_rejects_other_model_and_does_not_unload_it(self):
        reply={**completion('not from the expected model',finish_reason='stop'),'model':'fixture-replacement'}
        conn,calls=self.loopback([reply],lifecycle=True)
        with self.assertRaisesRegex(core.StrataError,'different model'):
            nodes.StrataText().run(conn,PROMPT)
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/chat/completions'])
        self.assertEqual(calls[1][1]['model'],'fixture-original')

    def test_r18_cross_model_stage_does_not_enter_the_progress_journal(self):
        reply={**completion(finish_reason='stop'),'model':'fixture-replacement'}
        conn,calls=self.loopback([reply])
        req=nodes.request(PROMPT,response_format={'type':'json_schema','json_schema':{'name':'fixture','schema':SCHEMA}})
        journal=mock.Mock();journal.get.return_value=None
        continuation=mock.Mock(return_value=None)
        with self.assertRaisesRegex(core.StrataError,'different model'):
            core.generate_video_pipeline(conn,[req],continuation,stage_cache=journal)
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/chat/completions'])
        journal.record.assert_not_called();journal.commit.assert_not_called();continuation.assert_not_called()

    def test_r19_plain_text_length_can_still_return_its_partial_text(self):
        answer='  Existing partial answer.\n'
        conn,calls=self.loopback([{**completion(answer,finish_reason='length'),'model':'fixture-original'}])
        self.assertEqual(nodes.StrataText().run(conn,PROMPT)[0],answer)
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/chat/completions'])

    def test_r20_exact_model_and_legacy_absent_metadata_remain_compatible(self):
        for i,reply in enumerate(({**completion(finish_reason='stop'),'model':'fixture-original'},completion())):
            with self.subTest(i=i):
                conn,calls=self.loopback([reply],name=f'compat-{i}')
                result=nodes.StrataStructured().run(conn,PROMPT,schema=SCHEMA_TEXT)
                self.assertEqual(json.loads(result[0]),{'answer':'kept'})
                self.assertEqual(calls[1][1]['model'],'fixture-original')
