"""Eleventh local audit: the clip/input/media clocks remain distinct."""
from importlib import import_module
from pathlib import Path
import json
import sys
import types
import unittest
from unittest import mock

import numpy as np
import test_video_nodes as video_fixture
import test_video_audit20_second as adapter_fixture
import test_speech as speech_fixture

core, nodes, video = video_fixture.core, video_fixture.nodes, video_fixture.video
speech = import_module(nodes.__package__ + '.speech')

def transcript(cues, timeline='input'):
    return {'contract_version': 1, 'timeline': timeline, 'status': 'complete',
            'cues': [{'id': identity, 'start_s': start, 'end_s': end, 'text': identity}
                     for identity, start, end in cues]}

class EleventhAudit(unittest.TestCase):
    setUp = video_fixture.VideoLease.setUp

    def trimmed(self):
        # Real PyAV file sampling with an official-object-shaped CPU adapter.
        import av
        movie = Path(self.directory.name) / 'segments.mkv'
        with av.open(str(movie), 'w', format='matroska') as target:
            stream = target.add_stream('ffv1', rate=8)
            stream.width=32; stream.height=24; stream.pix_fmt='yuv420p'
            for i in range(40):
                frame=av.VideoFrame.from_ndarray(np.full((24,32,3),i*3,dtype=np.uint8),format='rgb24')
                frame.pts=i
                for packet in stream.encode(frame):target.mux(packet)
            for packet in stream.encode():target.mux(packet)
        value, cls = adapter_fixture.official_file(movie, duration=2., trim=2.)
        with mock.patch.dict(sys.modules, {adapter_fixture.MODULE:types.SimpleNamespace(VideoFromFile=cls)}):
            frames, manifest = nodes.StrataVideoSample().run(video=value, start_s=.5, end_s=1.5, sampling_fps=4)
        metadata = json.loads(manifest)
        self.assertEqual((metadata['sampling']['start_s'],metadata['sampling']['end_s']),(2.5,3.5))
        self.assertEqual((metadata['coverage']['input_window_start_s'],metadata['coverage']['input_window_end_s']),(.5,1.5))
        self.assertEqual([f['timestamp_s'] for f in metadata['frames']],[0,.25,.5,.75])
        cls.get_components.assert_not_called()
        return frames, manifest

    def analyze(self, *, frames=None, manifest=None, imported=None, audio=None, mode='frames',
                asr_response=None, frames_per_segment=8, clock_event_end=None):
        if frames is None: frames, manifest = self.trimmed()
        client=mock.Mock(); observations=[]; asr=[]
        def response(path, body=None, **_):
            if path == '/v1/status':
                return {**self.status, 'capabilities': {'video': {'contract_version':1,'modes':['frames','native']}}}
            if path == '/v1/asr/settings':
                return {'settings': {'device': 'cpu'}, 'capabilities': {'supported': True}}
            if path == '/v1/audio/transcribe':
                asr.append(body); return asr_response
            if path != '/v1/chat/completions': raise AssertionError(path)
            content=body['messages'][-1]['content']
            value=video_fixture.result()
            value['dialogue']=[]
            if isinstance(content,list):
                evidence=json.loads(content[0]['text'])['frames']
                dialogue=json.loads(content[1]['text'].split('\n',1)[1])['cues']
                observations.append((evidence,dialogue,content))
                if dialogue:value['dialogue']=[{'cue_ids':[cue['id'] for cue in dialogue],'observation':'supplied text'}]
                if clock_event_end is not None:
                    value['events']=[{'description':'observed','evidence_frames':[evidence[0]['index']],
                                      'start_s':evidence[0]['timestamp_s'],'end_s':clock_event_end}]
            else:
                payload=json.loads(content)
                ids=list(dict.fromkeys(identity for segment in payload['segments'] for row in segment['dialogue'] for identity in row['cue_ids']))
                if ids:value['dialogue']=[{'cue_ids':ids,'observation':'merged'}]
            return video_fixture.completion(value)
        client.request.side_effect=response
        with mock.patch.object(core,'Client',return_value=client),mock.patch.object(core,'cleanup') as clean:
            value=nodes.StrataVideoAnalyze().run(self.connection,frames,manifest,mode=mode,
                audio=audio,enable_asr=audio is not None,
                timed_transcript=json.dumps(imported) if imported is not None else '',
                frames_per_segment=frames_per_segment)
        clean.assert_called_once()
        return json.loads(value['result'][1]),observations,asr

    def test_r11_trimmed_sampled_subtitles_belong_to_the_input_video(self):
        out,observations,asr=self.analyze(imported=transcript([('in-trimmed-video',.55,.7),('in-original-movie',2.55,2.7)]))
        self.assertEqual([cue['id'] for cue in observations[0][1]],['in-trimmed-video'])
        self.assertEqual(out['analysis']['dialogue'][0]['cue_ids'],['in-trimmed-video'])
        self.assertFalse(asr)

    def test_r12_trimmed_sampled_audio_uses_only_the_selected_input_waveform(self):
        source=speech_fixture.SpeechMediaAndTransport.audio()
        source['waveform'][:,:,:8000]=0
        out,observations,asr=self.analyze(audio=source,asr_response=transcript([('recognized',.125,.375)]))
        self.assertEqual(len(asr),1,'a valid connected input AUDIO became spurious silence')
        self.assertEqual((asr[0]['start_s'],asr[0]['end_s']),(0,1))
        self.assertEqual(out['speech']['audio_mapping']['audio_offset_s'],0)
        self.assertEqual([(cue['id'],cue['start_s'],cue['end_s']) for cue in observations[0][1]],
                         [('recognized',.625,.875)])

    def test_r13_trimmed_selected_window_subtitles_are_projected_once(self):
        _,observations,_=self.analyze(imported=transcript([('relative',.125,.375)],'selected_window'))
        self.assertEqual([(cue['start_s'],cue['end_s']) for cue in observations[0][1]],[(.625,.875)])

    def test_r14_trimmed_multi_stage_dialogue_is_not_attributed_to_adjacent_frames(self):
        out,observations,_=self.analyze(imported=transcript([('first',.8125,.9375),('second',1.0625,1.1875)]),
                                         frames_per_segment=2)
        self.assertEqual([[cue['id'] for cue in stage[1]] for stage in observations],[['first'],['second']])
        self.assertEqual(out['analysis']['dialogue'][0]['cue_ids'],['first','second'])

    def test_r15_legacy_image_batches_keep_their_sampling_clock(self):
        sample=video.sample_input(images=video_fixture.images(8),fps=4,start_s=.5,end_s=1.5,sampling_fps=4,max_frames=4)
        frames,manifest=video.tensor_result(sample)
        self.assertNotIn('input_window_start_s',json.loads(manifest)['coverage'])
        _,observations,_=self.analyze(frames=frames,manifest=manifest,imported=transcript([('image-audio',.75,.9)]))
        self.assertEqual([cue['id'] for cue in observations[0][1]],['image-audio'])

    def test_r16_invalid_input_clock_mapping_fails_before_encoding_or_transport(self):
        frames,text=self.trimmed()
        for name in ('missing-end','wrong-span','frame-clock-disagrees','boolean-end'):
            value=json.loads(text)
            if name=='missing-end':del value['coverage']['input_window_end_s']
            if name=='wrong-span':value['coverage']['input_window_end_s']=2.5
            if name=='frame-clock-disagrees':value['frames'][0]['input_timestamp_s']=.75
            if name=='boolean-end':value['coverage']['input_window_end_s']=True
            with self.subTest(case=name),mock.patch.object(core,'Client') as client, \
                    mock.patch.object(core,'encode_images') as encode:
                with self.assertRaisesRegex(core.StrataError,'input'):
                    nodes.StrataVideoAnalyze().run(self.connection,frames,json.dumps(value),
                              timed_transcript=json.dumps(transcript([('words',.75,.9)])))
                encode.assert_not_called()
                client.assert_not_called()

    def test_r17_trimmed_dialogue_anchor_snaps_to_the_cited_visual_frame(self):
        out,_,_=self.analyze(imported=transcript([('anchor',.525,.625)]),clock_event_end=.125)
        self.assertEqual([(event['start_s'],event['end_s']) for event in out['analysis']['events']],[(0,0)])

    def automatic(self, cues, *, start, end, offset_ms, placement=0):
        helper=speech_fixture.SpeechMediaAndTransport
        client=helper.client(self,returned=transcript(cues),settings={'offset_ms':offset_ms})
        with mock.patch.object(core,'Client',return_value=client):
            return speech.prepare(self.connection,audio=helper.audio(),enable_asr=True,
                                  start_s=start,end_s=end,audio_offset_s=placement)

    def test_r18_automatic_negative_correction_preserves_in_range_text_and_reports_loss(self):
        data=self.automatic([('drop',0,.125),('clip',.25,.75),('keep',.75,1)],
                            start=0,end=1,offset_ms=-500)
        self.assertEqual([(cue['id'],cue['start_s'],cue['end_s']) for cue in data['cues']],
                         [('clip',0,.25),('keep',.25,.5)])
        self.assertEqual(data['time_correction'],{'clipped_cues':1,'dropped_cues':1})
        self.assertIs(data['requires_review'],True)

    def test_r19_automatic_late_correction_preserves_origin_and_reports_24h_boundary(self):
        data=self.automatic([('clip',.125,.5),('drop',.5,.75)],
                            start=86399.25,end=86400,placement=86399.25,offset_ms=500)
        self.assertEqual([(cue['id'],cue['start_s'],cue['end_s']) for cue in data['cues']],
                         [('clip',86399.875,86400)])
        self.assertEqual(data['time_correction'],{'clipped_cues':1,'dropped_cues':1})
        self.assertIs(data['requires_review'],True)

    def test_r20_native_frames_keep_original_pts_and_unclipped_speech_needs_no_correction_note(self):
        _,observations,_=self.analyze(mode='native',imported=transcript([('input-dialogue',.625,.875)]))
        native=next(part for part in observations[0][2] if part['type']=='strata_video')
        self.assertEqual(native['metadata']['time_origin_s'],2.5)
        self.assertEqual(native['frames'][0]['source_timestamp_s'],2.5)
        self.assertEqual(native['frames'][0]['timestamp_s'],0)
        self.assertEqual([cue['id'] for cue in observations[0][1]],['input-dialogue'])
        data=self.automatic([('uncut',.125,.75)],start=.125,end=1.,offset_ms=0)
        self.assertNotIn('time_correction',data)
        self.assertEqual(data['cues'][0]['start_s'],.25)
