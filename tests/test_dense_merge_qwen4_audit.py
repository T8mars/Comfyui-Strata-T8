"""Regressions for bounded Qwen4 dense whole-window synthesis."""
import json
import unittest
from unittest import mock

import test_video_nodes as fixture

core, nodes, video = fixture.core, fixture.nodes, fixture.video


class DenseMergeQwen4Audit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def run_dense(self, windows, observations, *, speech=()):
        client, merges = mock.Mock(), []
        status = dict(self.status, capabilities={'video': {'contract_version': 1, 'modes': ['native']}})
        def respond(path, body=None, **_):
            if path == '/v1/status':
                return status
            content = body['messages'][-1]['content']
            if isinstance(content, list):
                frames = json.loads(content[0]['text'])['frames']
                value = observations(frames)
                cues = [cue for part in content if part.get('text', '').startswith('Timed dialogue evidence:\n')
                        for cue in json.loads(part['text'].split('\n', 1)[1])['cues']]
            else:
                self.assertLessEqual(len(content.encode('utf-8')), 12000)
                merge = json.loads(content)
                merges.append(merge)
                frames = merge['evidence_frames']
                value = fixture.result('merged')
                if frames:
                    value['events'] = [self.event(frames)]
                cues = merge.get('speech_evidence', {}).get('cues', [])
            if speech:
                value['dialogue'] = [{'cue_ids': [cue['id']], 'observation': 'synchronized'} for cue in cues]
            return fixture.completion(value)
        client.request.side_effect = respond
        kwargs = {'timed_transcript': json.dumps({'contract_version': 1, 'timeline': 'input',
                   'status': 'complete', 'cues': speech})} if speech else {}
        with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup') as cleanup:
            result = nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(windows * 2), fps=24,
                sampling_strategy='source', mode='native', frames_per_segment=2, max_tokens=4096, **kwargs)
        cleanup.assert_called_once()
        return json.loads(result['result'][1]), merges

    @staticmethod
    def event(frames, description='observed'):
        return {'start_s': frames[0]['timestamp_s'], 'end_s': frames[-1]['timestamp_s'],
                'description': description, 'evidence_frames': [frames[0]['index'], frames[-1]['index']]}

    def test_more_than_128_verbose_windows_never_exceed_pending_batch_limit(self):
        value, merges = self.run_dense(130, lambda frames: fixture.result('画' * 2400, [self.event(frames)]))
        self.assertEqual(value['coverage']['sample_count'], 260)
        self.assertEqual(len(value['segments']), 130)
        self.assertTrue(value['coverage']['analysis_completed'])
        self.assertGreaterEqual(sum('merge_note' in request for request in merges), 65)

    def test_single_oversized_window_is_compacted_even_when_other_windows_can_merge(self):
        def observe(frames):
            events = [self.event(frames, '景' * 400) for _ in range(11 if frames[0]['index'] == 0 else 1)]
            return fixture.result('detailed' if len(events) > 1 else 'short', events)
        value, merges = self.run_dense(3, observe)
        self.assertEqual(len(value['segments'][0]['events']), 11)
        self.assertTrue(value['coverage']['analysis_completed'])
        self.assertTrue(any(request.get('merge_note') for request in merges))

    def test_compact_merge_bounds_cue_excerpts_without_losing_original_speech(self):
        cues = [{'id': 'u-a', 'start_s': 0, 'end_s': .035, 'text': '甲' * 2100},
                {'id': 'u-b', 'start_s': .09, 'end_s': .15, 'text': '乙' * 2100, 'requires_review': True}]
        value, merges = self.run_dense(2, lambda frames: fixture.result('speech with picture', [self.event(frames)]),
                                        speech=cues)
        self.assertEqual([x['text'] for x in value['speech']['cues']], [x['text'] for x in cues])
        final = merges[-1]
        self.assertIn('merge_note', final)
        self.assertEqual([x['id'] for x in final['speech_evidence']['cues']], ['u-a', 'u-b'])
        self.assertEqual([x['end_s'] for x in final['speech_evidence']['cues']], [.035, .15])
        self.assertTrue(all(x.get('excerpt') for x in final['speech_evidence']['cues']))
        self.assertIs(final['speech_evidence']['cues'][1]['requires_review'], True)


if __name__ == '__main__':
    unittest.main()
