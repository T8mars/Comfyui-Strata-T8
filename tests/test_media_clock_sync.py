"""Regression cases for the timing code shared with the Strata web UI."""
from importlib import import_module
from io import BytesIO
import unittest

import av
import numpy as np
import test_nodes as fixture

contract = import_module(fixture.nodes.__package__ + '.speech_contract')
audio = import_module(fixture.nodes.__package__ + '.speech_media')
video = import_module(fixture.nodes.__package__ + '.video_shared')


def cue(start, stop, timeline='input'):
    return {'contract_version': 1, 'status': 'complete', 'timeline': timeline,
            'cues': [{'id': 'c1', 'text': '边界', 'start_s': start, 'end_s': stop}]}


class DialogueClock(unittest.TestCase):
    def test_boundary_cue_is_owned_by_exactly_one_window(self):
        edge = .4 + 16 / 20  # one floating point step above 1.2
        line = cue(1.2, 1.5)
        self.assertFalse(contract.relevant(line, .4, edge)['cues'])
        self.assertEqual(len(contract.relevant(line, edge, 2)['cues']), 1)
        # A small but real overlap must not be treated as a rounding error.
        self.assertEqual(len(contract.relevant(line, .4, edge + .00001)['cues']), 1)

    def test_offset_cue_does_not_leak_into_next_clip(self):
        line = cue(.1, .2, 'selected_window')
        self.assertEqual(len(contract.relevant(line, .1, .3, selected_start_s=.1)['cues']), 1)
        self.assertFalse(contract.relevant(line, .3, .4, selected_start_s=.1)['cues'])

    def test_clipped_away_transcript_is_not_reported_complete(self):
        line = cue(.1, .3)
        shifted = contract.shift_timeline(line, -.3)
        self.assertEqual(shifted['status'], 'no_speech')
        self.assertEqual(shifted['cues'], [])
        self.assertTrue(shifted['requires_review'])
        self.assertEqual(shifted['time_correction']['dropped_cues'], 1)
        self.assertEqual(line['status'], 'complete')

    def test_segment_review_flag_reaches_transcript(self):
        raw = {'status': 'completed', 'audio_samples_16k': 16000, 'text': '待复核',
               'segments': [{'start_sample': 0, 'end_sample': 16000, 'text': '待复核',
                             'speech_start_sample': 1600, 'speech_end_sample': 14400,
                             'timing_method': 'vad_segment', 'requires_review': True}]}
        report = contract.from_confucius(raw)
        self.assertTrue(report['cues'][0]['requires_review'])
        self.assertTrue(report.get('requires_review'))
        raw['segments'][0]['requires_review'] = False
        self.assertFalse(contract.from_confucius(raw).get('requires_review'))

    def test_subtitle_needs_a_blank_line_between_cues(self):
        for sep in (',', '.'):
            first = '00:00:00,000 --> 00:00:00,400\n第一句\n下一行'.replace(',', sep)
            second = '00:00:00,400 --> 00:00:00,800\n第二句'.replace(',', sep)
            with self.subTest(sep=sep):
                with self.assertRaisesRegex(ValueError, 'blank line'):
                    contract.subtitle_text(first + '\n' + second)
                parsed = contract.subtitle_text(first + '\n\n' + second)
                self.assertEqual([c['end_s'] for c in parsed['cues']], [.4, .8])


class SilentClip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # No network, external FFmpeg, GPU, or model. Twenty-six frames at 10 FPS.
        out = BytesIO()
        with av.open(out, 'w', format='mp4') as target:
            stream = target.add_stream('mpeg4', rate=10)
            stream.width, stream.height, stream.pix_fmt = 64, 48, 'yuv420p'
            stream.codec_context.thread_count = 1
            for i in range(26):
                rgb = np.full((48, 64, 3), i * 8, dtype=np.uint8)
                frame = av.VideoFrame.from_ndarray(rgb, format='rgb24')
                frame.pts = i
                for packet in stream.encode(frame):
                    target.mux(packet)
            for packet in stream.encode():
                target.mux(packet)
        cls.clip = out.getvalue()

    def test_rounded_boundary_never_reuses_a_frame_in_adjacent_windows(self):
        def times(start, end):
            batch = video.sample_video(BytesIO(self.clip), start_s=start, end_s=end,
                                       sampling_fps=20, max_frames=16)
            return [round(f.source_timestamp_s, 7) for f in batch.frames]

        edge = .4 + 16 / 20
        self.assertEqual(times(.4, edge), [i / 10 for i in range(4, 12)])
        self.assertEqual(times(edge, 2), [i / 10 for i in range(12, 20)])

    def test_silent_clip_has_a_real_end_time(self):
        for stop in (None, 8.0, 1.4):
            with self.subTest(stop=stop):
                result = audio.extract(BytesIO(self.clip), start_s=.1, end_s=stop)
                self.assertEqual(result['status'], 'no_track')
                self.assertIsNone(result['pcm'])
                self.assertEqual(result['window_start_s'], .1)
                self.assertEqual(result['window_end_s'], 1.4 if stop == 1.4 else 2.6)

    def test_silent_clip_rejects_empty_or_out_of_range_selection(self):
        for start, stop in ((.5, .5), (.5, .4), (3, 5), (3, None)):
            with self.subTest(start=start, stop=stop), self.assertRaises(ValueError):
                audio.extract(BytesIO(self.clip), start_s=start, end_s=stop)
