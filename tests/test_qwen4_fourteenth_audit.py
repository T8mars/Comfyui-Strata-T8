"""Resume through Comfy refresh; keep long AUDIO timeouts inside the HTTP contract."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import struct
import threading
import unittest
from unittest import mock

import jsonschema  # Import native extension before the fixture patches sys.modules.
import test_video_nodes as fixture
import test_video_progress as saved_fixture
from test_speech import speech

core, nodes = fixture.core, fixture.nodes


class FourteenthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp
    client = saved_fixture.Progress.client
    cached_client = saved_fixture.Progress.cached_client
    run_saved = saved_fixture.Progress.run_saved

    def resume_after_refresh(self, **labels):
        first, progress = self.cached_client(fail_after=2)
        with self.assertRaises(InterruptedError):
            self.run_saved(first, refresh=1, **labels)
        self.assertEqual(len(progress), 2)
        ready, calls = self.cached_client()
        output = self.run_saved(ready, refresh=2, **labels)
        info = json.loads(output['result'][4])['checkpoint']
        self.assertEqual(info['reused_requests'], 2)
        self.assertEqual(len(calls), 7)  # 6 visual windows + 3 merge stages total, with two reused.
        self.assertEqual(len(list((core.HOME/'video-progress').glob('*.json'))), 1)
        self.assertTrue(all('refresh' not in request for request in calls))

    def test_r11_named_progress_resumes_after_refresh(self):
        self.resume_after_refresh(progress_key='editing-task')

    def test_r12_automatic_progress_resumes_after_refresh(self):
        self.resume_after_refresh()

    def test_r13_real_generation_changes_still_require_new_named_progress(self):
        first, _ = self.cached_client()
        self.run_saved(first, progress_key='edited-task', temperature=.25)
        ready, calls = self.cached_client()
        with self.assertRaisesRegex(core.StrataError, 'analysis options changed'):
            self.run_saved(ready, progress_key='edited-task', temperature=.75)
        self.assertEqual(calls, [])

    def test_r14_clear_progress_still_forces_fresh_generation(self):
        first, calls = self.cached_client()
        before = self.run_saved(first, progress_key='editing', refresh=1)
        fresh, new_calls = self.cached_client()
        after = self.run_saved(fresh, progress_key='editing', refresh=2, clear_progress=True)
        old = json.loads(before['result'][4])['checkpoint']
        new = json.loads(after['result'][4])['checkpoint']
        self.assertEqual(new['id'], old['id'])
        self.assertEqual(new['reused_requests'], 0)
        self.assertEqual(new_calls, calls)
        self.assertTrue(new_calls)

    def test_r15_refresh_of_completed_auto_task_reuses_every_stage(self):
        first, first_calls = self.cached_client()
        before = json.loads(self.run_saved(first)['result'][4])['checkpoint']
        ready, calls = self.cached_client()
        after = json.loads(self.run_saved(ready, refresh=1)['result'][4])['checkpoint']
        self.assertEqual(before['id'], after['id'])
        self.assertEqual(after['reused_requests'], len(first_calls))
        self.assertEqual(calls, [])

    def asr(self, duration, *, expected_upload=True, fail_upload=False):
        import numpy as np
        packets, timeouts = [], []
        config = {'settings': {'device':'cpu'}, 'capabilities': {'supported':True}}
        answer = {'contract_version':1, 'timeline':'input', 'status':'complete',
                  'cues':[{'id':'u1','start_s':0,'end_s':.125,'text':'dialogue'}]}
        error = {'error':{'code':'processing_queued','message':'fixture declined the transcription'}}
        # Exercise the production Client's validation, serialization, and response
        # dispatch. Mock only the transport, and don't repeat a 46 MB WAV encode.
        sock = mock.Mock()
        sock.settimeout.side_effect = timeouts.append
        call = mock.Mock(sock=sock)
        def request(method, path, payload, headers):
            packets.append((method,path,json.loads(payload) if payload else None))
        call.request.side_effect = request
        def reply():
            transcription = packets[-1][1]=='/v1/audio/transcribe'
            failing = transcription and fail_upload
            payload = json.dumps(error if failing else answer if transcription else config).encode()
            return mock.Mock(status=503 if failing else 200,
                             length=len(payload), getheaders=lambda:[('Content-Length',str(len(payload)))],
                             read=lambda _:payload)
        call.getresponse.side_effect = reply
        audio = {'sample_rate':8000, 'waveform':np.ones((1,1,8000),dtype=np.float32)}
        def encoder(array, rate):
            self.assertEqual(rate, 8000)
            self.assertEqual(array.shape, (1,round(duration*rate)))
            speech.pcm_budget(array.shape[-1],array.shape[0])
            return b'fixture wav content'
        with mock.patch.object(core.http.client,'HTTPConnection',return_value=call), \
             mock.patch.object(speech,'wav_bytes',side_effect=encoder) as encoded:
            run=lambda: nodes.StrataSpeechTranscribe().run(self.connection, enable_asr=True,
                                                              duration_s=duration, audio=audio)
            if not expected_upload:
                with self.assertRaisesRegex(core.StrataError,'upload budget'):
                    run()
                encoded.assert_not_called()
            elif fail_upload:
                with self.assertRaisesRegex(core.StrataError,'HTTP 503 processing_queued: fixture declined'):
                    run()
            else:
                text, asr_json, subtitles=run()
                self.assertEqual(text,'dialogue')
                self.assertEqual(json.loads(asr_json)['timeline'],'input')
                self.assertIn('00:00:00,000 --> 00:00:00,125',subtitles)
        self.assertEqual([p[1] for p in packets],
                         ['/v1/asr/settings','/v1/audio/transcribe'] if expected_upload else [])
        if expected_upload:
            self.assertEqual(packets[-1][2]['end_s'],duration)
            self.assertEqual(packets[-1][2]['start_s'],0)
        return timeouts

    def test_r16_long_mono_still_uploads_when_timeout_would_exceed_http_limit(self):
        import numpy as np
        received=[]
        count=1450*8000

        class ASR(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def respond(self,value):
                data=json.dumps(value).encode()
                self.send_response(200)
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                received.append(self.path)
                self.respond({'settings':{'device':'cpu'},'capabilities':{'supported':True}})

            def do_POST(self):
                length=int(self.headers['Content-Length'])
                prefix=self.rfile.read(80)
                remaining,tail=length-len(prefix),b''
                while remaining:
                    part=self.rfile.read(min(remaining, 1024**2))
                    if not part:
                        break
                    remaining-=len(part)
                    tail=(tail[-128:]+part[-128:])[-128:]
                received.append((self.path,length,remaining,prefix,tail))
                self.respond({'contract_version':1,'timeline':'input','status':'complete',
                              'cues':[{'id':'real-wire','start_s':0,'end_s':.125,'text':'received'}]})

        server=ThreadingHTTPServer(('127.0.0.1',0),ASR)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        core.save_profile('wire',{'mode':'external','url':f'http://127.0.0.1:{server.server_port}'})
        waveform=np.broadcast_to(np.float32(.125),(1,1,count))
        text,_,srt=nodes.StrataSpeechTranscribe().run(core.Connection('wire'), enable_asr=True,
            duration_s=1450, audio={'sample_rate':8000,'waveform':waveform})
        self.assertEqual(text,'received')
        self.assertIn('00:00:00,000 --> 00:00:00,125',srt)
        self.assertEqual(received[0],'/v1/asr/settings')
        path,length,remaining,prefix,tail=received[1]
        self.assertEqual(path,'/v1/audio/transcribe')
        self.assertEqual(remaining,0)
        self.assertLess(length,64*1024**2)
        self.assertIn(b'"end_s": 1450.0',tail)
        wav_head=base64.b64decode(prefix.split(b'"')[3][:60])
        self.assertEqual(struct.unpack_from('<4sI4s',wav_head),(b'RIFF',36+count*4,b'WAVE'))
        self.assertEqual(struct.unpack_from('<I',wav_head,24)[0],8000)
        self.assertEqual(struct.unpack_from('<I',wav_head,40)[0],count*4)

    def test_r17_exact_http_timeout_boundary_is_accepted(self):
        self.assertEqual(self.asr(1440)[-1],86400)

    def test_r18_short_audio_keeps_duration_based_timeout_and_minimum(self):
        for seconds, timeout in ((2,180),(4,240)):
            with self.subTest(seconds=seconds):
                self.assertEqual(self.asr(seconds)[-1],timeout)

    def test_r19_sample_upload_budget_still_rejects_oversize_before_transport(self):
        self.assertEqual(self.asr(1573,expected_upload=False),[])

    def test_r20_long_audio_still_reports_the_actual_service_failure(self):
        self.assertEqual(self.asr(1450,fail_upload=True)[-1],86400)


if __name__=='__main__':
    unittest.main()
