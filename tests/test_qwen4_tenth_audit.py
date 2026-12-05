"""Tenth pass: atomic clear, delayed embedded audio and ASR preflight."""
from fractions import Fraction
import importlib
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import numpy as np

import test_speech as fixture

core, speech = fixture.core, fixture.speech
progress = importlib.import_module(core.__package__+'.video_progress')
media = importlib.import_module(core.__package__+'.speech_media')
KEY = 'a'*64
CONFIG = {'fixture':True}
STAGE = {'stage':1}
ANSWER = {'text':'original visible evidence'}


class TenthAudit(unittest.TestCase):
    setUp = fixture.SpeechMediaAndTransport.setUp
    asr = fixture.SpeechMediaAndTransport.client

    def bound_saved(self):
        client = mock.Mock()
        client.request.return_value = {'runtime_context':'b'*64}
        journal = progress.Journal(KEY,CONFIG)
        journal.bind(self.status,client,lambda:None)
        journal.record(STAGE,ANSWER)
        journal.commit()
        return journal,client

    def test_r11_offline_clear_preserves_existing_progress(self):
        old,client=self.bound_saved()
        before=old.path.read_bytes()
        client.request.side_effect=core.StrataError('offline while reading capabilities')
        clear=progress.Journal(KEY,CONFIG,clear=True)
        with self.assertRaisesRegex(core.StrataError,'offline'):
            clear.bind(self.status,client,lambda:None)
        self.assertTrue(old.path.exists(),'transport failure erased healthy progress')
        self.assertEqual(old.path.read_bytes(),before)
        self.assertTrue(clear.clear_on_bind)

    def test_r12_incompatible_clear_preserves_existing_progress(self):
        old,client=self.bound_saved()
        before=old.path.read_bytes()
        client.request.return_value={'runtime_context':'too short'}
        clear=progress.Journal(KEY,CONFIG,clear=True)
        with self.assertRaisesRegex(core.StrataError,'fingerprint'):
            clear.bind(self.status,client,lambda:None)
        self.assertTrue(old.path.exists(),'invalid capability response erased healthy progress')
        self.assertEqual(old.path.read_bytes(),before)
        self.assertTrue(clear.clear_on_bind)

    def test_r13_cancel_after_capabilities_preserves_existing_progress(self):
        old,client=self.bound_saved()
        before=old.path.read_bytes()
        clear=progress.Journal(KEY,CONFIG,clear=True)
        ready=False
        def response(*args,**kwargs):
            nonlocal ready
            ready=True
            return {'runtime_context':'b'*64}
        def check():
            if ready:raise InterruptedError('cancelled after readiness reply')
        client.request.side_effect=response
        with self.assertRaisesRegex(InterruptedError,'cancelled'):
            clear.bind(self.status,client,check)
        self.assertEqual(old.path.read_bytes(),before)
        self.assertTrue(clear.clear_on_bind)

    def test_r14_successful_clear_accepts_a_new_runtime_and_new_generation(self):
        old,client=self.bound_saved()
        client.request.return_value={'runtime_context':'c'*64}
        clear=progress.Journal(KEY,{'different':1},clear=True)
        clear.bind(self.status,client,lambda:None)
        self.assertFalse(old.path.exists())
        self.assertIsNone(clear.get(STAGE))
        clear.record(STAGE,{'text':'newly generated'});clear.commit()
        reopened=progress.Journal(KEY,{'different':1})
        reopened.bind(self.status,client,lambda:None)
        self.assertEqual(reopened.get(STAGE),{'text':'newly generated'})

    def cuda_profile(self):
        core.save_profile('test',{'mode':'external','url':'http://127.0.0.1:18402','allow_lifecycle':True,'same_gpu':True})

    @staticmethod
    def antiphase():
        return {'waveform':np.stack([np.ones(16000,np.float32),-np.ones(16000,np.float32)])[None,...],
                'sample_rate':16000}

    def test_r15_silent_stereo_downmix_keeps_vision_models_resident(self):
        self.cuda_profile()
        client=self.asr(settings={'device':'cuda','channel':'mean'})
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(speech,'asr_gpu_handoff') as handoff:
            result=speech.prepare(self.connection,audio=self.antiphase(),enable_asr=True,start_s=0,end_s=1)
        self.assertEqual(result['status'],'silence')
        self.assertEqual([call.args[0] for call in client.request.call_args_list],['/v1/asr/settings'])
        handoff.assert_not_called()

    def test_r16_right_only_of_antiphase_stereo_still_uses_selected_track(self):
        self.cuda_profile()
        client=self.asr(settings={'device':'cuda','channel':'right'})
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(speech,'asr_gpu_handoff') as handoff:
            result=speech.prepare(self.connection,audio=self.antiphase(),enable_asr=True,start_s=0,end_s=1)
        self.assertEqual(result['status'],'complete')
        self.assertEqual([call.args[0] for call in client.request.call_args_list],['/v1/asr/settings','/v1/status','/v1/audio/transcribe'])
        self.assertEqual(client.request.call_args.args[1]['channel'],'right')
        handoff.assert_called_once()

    def test_r17_invalid_asr_timing_correction_fails_before_gpu_or_transcribe(self):
        self.cuda_profile()
        client=self.asr(settings={'device':'cuda','offset_ms':3.5})
        with (mock.patch.object(core,'Client',return_value=client),
              mock.patch.object(speech,'asr_gpu_handoff') as handoff,
              self.assertRaisesRegex(core.StrataError,'timing correction')):
            speech.prepare(self.connection,audio=self.antiphase(),enable_asr=True,start_s=0,end_s=1)
        self.assertEqual([call.args[0] for call in client.request.call_args_list],['/v1/asr/settings'])
        handoff.assert_not_called()

    def test_r18_valid_negative_correction_keeps_input_timing_and_clips_at_zero(self):
        response=fixture.timed()
        response['cues'][0].update(start_s=0,end_s=.6)
        client=self.asr(settings={'offset_ms':-350,'channel':'left'},returned=response)
        with mock.patch.object(core,'Client',return_value=client):
            result=speech.prepare(self.connection,audio=self.antiphase(),enable_asr=True,start_s=.25,end_s=1.25)
        self.assertEqual(result['timeline'],'input')
        self.assertEqual(result['cues'][0]['start_s'],0)
        self.assertAlmostEqual(result['cues'][0]['end_s'],.5)
        # The shared import path uses the same original input clock. Keep the
        # overlapping words if advancing the subtitle track crosses zero.
        source={'status':'completed','text':'start kept','audio_samples_16k':16000,
                'segments':[{'text':'start','start_sample':0,'end_sample':1600},
                            {'text':'kept','start_sample':3200,'end_sample':11200}]}
        imported=speech.contract.from_confucius(source,origin_s=-.35)
        self.assertEqual([cue['text'] for cue in imported['cues']],['kept'])
        self.assertEqual(imported['cues'][0]['start_s'],0)
        self.assertAlmostEqual(imported['cues'][0]['end_s'],.35)
        self.assertEqual(imported['time_correction'],{'clipped_cues':1,'dropped_cues':1})


    def delayed_file(self):
        import av
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        file=Path(tmp.name)/'delayed.mkv'
        with av.open(str(file),'w') as dest:
            v=dest.add_stream('mpeg4',rate=10);v.width=32;v.height=32;v.pix_fmt='yuv420p'
            a=dest.add_stream('pcm_s16le',rate=16000,layout='mono')
            for i in range(40):
                vf=av.VideoFrame.from_ndarray(np.zeros((32,32,3),dtype=np.uint8),format='rgb24')
                vf.pts=i
                for packet in v.encode(vf):dest.mux(packet)
                if 20<=i<30:
                    af=av.AudioFrame.from_ndarray(np.full((1,1600),5000,dtype=np.int16),format='s16',layout='mono')
                    af.sample_rate=16000;af.pts=i*1600;af.time_base=Fraction(1,16000)
                    for packet in a.encode(af):dest.mux(packet)
            for stream in (a,v):
                for packet in stream.encode():dest.mux(packet)
        return file

    def test_r19_delayed_soundtrack_starts_with_silence_not_an_error(self):
        track=media.extract(self.delayed_file(),start_s=0,end_s=.5)
        self.assertEqual((track['status'],track['audio_covered_samples'],track['gap_samples']),('silence',0,8000))
        self.assertEqual(track['source_origin_s'],0)
        self.assertFalse(track['pcm'].any())

    def test_r20_real_soundtrack_keeps_speech_and_trailing_silence_separate(self):
        file=self.delayed_file()
        covered=media.extract(file,start_s=2.25,end_s=2.5)
        self.assertEqual((covered['status'],covered['audio_covered_samples'],covered['gap_samples']),('ready',4000,0))
        self.assertGreater(float(covered['pcm'].min()),0)
        tail=media.extract(file,start_s=3.25,end_s=3.5)
        self.assertEqual((tail['status'],tail['audio_covered_samples'],tail['gap_samples']),('silence',0,4000))
