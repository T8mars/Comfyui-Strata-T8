"""Normal multichannel speech workflows use a compatible ASR upload."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from importlib import import_module
import json
import struct
import sys
import threading
import unittest
from unittest import mock

import jsonschema
import numpy as np
import test_speech as fixture
from test_video_audit20_second import MODULE, official_components, official_list

core, nodes, speech = fixture.core, fixture.nodes, fixture.speech


class NineteenthAudit(unittest.TestCase):
    setUp=fixture.SpeechMediaAndTransport.setUp
    client=fixture.SpeechMediaAndTransport.client

    @staticmethod
    def audio(levels):
        samples=np.broadcast_to(np.asarray(levels,dtype=np.float32)[None,:,None],(1,len(levels),8000)).copy()
        return {'waveform':samples,'sample_rate':8000}

    @staticmethod
    def wire(body):
        blob=base64.b64decode(body['data'],validate=True)
        kind,channels,rate,_,_,bits=struct.unpack_from('<HHIIHH',blob,20)
        assert (kind,rate,bits)==(3,8000,32)
        frames=np.frombuffer(blob[44:],dtype='<f4').reshape(-1,channels)
        assert frames.shape[0]==8000 and body['audio_track']==0 and body['end_s']==1
        return channels,body['channel'],frames

    def sent(self, *, selection='mean', audio=None, video=None):
        asr=self.client(settings={'channel':selection})
        with mock.patch.object(core,'Client',return_value=asr):
            result=speech.prepare(self.connection,audio=audio,video=video,start_s=0,end_s=1,enable_asr=True)
        self.assertEqual(result['cues'][0]['id'],'u1')
        self.assertEqual([call.args[0] for call in asr.request.call_args_list],['/v1/asr/settings','/v1/audio/transcribe'])
        return self.wire(asr.request.call_args.args[1])

    def assert_mono(self, packet, expected):
        channels,choice,frames=packet
        self.assertEqual((channels,choice),(1,'mean'))
        np.testing.assert_array_equal(frames[:,0],expected)

    def test_r11_eight_channel_audio_upload_uses_the_single_mixed_track(self):
        values=[.125,.25,.375,.5,.625,.75,.875,1.]
        self.assert_mono(self.sent(audio=self.audio(values)),np.float32(.5625))

    def test_r12_mean_uses_all_four_tracks_and_retains_the_exact_waveform(self):
        audio=self.audio([.375,.25,.5,.125])
        audio['waveform'][0,3,100:200]=-.375
        expected=np.full(8000,.3125,dtype=np.float32)
        expected[100:200]=.1875
        self.assert_mono(self.sent(audio=audio),expected)

    def test_r13_multichannel_right_selects_second_channel_before_upload(self):
        self.assert_mono(self.sent(audio=self.audio([.25,.75,-.5,.125,.0625,.5]),selection='right'),np.float32(.75))

    def test_r14_multichannel_left_selects_first_channel_before_upload(self):
        self.assert_mono(self.sent(audio=self.audio([-.25,.75,-.5,.125,.0625]),selection='left'),np.float32(-.25))

    def test_r15_stereo_keeps_the_existing_compatible_wire_selection(self):
        channels,selection,frames=self.sent(audio=self.audio([.25,.75]),selection='right')
        self.assertEqual((channels,selection),(2,'right'))
        np.testing.assert_array_equal(frames,np.broadcast_to([.25,.75],(8000,2)))

    def test_r16_centred_multichannel_zero_mean_does_not_post_asr(self):
        asr=self.client(settings={'channel':'mean'})
        with mock.patch.object(core,'Client',return_value=asr):
            report=speech.prepare(self.connection,audio=self.audio([.5,-.5,.25,-.25]),enable_asr=True,start_s=0,end_s=1)
        self.assertEqual((report['status'],report['cues']),('silence',[]))
        self.assertEqual([call.args[0] for call in asr.request.call_args_list],['/v1/asr/settings'])

    def test_r17_preselected_file_channel_is_not_reselected_on_the_wire(self):
        asr=self.client(settings={'channel':'right','audio_track':1})
        pcm=np.full(8000,.625,dtype=np.float32)
        with mock.patch.object(core,'Client',return_value=asr), \
             mock.patch.object(fixture.nodes.video_tools,'official_type',return_value='VideoFromFile'), \
             mock.patch.object(speech,'extract_video_audio',return_value=(pcm,8000,{'clock':'input'})) as decode:
            speech.prepare(self.connection,video=object(),enable_asr=True,start_s=0,end_s=1)
        self.assertEqual(decode.call_args.args[-1]['channel'],'right')
        self.assertEqual(decode.call_args.args[-1]['audio_track'],1)
        self.assert_mono(self.wire(asr.request.call_args.args[1]),pcm)

    def test_r18_official_component_audio_uses_the_same_multichannel_selection(self):
        video,types=official_components(fixture.fixture.images(8))
        video.get_components().audio=self.audio([.25,.75,.5])
        with mock.patch.dict(sys.modules,{MODULE:types}):
            self.assert_mono(self.sent(video=video,selection='right'),np.float32(.75))

    def test_r19_official_list_final_audio_retains_its_own_mix(self):
        video,types=official_list()
        video.complete_audio=self.audio([.125,.25,.375,.5])
        with mock.patch.dict(sys.modules,{MODULE:types}), \
             mock.patch.object(speech,'extract_video_audio',side_effect=AssertionError('do not decode child tracks')):
            self.assert_mono(self.sent(video=video),np.float32(.3125))

    def test_r20_loopback_decodes_standard_mono_and_returns_one_aligned_transcript(self):
        decoded=[]
        media=import_module(nodes.__package__+'.speech_media')
        class ASR(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def reply(self,status,body):
                raw=json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def do_GET(self):
                self.reply(200,{'settings':{'device':'cpu','channel':'right','offset_ms':125},
                    'capabilities':{'supported':True}})
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                raw=base64.b64decode(req['data'],validate=True)
                # Exercise the ordinary mono transport and only then pass it
                # to the local decoder; no model/runtime inference is used.
                if struct.unpack_from('<H',raw,22)[0]!=1 or req['channel']!='mean':
                    self.reply(422,{'error':{'message':'expected the selected mono track'}})
                    return
                audio=media.extract(io.BytesIO(raw),channel='mean')
                decoded.append((self.path,audio['pcm'][8000],len(audio['pcm'])))
                self.reply(200,{'contract_version':1,'timeline':'input','status':'complete',
                    'cues':[{'id':'loopback','start_s':.25,'end_s':.5,'text':'received'}]})
        server=ThreadingHTTPServer(('127.0.0.1',0),ASR)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        core.save_profile('wire',{'mode':'external','url':f'http://127.0.0.1:{server.server_port}'})
        text,timed,srt=nodes.StrataSpeechTranscribe().run(core.Connection('wire'),enable_asr=True,start_s=4,
            duration_s=1,audio_offset_s=4,audio=self.audio([.125,.625,.25,.5,.375,.75,.125,.875]))
        self.assertEqual(text,'received')
        self.assertEqual(decoded,[('/v1/audio/transcribe',.625,16000)])
        self.assertEqual(json.loads(timed)['cues'][0]['start_s'],4.375)
        self.assertIn('00:00:04,375 --> 00:00:04,625',srt)
