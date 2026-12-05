"""CPU fixtures for independently audited node audio and checkpoint boundaries."""
import base64
import importlib
import io
from fractions import Fraction
from pathlib import Path
import struct
import types
import unittest
from unittest import mock

import numpy as np
import test_video_nodes as fixture
import test_speech as sf

nodes, core, video = fixture.nodes, fixture.core, fixture.video
speech = sf.speech
media = importlib.import_module(core.__package__ + '.speech_media')
progress = importlib.import_module(core.__package__ + '.video_progress')


class Qwen4SixthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def audio(self, value=1, channels=1, rate=8000):
        return {'waveform': np.full((1, channels, 16), value, dtype=np.float32), 'sample_rate': rate}

    def remote(self, *, settings=None, supported=True):
        result={'contract_version':1,'timeline':'input','status':'no_speech','cues':[]}
        return sf.SpeechMediaAndTransport.client(self, returned=result, settings=settings, supported=supported)

    def component(self, audio):
        cls=type('ComponentMedia', (), {'get_components':lambda self:self.__dict__['_VideoFromComponents__components']})
        minute=cls()
        minute.__dict__['_VideoFromComponents__components']=types.SimpleNamespace(audio=audio)
        return minute

    def composite(self, audio):
        return types.SimpleNamespace(videos=[object()],complete_audio=audio,_VideoFromList__buffer=None)

    def verify_8k_wav(self, remote):
        self.assertEqual(remote.request.call_args.args[0],'/v1/audio/transcribe')
        wav=base64.b64decode(remote.request.call_args.args[1]['data'])
        self.assertEqual(struct.unpack_from('<I',wav,24)[0],8000)
        self.assertEqual(len(wav)-44,48)

    def test_r11_embedded_component_uses_actual_audio_rate_budget(self):
        remote=self.remote()
        with mock.patch.object(video,'official_type',return_value='VideoFromComponents'), \
             mock.patch.object(speech,'MAX_PCM_BYTES',64), mock.patch.object(core,'Client',return_value=remote):
            result=speech.prepare(self.connection,video=self.component(self.audio()),enable_asr=True,end_s=.0015)
        self.assertEqual(result['status'],'no_speech')
        self.verify_8k_wav(remote)

    def test_r12_composite_override_audio_budget_does_not_read_video_components(self):
        remote=self.remote()
        with mock.patch.object(video,'official_type',return_value='VideoFromList'), \
             mock.patch.object(video,'file_source',side_effect=AssertionError('unused embedded audio file')), \
             mock.patch.object(speech,'MAX_PCM_BYTES',64), mock.patch.object(core,'Client',return_value=remote):
            result=speech.prepare(self.connection,video=self.composite(self.audio()),enable_asr=True,end_s=.0015)
        self.assertEqual(result['audio_mapping']['clock'],'composite_complete_audio')
        self.verify_8k_wav(remote)

    def test_r13_invalid_component_waveform_fails_before_profile_read(self):
        with mock.patch.object(video,'official_type',return_value='VideoFromComponents'), \
             mock.patch.object(core,'read_profile',side_effect=AssertionError('unexpected profile read')) as profile:
            with self.assertRaisesRegex(core.StrataError,'NaN or infinity'):
                speech.prepare(self.connection,video=self.component(self.audio(value=np.nan)),enable_asr=True,end_s=.0015)
        profile.assert_not_called()

    def test_r14_right_channel_of_mono_fails_before_cuda_access(self):
        remote=self.remote(settings={'channel':'right','device':'cuda'})
        with mock.patch.object(core,'Client',return_value=remote), \
             mock.patch.object(speech,'authorize_cuda',side_effect=AssertionError('unexpected CUDA authorization')) as cuda:
            with self.assertRaisesRegex(core.StrataError,'right audio channel does not exist'):
                speech.prepare(self.connection,audio=self.audio(),enable_asr=True,end_s=.0015)
        cuda.assert_not_called()
        self.assertEqual([call.args[0] for call in remote.request.call_args_list],['/v1/asr/settings'])

    def test_r15_silent_selected_channel_short_circuits_model_and_upload(self):
        remote=self.remote(settings={'channel':'right','device':'cuda'},supported=False)
        audio=self.audio(channels=2)
        audio['waveform'][0,1]=0
        with mock.patch.object(core,'Client',return_value=remote):
            result=speech.prepare(self.connection,audio=audio,enable_asr=True,end_s=.0015)
        self.assertEqual((result['status'],result['cues']),('silence',[]))
        self.assertEqual([c.args[0] for c in remote.request.call_args_list],['/v1/asr/settings'])
        self.assertEqual(audio['waveform'][0,0,0],1)

    def test_r16_paragraph_dialogue_exports_without_accidental_subtitle_blocks(self):
        report={'contract_version':1,'timeline':'input','status':'complete','cues':[
            {'id':'u1','text':'第一句\n\n  \n第二句','start_s':0,'end_s':.5},
            {'id':'u2','text':'末句','start_s':.6,'end_s':.9}]}
        restored=speech.contract.subtitle_text(speech.srt(report))
        self.assertEqual([c['text'] for c in restored['cues']],['第一句\n第二句','末句'])
        self.assertEqual(report['cues'][0]['text'],'第一句\n\n  \n第二句')

    def soundtrack(self):
        import av
        path=Path(core.HOME)/'node-audio-cursor.mp4'
        with av.open(str(path),'w') as container:
            v=container.add_stream('libx264',rate=10);v.width=32;v.height=32;v.pix_fmt='yuv420p'
            a=container.add_stream('aac',rate=8000);a.layout='mono'
            for i in range(10):
                frame=av.VideoFrame.from_ndarray(np.zeros((32,32,3),dtype=np.uint8),format='rgb24')
                frame.pts=i;frame.time_base=Fraction(1,10)
                for packet in v.encode(frame):container.mux(packet)
                sound=av.AudioFrame.from_ndarray(np.full((1,800),.25,dtype=np.float32),format='fltp',layout='mono')
                sound.sample_rate=8000;sound.time_base=Fraction(1,8000);sound.pts=i*800
                for packet in a.encode(sound):container.mux(packet)
            for stream in (v,a):
                for packet in stream.encode():container.mux(packet)
        return io.BytesIO(path.read_bytes())

    def test_r17_real_av_speech_decode_restores_shared_video_position(self):
        source=self.soundtrack()
        source.seek(9)
        with mock.patch.object(video,'official_type',return_value='VideoFromFile'), \
             mock.patch.object(video,'file_source',return_value=({},None,source)):
            pcm,rate,evidence=speech.extract_video_audio(object(),.05,.20,{})
        self.assertEqual(rate,16000)
        self.assertEqual(evidence['window_start_s'],.05)
        self.assertGreater(np.abs(pcm).max(),.1)
        self.assertEqual(source.tell(),9)

    def test_r18_interrupted_decode_does_not_leave_caller_media_advanced(self):
        source=io.BytesIO(b'dummy test bytes')
        source.seek(3)
        def interrupted(source,**options):
            source.seek(0,io.SEEK_END)
            raise InterruptedError('mock cooperative cancellation')
        with mock.patch.object(video,'official_type',return_value='VideoFromFile'), \
             mock.patch.object(video,'file_source',return_value=({},None,source)), \
             mock.patch.object(video,'metadata_guard',return_value=2.), \
             mock.patch.object(media,'extract',side_effect=interrupted):
            with self.assertRaises(InterruptedError):
                speech.extract_video_audio(object(),0,.5,{})
        self.assertEqual(source.tell(),3)

    def test_r19_expiry_during_accounting_does_not_drop_accepted_stage(self):
        journal=progress.Journal('a'*64,{'current':True})
        other=journal.directory/('b'*64+'.json')
        other.write_text('old record')
        journal.record({'stage':'finished'},{'answer':'accepted'})
        original=Path.stat
        def racing(p,*args,**kwargs):
            if p==other:
                other.unlink(missing_ok=True)
                raise FileNotFoundError('another local workflow removed an expired checkpoint')
            return original(p,*args,**kwargs)
        with mock.patch.object(Path,'stat',new=racing):
            journal.commit()
        self.assertEqual(progress.Journal(journal.key,{'current':True}).value['responses'],journal.value['responses'])
        self.assertEqual(len(journal.value['responses']),1)

    def test_r20_genuine_quota_rejection_still_keeps_committed_bytes(self):
        journal=progress.Journal('a'*64,{'quota':True})
        journal.record({'stage':1},{'answer':'accepted'})
        journal.commit()
        original=journal.path.read_bytes()
        journal.record({'stage':2},{'answer':'larger next answer'})
        with mock.patch.object(progress,'MAX_TOTAL',1):
            with self.assertRaisesRegex(core.StrataError,'storage is full'):
                journal.commit()
        self.assertEqual(original,journal.path.read_bytes())
        self.assertEqual(len(journal.pending),1)
