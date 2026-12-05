"""Independent CPU and transcript regressions after the fourth local audit."""
import io
import json
from pathlib import Path
import unittest
from unittest import mock

import numpy as np
import test_video_nodes as fixture
import test_speech as speech_fixture

core, nodes, video = fixture.core, fixture.nodes, fixture.video
speech = speech_fixture.speech


class Qwen4FifthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def buffer(self):
        from tools.test_strata_video import write_video
        path = Path(core.HOME)/'before-seek.mp4'
        write_video(path, [i/10 for i in range(20)], rate=10)
        return io.BytesIO(path.read_bytes())

    def test_r11_container_metadata_reads_at_zero_and_preserves_existing_cursor(self):
        source = self.buffer()
        source.seek(len(source.getvalue()))
        position = source.tell()
        self.assertEqual(video.metadata_guard(source), 2.)
        self.assertEqual(source.tell(), position)
        self.assertEqual(video.metadata_guard(source), 2.)
        self.assertEqual(source.tell(), position)

    def test_r12_repeated_windows_on_one_buffer_keep_actual_separate_pts(self):
        source = self.buffer()
        source_type = type('VideoFromFile', (), {'get_stream_source': lambda self: source})
        media = source_type()
        media.__dict__['_VideoFromFile__file'] = source
        first = video.file_adapter(media,start_s=0,end_s=1,sampling_fps=2,
                                   max_frames=2,max_pixels=65536,cancel=lambda:None)
        second = video.file_adapter(media,start_s=1,end_s=2,sampling_fps=2,
                                    max_frames=2,max_pixels=65536,cancel=lambda:None)
        self.assertEqual([f['source_timestamp_s'] for f in first.manifest['frames']],[0.,.5])
        self.assertEqual([f['source_timestamp_s'] for f in second.manifest['frames']],[1.,1.5])

    def audio_client(self, *, returned=None, settings=None):
        obj = speech_fixture.SpeechMediaAndTransport()
        obj.status = self.status
        return obj.client(returned=returned,settings=settings)

    def test_r13_nonfinite_selected_audio_fails_before_profile_or_service_access(self):
        audio = {'waveform': np.full((1,1,32),np.nan,dtype=np.float32),'sample_rate':8000}
        with mock.patch.object(core,'read_profile',side_effect=AssertionError('service profile read before local audio validation')) as read:
            with self.assertRaisesRegex(core.StrataError,'NaN or infinity'):
                speech.prepare(self.connection,audio=audio,enable_asr=True,start_s=0,end_s=.004)
        read.assert_not_called()

    def test_r14_upload_budget_for_attached_audio_uses_actual_rate_and_channels(self):
        audio = {'waveform': np.ones((1,1,16),dtype=np.float32),'sample_rate':8000}
        empty={'contract_version':1,'timeline':'input','status':'no_speech','cues':[]}
        client=self.audio_client(returned=empty)
        with mock.patch.object(speech,'MAX_PCM_BYTES',64), mock.patch.object(core,'Client',return_value=client):
            result=speech.prepare(self.connection,audio=audio,enable_asr=True,start_s=0,end_s=.0015)
        self.assertEqual(result['status'],'no_speech')
        request=client.request.call_args.args[1]
        import base64,struct
        wav=base64.b64decode(request['data'])
        self.assertEqual(struct.unpack_from('<I',wav,24)[0],8000)
        self.assertEqual(len(wav)-44,48)

    def test_r15_srt_represents_small_positive_intervals_and_roundtrips(self):
        source={'contract_version':1,'timeline':'input','status':'complete','cues':[
            {'id':'u1','start_s':.10002,'end_s':.10003,'text':'短对白'},
            {'id':'u2','start_s':86399.9998,'end_s':86400.,'text':'到午夜'}]}
        subtitle=speech.srt(source)
        self.assertIn('00:00:00,100 --> 00:00:00,101',subtitle)
        self.assertIn('23:59:59,999 --> 24:00:00,000',subtitle)
        restored=speech.contract.subtitle_text(subtitle)
        self.assertEqual([c['text'] for c in restored['cues']],['短对白','到午夜'])

    def test_r16_manual_positive_timing_shift_clips_at_permitted_input_day(self):
        value={'contract_version':1,'timeline':'input','status':'complete','cues':[
            {'id':'cross','start_s':.1,'end_s':.8,'text':'overlaps'},
            {'id':'after','start_s':.6,'end_s':.9,'text':'next day'}]}
        client=self.audio_client(returned=value,settings={'offset_ms':500})
        audio={'waveform':np.ones((1,1,16000),dtype=np.float32),'sample_rate':16000}
        with mock.patch.object(core,'Client',return_value=client):
            output=speech.prepare(self.connection,audio=audio,enable_asr=True,
                start_s=86399,end_s=86400,audio_offset_s=86399)
        self.assertEqual([cue['id'] for cue in output['cues']],['cross'])
        self.assertAlmostEqual(output['cues'][0]['start_s'],86399.6)
        self.assertEqual(output['cues'][0]['end_s'],86400.)
        self.assertEqual(client.request.call_args.args[1]['offset_ms'],0)

    def dialogue_merge(self, legacy=False, *, force_omitted_citation=False):
        seen=[]
        cues=[]
        for index in range(56):
            start=(index//28)*2+(index%28)*.06
            cues.append({'id':f'c{index:02}','start_s':start,'end_s':start+.03,
                         'text':'密集对白内容'*50})
        timed=json.dumps({'contract_version':1,'timeline':'input','status':'complete','cues':cues},ensure_ascii=False)
        client=mock.Mock()
        def respond(path,body=None,**kwargs):
            if path=='/v1/status':return self.status
            self.assertEqual(path,'/v1/chat/completions')
            content=body['messages'][-1]['content']
            value=fixture.result('observation' if isinstance(content,list) else 'final')
            if isinstance(content,list):
                block=next(item['text'] for item in content if item.get('text','').startswith('Timed dialogue evidence:\n'))
                rows=json.loads(block.split('\n',1)[1])['cues']
                value['dialogue']=[{'cue_ids':[c['id']],'observation':'matches evidence'} for c in rows]
            else:
                self.assertLessEqual(len(content.encode('utf-8')),12000)
                record=json.loads(content)
                seen.append(record)
                rows=record['speech_evidence']['cues']
                selected={cue['id'] for cue in rows}
                for segment in record['segments']:
                    inherited={i for row in segment['dialogue'] for i in row['cue_ids']}
                    self.assertLessEqual(inherited,selected)
                omitted=set(c['id'] for c in cues)-selected
                ids=[min(omitted)] if force_omitted_citation and omitted else [c['id'] for c in rows[:2]]
                value['dialogue']=[{'cue_ids':[i],'observation':'summary'} for i in ids]
            return fixture.completion(value)
        client.request.side_effect=respond
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup'):
            if legacy:
                images,manifest=nodes.StrataVideoSample().run(images=fixture.images(4),fps=1,
                     sampling_fps=1,max_frames=4)
                result=nodes.StrataVideoAnalyze().run(self.connection,images,manifest,frames_per_segment=2,
                    timed_transcript=timed)
            else:
                result=nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(4),fps=1,
                     sampling_fps=1,frames_per_segment=2,timed_transcript=timed)
        return json.loads(result['result'][1]),seen

    def test_r17_dense_dialogue_throughput_keeps_raw_cues_and_bounded_synthesis(self):
        result, requests = self.dialogue_merge()
        self.assertEqual(len(result['speech']['cues']),56)
        self.assertEqual([len(v['dialogue']) for v in result['segments']],[28,28])
        self.assertTrue(requests[-1]['merge_note'])
        self.assertTrue(requests[-1]['speech_evidence']['cues'])
        self.assertGreater(requests[-1]['speech_evidence']['omitted_cues'],0)

    def test_r18_sampled_dialogue_throughput_retains_all_original_observations(self):
        result, requests = self.dialogue_merge(legacy=True)
        self.assertEqual(len(result['speech']['cues']),56)
        self.assertEqual([len(v['dialogue']) for v in result['segments']],[28,28])
        self.assertEqual(result['analysis']['report'],'final')
        self.assertGreater(requests[-1]['speech_evidence']['omitted_cues'],0)

    def test_r19_omitted_cues_cannot_be_fabricated_in_bounded_final_summary(self):
        with self.assertRaisesRegex(nodes.StructuredOutputError,'unknown or out-of-stage cue'):
            self.dialogue_merge(force_omitted_citation=True)

    def test_r20_attached_stereo_budget_rejects_before_profile_or_network(self):
        audio={'waveform':np.ones((1,2,16),dtype=np.float32),'sample_rate':8000}
        # 12 frames at 8 kHz, two channels = 96 B. A wrong mono estimate
        # would pass the 64 B cap even though the emitted WAV would exceed it.
        with mock.patch.object(speech,'MAX_PCM_BYTES',64), \
             mock.patch.object(core,'read_profile',side_effect=AssertionError('profile read before PCM rejection')) as read:
            with self.assertRaisesRegex(core.StrataError,'upload budget'):
                speech.prepare(self.connection,audio=audio,enable_asr=True,start_s=0,end_s=.0015)
        read.assert_not_called()
