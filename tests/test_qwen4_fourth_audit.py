
"""Independent checkpoint, audio identity and gap regressions after the third audit."""
import importlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

import numpy as np
import test_video_nodes as fixture

core, nodes, video = fixture.core, fixture.nodes, fixture.video
progress = importlib.import_module(core.__package__ + '.video_progress')
speech = importlib.import_module(core.__package__ + '.speech')


class FingerTensor(fixture.Tensor):
    """The usual CPU fixture plus byte-view operations used only by checkpoints."""
    def __getitem__(self, key):
        return type(self)(self.array[key], self.transfers)

    def __iter__(self):
        return (self[index] for index in range(len(self)))

    @property
    def dtype(self):
        return self.array.dtype

    def detach(self):
        return self

    def reshape(self, *shape):
        return type(self)(self.array.reshape(*shape), self.transfers)

    def numel(self):
        return self.array.size

    def cpu(self):
        return self

    def contiguous(self):
        return self

    def view(self, dtype):
        return type(self)(self.array.view(dtype), self.transfers)

    def numpy(self):
        return self.array


class Qwen4FourthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def client(self, *, prompt=None, observation_prompt=None):
        remote, seen = mock.Mock(), []

        def respond(path, request=None, **kwargs):
            if path == '/v1/status':
                return self.status
            if path == '/v1/video/capabilities':
                return {'runtime_context': 'a' * 64}
            self.assertEqual(path, '/v1/chat/completions')
            seen.append(request)
            body = fixture.result('grounded evidence')
            schema = request['response_format']['json_schema']
            if prompt is not None:
                body['prompt'] = (observation_prompt if schema['name'] == 'video_analysis_full'
                                  and observation_prompt is not None else prompt)
            if 'dialogue' in schema['schema']['properties']:
                body['dialogue'] = []
            return fixture.completion(body)

        remote.request.side_effect = respond
        return remote, seen

    @staticmethod
    def timed():
        return json.dumps({'contract_version': 1, 'timeline': 'input', 'status': 'complete',
            'cues': [{'id': 'cue', 'start_s': .1, 'end_s': .3, 'text': 'manual subtitle'}]})

    @staticmethod
    def no_track():
        return {'contract_version': 1, 'timeline': 'input', 'status': 'no_track', 'cues': []}

    @staticmethod
    def original_images(count=2):
        return FingerTensor(np.zeros((count, 24, 32, 3), dtype=np.float32))

    @staticmethod
    def audio(level=1):
        return {'waveform': np.full((1, 1, 8000), level, dtype=np.float32), 'sample_rate': 8000}

    def saved(self, client, **overrides):
        values = {'fps': 2, 'sampling_fps': 2, 'save_progress': True}
        values.update(overrides)
        if 'video' not in values and 'images' not in values:
            values['images'] = self.original_images()
        shim = fixture.cpu_torch()
        shim.uint8 = np.uint8
        with mock.patch.dict(sys.modules, {'torch': shim}), mock.patch.object(core, 'Client', return_value=client), \
             mock.patch.object(core, 'cleanup'):
            return nodes.StrataVideoAnalyzeFull().run(self.connection, **values)

    def observe_frames(self, frames, **settings):
        remote, seen = self.client()
        with mock.patch.object(core, 'Client', return_value=remote), mock.patch.object(core, 'cleanup'):
            out = nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(frames),
                continuity=True, frames_per_segment=3, sampling_fps=4, **settings)
        contents = [request['messages'][-1]['content'] for request in seen]
        return [content for content in contents if isinstance(content, list)], json.loads(out['result'][3])

    def test_silent_gap_breaks_previous_visual_bridge(self):
        observations, coverage = self.observe_frames(3, fps=1)
        self.assertEqual(len(observations), 3)
        self.assertEqual(coverage['empty_segments'], 3)
        self.assertEqual(coverage['sample_count'], 3)
        for content in observations:
            self.assertEqual(sum(part['type'] == 'image_url' for part in content), 1)
            self.assertFalse(any('Boundary reference:' in part.get('text', '') for part in content))

    def test_disabled_or_manual_asr_never_reads_ignored_audio_for_progress(self):
        for args in ({'progress_key': 'disabled'}, {'progress_key': 'manual', 'enable_asr': True, 'timed_transcript': self.timed()}):
            with self.subTest(options=args):
                one, sent_one = self.client()
                self.saved(one, **args)
                two, sent_two = self.client()
                restored = self.saved(two, audio={'connected': 'unused invalid audio'}, audio_offset_s=124, **args)
                self.assertEqual(len(sent_one), 1)
                self.assertEqual(sent_two, [])
                self.assertEqual(json.loads(restored['result'][4])['checkpoint']['reused_requests'], 1)

    def test_active_component_embedded_audio_changes_saved_source_identity(self):
        class ComponentVideo:
            def get_components(self):
                return self.__dict__['_VideoFromComponents__components']
        media = ComponentVideo()
        parts = types.SimpleNamespace(frame_rate=2, images=self.original_images(), audio=self.audio(1))
        media.__dict__['_VideoFromComponents__components'] = parts
        one, sent_one = self.client()
        two, sent_two = self.client()
        with mock.patch.object(video, 'official_type', return_value='VideoFromComponents'), \
             mock.patch.object(speech, 'prepare', return_value=self.no_track()):
            self.saved(one, video=media, enable_asr=True, progress_key='component')
            self.assertEqual(len(sent_one), 1)
            parts.audio = self.audio(2)
            with self.assertRaisesRegex(core.StrataError, 'Saved video source or analysis options changed'):
                self.saved(two, video=media, enable_asr=True, progress_key='component')
        self.assertEqual(sent_two, [])

    def test_active_composite_override_audio_participates_in_identity(self):
        child = object()
        media = types.SimpleNamespace(videos=[child], complete_audio=self.audio(1), _VideoFromList__buffer=None)
        visual = self.original_images()
        sample = video.sample_input
        def decoded(video=None, images=None, **kwargs):
            return sample(images=visual, **kwargs)
        one, _ = self.client()
        two, sent_two = self.client()
        payload = [b'fixed video plus first file audio']
        with mock.patch.object(video, 'official_type', side_effect=lambda item: 'VideoFromList' if item is media else 'VideoFromFile'), \
             mock.patch.object(video, 'file_source', side_effect=lambda item: ({'fixture': 'file'}, None, io.BytesIO(payload[0]))), \
             mock.patch.object(video, 'sample_input', side_effect=decoded), \
             mock.patch.object(speech, 'prepare', return_value=self.no_track()):
            self.saved(one, video=media, enable_asr=True, progress_key='composite')
            media.complete_audio = self.audio(2)
            with self.assertRaisesRegex(core.StrataError, 'Saved video source or analysis options changed'):
                self.saved(two, video=media, enable_asr=True, progress_key='composite')
            # The supported no-override path gets sound from child files.
            # Full file bytes bind the original embedded track to progress.
            media.complete_audio = None
            three, _ = self.client()
            self.saved(three, video=media, enable_asr=True, progress_key='child-file-audio')
            payload[0]=b'fixed video plus other file audio'
            with self.assertRaisesRegex(core.StrataError, 'Saved video source or analysis options changed'):
                self.saved(two, video=media, enable_asr=True, progress_key='child-file-audio')
        self.assertEqual(sent_two, [])

    def test_numpy_audio_with_progress_preserves_actual_sample_hash(self):
        one, _ = self.client()
        second, sent = self.client()
        with mock.patch.object(speech, 'prepare', return_value=self.no_track()):
            self.saved(one, enable_asr=True, audio=self.audio(1), progress_key='numpy')
            with self.assertRaisesRegex(core.StrataError, 'Saved video source or analysis options changed'):
                self.saved(second, enable_asr=True, audio=self.audio(2), progress_key='numpy')
        self.assertEqual(sent, [])

    def test_invalid_sampling_rejected_before_fingerprint_or_journal(self):
        bad = ({'fps': 0}, {'max_pixels': 128}, {'timestamps_json': '[0,0,0]'})
        for data in bad:
            with self.subTest(options=data), mock.patch.object(progress, 'source_fingerprint', return_value='not visited') as fingerprint, \
                 mock.patch.object(progress, 'Journal') as journal, mock.patch.object(core, 'Client') as remote:
                with self.assertRaises(core.StrataError):
                    nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(3), save_progress=True, **data)
                fingerprint.assert_not_called()
                journal.assert_not_called()
                remote.assert_not_called()

    def test_invalid_final_prompt_is_retried_with_the_same_progress_key(self):
        for frames, first_observation, expected_reuse in ((2, None, 0), (8, 'window prompt', 4)):
            with self.subTest(frames=frames):
                settings = {'images':self.original_images(frames), 'frames_per_segment':2,
                            'task':'prompt', 'progress_key':f'prompt-{frames}'}
                broken, _ = self.client(prompt='', observation_prompt=first_observation)
                with self.assertRaisesRegex(nodes.StructuredOutputError, 'empty prompt'):
                    self.saved(broken, **settings)
                fixed, requests = self.client(prompt='final generation prompt', observation_prompt=first_observation)
                out = self.saved(fixed, **settings)
                self.assertEqual(out['result'][0], 'final generation prompt')
                self.assertEqual(len(requests), 1)
                self.assertEqual(json.loads(out['result'][4])['checkpoint']['reused_requests'], expected_reuse)

        # An interruption can occur while checking later windows that turn
        # out to contain no frames. The first stage then serves as the finale.
        with self.subTest(case='missing tail after interruption'):
            settings = {'images':self.original_images(2), 'fps':1, 'sampling_fps':4,
                        'duration_s':.9, 'frames_per_segment':2, 'task':'prompt', 'progress_key':'interrupted-prompt'}
            sample = video.sample_input
            def interrupted_tail(**kwargs):
                if kwargs.get('start_s',0) >= .5:
                    raise InterruptedError('tail not yet sampled')
                return sample(**kwargs)
            broken, _ = self.client(prompt='')
            with mock.patch.object(video,'sample_input',side_effect=interrupted_tail):
                with self.assertRaisesRegex(InterruptedError,'tail not yet sampled'):
                    self.saved(broken, **settings)
            fixed, requests = self.client(prompt='resumed final prompt')
            out = self.saved(fixed, **settings)
            self.assertEqual(out['result'][0], 'resumed final prompt')
            self.assertEqual(len(requests), 1)

    def test_resume_of_all_cached_responses_does_not_rewrite_journal(self):
        one, _ = self.client()
        self.saved(one, progress_key='readonly')
        log, = (core.HOME / 'video-progress').glob('*.json')
        original = log.read_bytes()
        second, requests = self.client()
        replace = progress.os.replace

        def immutable(source, target):
            if Path(target) == log:
                raise PermissionError('existing journal is temporarily read-only')
            return replace(source, target)

        with mock.patch.object(progress.os, 'replace', side_effect=immutable):
            out = self.saved(second, progress_key='readonly')
        self.assertEqual(requests, [])
        self.assertEqual(log.read_bytes(), original)
        self.assertEqual(json.loads(out['result'][4])['checkpoint']['reused_requests'], 1)

    def test_adjacent_visual_chunks_keep_exactly_one_continuity_frame(self):
        observations, coverage = self.observe_frames(6, fps=4)
        self.assertEqual(coverage['empty_segments'], 0)
        self.assertEqual([sum(p['type'] == 'image_url' for p in content) for content in observations], [2, 3, 3])
        self.assertEqual(coverage['sample_count'], 6)

    def test_audio_fingerprint_respects_numpy_strides_without_changing_audio(self):
        original = np.arange(16000, dtype=np.float32)[None, None, ::2]
        copied = np.ascontiguousarray(original)
        self.assertFalse(original.flags['C_CONTIGUOUS'])
        before = original.tobytes()
        shim = fixture.cpu_torch()
        shim.uint8 = np.uint8
        with mock.patch.dict(sys.modules, {'torch':shim}):
            options = lambda wave: {'waveform':wave, 'sample_rate':8000}
            self.assertEqual(progress.source_fingerprint(None,self.original_images(),options(original)),
                             progress.source_fingerprint(None,self.original_images(),options(copied)))
        self.assertEqual(original.tobytes(), before)


if __name__ == '__main__':
    unittest.main()
