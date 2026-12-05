"""Regressions for second-pass ComfyUI video request and evidence boundaries."""
import importlib
import json
import unittest
from unittest import mock

import test_video_nodes as fixture

core, nodes = fixture.core, fixture.nodes
stream = importlib.import_module(core.__package__+'.video_stream')


class Qwen4SecondAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def ordinary_inputs(self, count=4, fps=24):
        return nodes.StrataVideoSample().run(images=fixture.images(count), fps=fps, sampling_fps=fps)

    def reply_client(self, *, native_limit=None, event=None, report='observed'):
        status = dict(self.status)
        if native_limit is not None:
            status['capabilities'] = {'video': {'contract_version': 1, 'modes': ['native'],
                                     'limits': {'max_segment_frames': native_limit}}}
        client, seen = mock.Mock(), []
        def respond(path, body=None, **_):
            if path == '/v1/status':
                return status
            seen.append(body)
            content = body['messages'][-1]['content']
            if isinstance(content, list):
                return fixture.completion(fixture.result(report, [event] if event else []))
            packet = json.loads(content)
            self.assertLessEqual(len(content.encode('utf-8')), 12000)
            return fixture.completion(fixture.result('merged'))
        client.request.side_effect = respond
        return client, seen

    def test_native_node_obeys_server_limit_before_visual_requests(self):
        frames, manifest = self.ordinary_inputs()
        for name, run in (
                ('sampled', lambda: nodes.StrataVideoAnalyze().run(self.connection, frames, manifest,
                                           mode='native', frames_per_segment=4)),
                ('dense', lambda: nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(4),
                                           mode='native', frames_per_segment=4, sampling_strategy='source'))):
            with self.subTest(name=name):
                client, seen = self.reply_client(native_limit=2)
                with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup') as cleanup:
                    with self.assertRaisesRegex(core.StrataError, r'limits.*2.*frames'):
                        run()
                self.assertEqual(seen, [])
                cleanup.assert_not_called()

    def test_native_small_source_works_below_configured_segment_size(self):
        frames, manifest = self.ordinary_inputs(count=2)
        for run in (
                lambda: nodes.StrataVideoAnalyze().run(self.connection, frames, manifest, mode='native'),
                lambda: nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(2),
                                                           mode='native', sampling_strategy='source')):
            client, seen = self.reply_client(native_limit=2)
            with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup'):
                run()
            self.assertEqual(len(seen), 1)

    def test_sampled_node_rounding_uses_the_original_frame_times(self):
        frames, manifest = self.ordinary_inputs(count=2)
        for end, valid in ((.042, True), (.043, False)):
            with self.subTest(end=end):
                client, _ = self.reply_client(event={'start_s': 0, 'end_s': end,
                                              'description': 'visible', 'evidence_frames': [0,1]})
                with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup'):
                    if valid:
                        output = nodes.StrataVideoAnalyze().run(self.connection, frames, manifest)
                        self.assertEqual(json.loads(output['result'][1])['analysis']['events'][0]['end_s'], 1/24)
                    else:
                        with self.assertRaisesRegex(nodes.StructuredOutputError, 'evidence'):
                            nodes.StrataVideoAnalyze().run(self.connection, frames, manifest)

    def test_video_direct_calls_send_the_default_token_cap(self):
        frames, manifest = self.ordinary_inputs(count=2)
        for name, run in (
                ('sampled', lambda: nodes.StrataVideoAnalyze().run(self.connection, frames, manifest)),
                ('dense', lambda: nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(2)))):
            with self.subTest(name=name):
                client, seen = self.reply_client()
                with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup'):
                    run()
                self.assertTrue(seen)
                self.assertTrue(all(body.get('max_tokens') == 2048 for body in seen), seen)

    def test_sampled_node_recovers_merge_of_verbose_window_evidence(self):
        frames, manifest = self.ordinary_inputs()
        report = '景' * 2500
        client, seen = self.reply_client(report=report)
        with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup') as cleanup:
            results = nodes.StrataVideoAnalyze().run(self.connection, frames, manifest, frames_per_segment=2)
        self.assertEqual([s['report'] for s in json.loads(results['result'][1])['segments']], [report,report])
        self.assertIn('merge_note', json.loads(seen[-1]['messages'][-1]['content']))
        self.assertEqual(results['result'][0], 'merged')
        cleanup.assert_called_once()

    def test_length_retries_do_not_consume_scheduled_video_followups(self):
        client, first_attempts, retried = mock.Mock(), [], []
        def respond(path, body=None, **_):
            if path == '/v1/status':
                return self.status
            message = body['messages'][-1]['content']
            if body.get('response_format', {}).get('json_schema', {}).get('name') == 'video_summary_full':
                if 'previous summary exceeded' in body['messages'][0]['content']:
                    retried.append(message)
                elif int(message) % 64 == 0:
                    first_attempts.append(message)
                    raise core.StructuredServiceError('structured response rejected (finish_reason=length)')
            return fixture.completion(fixture.result('valid evidence'))
        client.request.side_effect = respond
        rounds = 0
        def next_stage(*_):
            nonlocal rounds
            rounds += 1
            if rounds > 8:
                return None
            return [dict(nodes.request(str(i),'merge'),
                         response_format={'type':'json_schema','json_schema':{'name':'video_summary_full'}})
                    for i in range((rounds-1)*64,rounds*64)]
        with mock.patch.object(core, 'Client', return_value=client), mock.patch.object(core, 'cleanup') as cleanup:
            outputs = core.generate_video_pipeline(self.connection, [nodes.request('observe')], next_stage,
                                                   shorter_summary=stream.shorter_summary)
        self.assertEqual(len(outputs), 513)
        self.assertEqual(retried, first_attempts)
        self.assertEqual(len(retried), 8)
        cleanup.assert_called_once()


if __name__ == '__main__':
    unittest.main()
