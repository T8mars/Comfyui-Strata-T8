"""Thirteenth local audit: half-open video and PCM sample-clock alignment."""
from importlib import import_module
import base64
import json
import unittest
from unittest import mock

import jsonschema  # Load the Rust extension before fixture module patches.
import numpy as np
import test_video_nodes as fixture

core, nodes, video = fixture.core, fixture.nodes, fixture.video
speech = import_module(nodes.__package__ + '.speech')


class ThirteenthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def sampled(self, start, end, *, stamps='[0, 0.1, 0.2, 0.3, 0.4, 0.5]',
                strategy='source-index', max_frames=4, sampling_fps=2):
        return video.sample_input(images=fixture.images(len(json.loads(stamps))), fps=10,
                                  timestamps_json=stamps, start_s=start, end_s=end,
                                  sampling_strategy=strategy, max_frames=max_frames,
                                  sampling_fps=sampling_fps)

    def test_r11_original_image_keeps_rounded_start_frame(self):
        sampled = self.sampled(.1+.2, .5)
        self.assertEqual([frame.source_index for frame in sampled.frames], [3, 4])
        self.assertEqual(sampled.manifest['source']['indexed_frame_count'], 2)

    def test_r12_original_image_excludes_rounded_end_from_index(self):
        sampled = self.sampled(0, .1+.2)
        self.assertEqual([frame.source_index for frame in sampled.frames], [0, 1, 2])
        self.assertEqual(sampled.manifest['source']['indexed_window_frame_counts'], [3])

    def test_r13_adjacent_original_image_windows_cover_indices_once(self):
        joins = [self.sampled(0, .1+.2), self.sampled(.1+.2, .5)]
        self.assertEqual([f.source_index for group in joins for f in group.frames], list(range(5)))
        self.assertEqual(sum(group.manifest['source']['indexed_frame_count'] for group in joins), 5)

    def test_r14_full_video_rounded_end_does_not_falsely_reject_observation(self):
        client = mock.Mock()
        observed = []

        def respond(path, body=None, **kwargs):
            if path == '/v1/status':
                return self.status
            self.assertEqual(path, '/v1/chat/completions')
            content=body['messages'][-1]['content']
            observed.append(json.loads(content[0]['text'])['frames'])
            return fixture.completion(fixture.result('Observed'))

        client.request.side_effect = respond
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup'):
            outcome = nodes.StrataVideoAnalyzeFull().run(
                self.connection, images=fixture.images(4), fps=10, frames_per_segment=4,
                timestamps_json='[0, 0.1, 0.2, 0.3]', duration_s=.1+.2, sampling_strategy='source')
        evidence = json.loads(outcome['result'][2])
        self.assertEqual([frame['source_index'] for frame in evidence], [0, 1, 2])
        self.assertEqual(len(observed[0]), 3)
        self.assertTrue(json.loads(outcome['result'][3])['analysis_completed'])

    def test_r15_source_index_reports_actual_original_requested_timestamps(self):
        sampled = self.sampled(0, .45, stamps='[0, 0.07, 0.19, 0.4]')
        self.assertEqual(sampled.manifest['sampling']['requested_targets_s'], [0, .07, .19, .4])
        self.assertTrue(sampled.manifest['coverage']['sampling_completed'])

    @staticmethod
    def audio(samples):
        return {'waveform': np.asarray([[samples]], dtype=np.float32), 'sample_rate': 8000}

    def test_r16_audio_half_sample_end_does_not_empty_a_valid_window(self):
        pcm, rate = speech.waveform_window(self.audio([1, 2, 3, 4]), 1.5/8000, 2.5/8000)
        self.assertEqual(rate, 8000)
        self.assertEqual(pcm.tolist(), [[3]])

    def test_r17_audio_multichannel_crop_keeps_the_same_sample_indices(self):
        waveform = np.asarray([[[1,2,3,4,5], [6,7,8,9,10]]], dtype=np.float32)
        pcm, _ = speech.waveform_window({'waveform': waveform, 'sample_rate':8000},
                                       1.5/8000, 4.5/8000)
        self.assertEqual(pcm.tolist(), [[3,4,5],[8,9,10]])

    def test_r18_audio_quantized_alignment_pads_only_beyond_source(self):
        pcm, _ = speech.waveform_window(self.audio([1, 2]), 0, 5/8000, 2/8000)
        self.assertEqual(pcm.tolist(), [[0, 0, 1, 2, 0]])

    def test_r19_audio_quantized_negative_offset_trims_before_input_zero(self):
        pcm, _ = speech.waveform_window(self.audio([1, 2, 3, 4]), 0, 2/8000, -1.5/8000)
        self.assertEqual(pcm.tolist(), [[3, 4]])

    def test_r20_valid_short_audio_is_uploaded_not_labeled_silence(self):
        client = mock.Mock()
        sent = []

        def respond(path, body=None, **kwargs):
            if path == '/v1/asr/settings':
                return {'settings': {'device':'cpu','channel':'mean'}, 'capabilities':{'supported':True}}
            self.assertEqual(path, '/v1/audio/transcribe')
            sent.extend(np.frombuffer(base64.b64decode(body['data'])[44:],dtype='<f4'))
            return {'contract_version':1,'timeline':'input','status':'complete',
                    'cues':[{'id':'sample','start_s':0,'end_s':.0001,'text':'短音'}]}

        client.request.side_effect = respond
        with mock.patch.object(core,'Client',return_value=client):
            result = nodes.StrataSpeechTranscribe().run(self.connection, start_s=1.5/8000,
                        duration_s=1/8000, enable_asr=True, audio=self.audio([1,2,3,4]))
        self.assertEqual(result[0], '短音')
        self.assertEqual(sent, [3])
        self.assertEqual(json.loads(result[1])['status'], 'complete')


if __name__ == '__main__':
    unittest.main()
