"""Fresh transport, lease identity, profile and retained-progress checks."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

import test_nodes as fixture
from test_audit_round2 import idle_status

core, nodes = fixture.core, fixture.nodes
progress = importlib.import_module(core.__package__+'.video_progress')


class Qwen4EighthAudit(unittest.TestCase):
    setUp = fixture.OwnedProcesses.setUp

    def loopback(self, statuses, completion, *, lifecycle=False):
        requests = []
        position = iter(statuses)
        recent = statuses[-1]
        def send(handler, value):
            data = json.dumps(value).encode()
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Content-Length', str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                requests.append(self.path)
                send(self, next(position, recent))
            def do_POST(self):
                requests.append(self.path)
                self.rfile.read(int(self.headers['Content-Length']))
                send(self, completion if self.path.endswith('/chat/completions') else {'status':'unloaded'})
        http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        core.save_profile('audit', {'mode':'external','url':f'http://127.0.0.1:{http.server_port}',
                                    'allow_lifecycle':lifecycle,'timeout_s':2,'cleanup_timeout_s':.6})
        return core.Connection('audit'), requests

    def answer(self, **fields):
        return {'choices':[{'message':{'content':'good answer'}}], **fields}

    def test_r11_late_replacement_after_answer_is_not_unloaded(self):
        conn, paths = self.loopback([idle_status(instance_id='original',model='same family'),
                                     idle_status(instance_id='replacement',model='same family')], self.answer(), lifecycle=True)
        with self.assertRaisesRegex(core.StrataError, 'service identity changed'):
            nodes.StrataText().run(conn, 'fixture')
        self.assertEqual(paths, ['/v1/status','/v1/chat/completions','/v1/status'])
        # Replacement during preparatory same-GPU cleanup must not cause
        # another attempt in finally, nor any GPU setup.
        core.save_profile('audit', {'mode':'external','url':'http://127.0.0.1:1',
                                    'allow_lifecycle':True,'same_gpu':True})
        client = mock.Mock()
        client.request.side_effect = [idle_status(instance_id='original',loaded=True),
                                      idle_status(instance_id='replacement',loaded=True)]
        with mock.patch.object(core,'Client',return_value=client), \
                mock.patch.object(core,'gpu_handoff') as handoff:
            with self.assertRaisesRegex(core.StrataError, 'service identity changed'):
                nodes.StrataText().run(conn, 'fixture')
        handoff.assert_not_called()
        self.assertEqual([call.args[0] for call in client.request.call_args_list], ['/v1/status','/v1/status'])

    def test_r12_replacement_between_unload_and_confirmation_cannot_be_stopped(self):
        first = idle_status(instance_id='first',model='fixture')
        next_service = idle_status(instance_id='second',model='fixture',loaded=True)
        client, manager = mock.Mock(), mock.Mock()
        client.request.side_effect = [first, {'status':'unloaded'}, next_service] + [next_service]*20
        with self.assertRaisesRegex(core.StrataError, 'service identity changed'):
            core.cleanup(client, {'cleanup_timeout_s':.12}, manager, None)
        manager.stop.assert_not_called()
        self.assertEqual([call.args[0] for call in client.request.call_args_list],
                         ['/v1/status','/v1/unload','/v1/status'])

    def test_r13_legacy_identity_omission_retains_successful_cleanup(self):
        status = idle_status(model='legacy')
        status.pop('instance_id',None)
        conn, paths = self.loopback([status], self.answer(), lifecycle=True)
        self.assertEqual(nodes.StrataText().run(conn,'fixture')[0], 'good answer')
        self.assertEqual(paths, ['/v1/status','/v1/chat/completions','/v1/status','/v1/unload','/v1/status'])

    def test_r14_error_inside_200_cannot_publish_convincing_choices(self):
        conn, paths = self.loopback([idle_status()], self.answer(
            error={'type':'fixture_error','message':'upstream generation failed'}))
        stage = mock.Mock()
        stage.get.return_value = None
        with self.assertRaisesRegex(core.StrataError, 'error inside a successful HTTP response'):
            core.generate_video_pipeline(conn, [nodes.request('fixture')], lambda *_:None, stage_cache=stage)
        stage.record.assert_not_called()
        stage.commit.assert_not_called()
        self.assertEqual(paths, ['/v1/status','/v1/chat/completions'])

    def test_r15_optional_null_error_metadata_does_not_reject_usable_text(self):
        conn, _ = self.loopback([idle_status()], self.answer(error=None))
        self.assertEqual(nodes.StrataText().run(conn,'fixture')[0], 'good answer')

    def journal(self, identity='a'):
        stage = progress.Journal(identity*64, {'fixture':True})
        stage.record({'stage':1},{'evidence':'accepted stage'})
        stage.commit()
        return stage

    def test_r16_old_filesystem_stamp_does_not_discard_live_progress(self):
        original=self.journal()
        then=time.time()-2*86400
        os.utime(original.path,(then,then))
        fresh=progress.Journal('a'*64,{'fixture':True})
        self.assertEqual(fresh.value['responses'],original.value['responses'])
        self.assertTrue(fresh.path.is_file())

    def test_r17_concurrently_cleared_own_checkpoint_is_a_clean_start(self):
        original=self.journal()
        read=Path.read_text
        def concurrent(path,*args,**kwargs):
            if path==original.path:
                path.unlink()
                raise FileNotFoundError('another fixture worker just cleared this journal')
            return read(path,*args,**kwargs)
        with mock.patch.object(Path, 'read_text', new=concurrent):
            fresh=progress.Journal('a'*64,{'fixture':True})
        self.assertEqual(fresh.value['responses'],{})
        fresh.record({'stage':2},{'evidence':'new stage'})
        fresh.commit()
        self.assertTrue(fresh.path.is_file())

    def test_r18_expanded_loopback_ipv6_is_accepted_and_canonical_for_same_gpu(self):
        normalized=core.normalize_profile({'mode':'external','url':'http://[0:0:0:0:0:0:0:1]:8080/v1',
                                           'same_gpu':True,'allow_lifecycle':True})
        self.assertEqual(normalized['url'],'http://[::1]:8080/v1')

    def test_r19_equivalent_raw_ipv6_profiles_use_same_service_lock(self):
        keys=[]
        @contextmanager
        def lock(key,_check=None):
            keys.append(key)
            yield
        with mock.patch.object(core,'file_lock',new=lock):
            for address in ('http://[0:0:0:0:0:0:0:1]:8080/v1','http://[::1]:8080','http://localhost:8080'):
                with core.service_lock({'mode':'external','url':address},check=None):pass
        self.assertEqual(keys,[keys[-1]]*3)

    def test_r20_non_loopback_ipv6_still_cannot_request_same_gpu(self):
        with self.assertRaisesRegex(core.StrataError,'GPU handoff requires a local service'):
            core.normalize_profile({'mode':'external','url':'http://[::2]:8080',
                                    'same_gpu':True,'allow_lifecycle':True})
