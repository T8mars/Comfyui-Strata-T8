
"""Third-pass regressions for actual native windows, speech budgets, and progress preflight."""
import importlib
import json
import unittest
from unittest import mock

import test_video_nodes as fixture


core, nodes = fixture.core, fixture.nodes
progress = importlib.import_module(core.__package__+'.video_progress')


class Qwen4ThirdAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def client(self, *, native_limit=None, vision=True):
        status = dict(self.status, vision=dict(self.status['vision'], enabled=vision))
        status['capabilities'] = (
            {'video': {'contract_version': 1, 'modes': ['native'],
                       'limits': {'max_segment_frames': native_limit}}}
            if native_limit is not None else {})
        client, seen = mock.Mock(), []
        def respond(path, body=None, **kwargs):
            if path == '/v1/status':
                return status
            seen.append(body)
            content = body['messages'][-1]['content']
            cues = []
            if isinstance(content, list):
                for part in content:
                    if part.get('text', '').startswith('Timed dialogue evidence:\n'):
                        cues.extend(json.loads(part['text'].split('\n', 1)[1])['cues'])
                    if part.get('type') == 'strata_video':
                        self.assertLessEqual(len(part['frames']), native_limit)
            elif '\n\nTimed dialogue evidence:\n' in content:
                cues = json.loads(content.split('\n\nTimed dialogue evidence:\n', 1)[1])['cues']
            else:
                self.assertLessEqual(len(content.encode('utf-8')), 12000)
                cues = json.loads(content).get('speech_evidence', {}).get('cues', [])
            result = fixture.result('Observed', [])
            if 'dialogue' in body['response_format']['json_schema']['schema']['properties']:
                result['dialogue'] = [{'cue_ids':[cue['id']], 'observation':'timed excerpt'}
                                      for cue in cues[:64]]
            return fixture.completion(result)
        client.request.side_effect = respond
        return client, seen

    @staticmethod
    def dialogue(text='Speech', begin=.01, end=.06):
        return json.dumps({'contract_version':1, 'timeline':'input', 'status':'complete',
            'cues':[{'id':'first-cue', 'start_s':begin, 'end_s':end, 'text':text,
                     'timing_method':'segment_estimate','requires_review':True}]}, ensure_ascii=False)

    @staticmethod
    def native_parts(seen):
        return [part for request in seen for message in request['messages']
                if isinstance(message['content'],list) for part in message['content']
                if part['type']=='strata_video']

    def test_sparse_native_windows_use_actual_source_frames(self):
        for strategy in ('uniform','adaptive'):
            with self.subTest(strategy=strategy):
                client, seen=self.client(native_limit=1)
                with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
                    output=nodes.StrataVideoAnalyzeFull().run(self.connection, images=fixture.images(3),
                        fps=1,sampling_fps=24,frames_per_segment=8,sampling_strategy=strategy,mode='native')
                payloads=self.native_parts(seen)
                self.assertEqual([len(part['frames']) for part in payloads],[1,1,1])
                self.assertEqual(json.loads(output['result'][1])['coverage']['sample_count'],3)
                cleanup.assert_called_once()

    def test_later_native_chunk_is_validated_before_its_own_post(self):
        client, seen=self.client(native_limit=1)
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
            with self.assertRaisesRegex(core.StrataError,'limits native video to 1'):
                nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(5),
                    timestamps_json='[0,0.5,0.51,0.52,0.625]',sampling_fps=8,frames_per_segment=4,mode='native')
        self.assertEqual([len(part['frames']) for part in self.native_parts(seen)],[1])
        cleanup.assert_called_once()

    def test_audio_only_selection_in_native_mode_needs_no_video_capability(self):
        for strategy in ('uniform','source'):
            with self.subTest(strategy=strategy):
                client, seen=self.client(vision=False)
                with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
                    output=nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(2),
                        fps=1,start_s=.2,duration_s=.1,sampling_fps=24,sampling_strategy=strategy,
                        mode='native',timed_transcript=self.dialogue(begin=.22,end=.26))
                body=json.loads(output['result'][1])
                self.assertEqual(body['coverage']['sample_count'],0)
                self.assertEqual(body['analysis']['dialogue'][0]['cue_ids'],['first-cue'])
                self.assertEqual(self.native_parts(seen),[])
                self.assertIsInstance(seen[0]['messages'][-1]['content'],str)
                cleanup.assert_called_once()

    def test_long_valid_cue_observation_stays_bounded_and_retains_original(self):
        sentence='长对白内容。'*950
        self.assertGreater(len(sentence.encode('utf-8')),8192)
        timed=self.dialogue(sentence)
        for mode in ('sampled','dense'):
            with self.subTest(mode=mode):
                client, seen=self.client()
                with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
                    if mode=='sampled':
                        frames, manifest=nodes.StrataVideoSample().run(images=fixture.images(4),fps=24,sampling_fps=24)
                        output=nodes.StrataVideoAnalyze().run(self.connection,frames,manifest,timed_transcript=timed)
                    else:
                        output=nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(4),
                            timed_transcript=timed, sampling_strategy='source')
                packet=next(part['text'].split('\n',1)[1] for part in seen[0]['messages'][-1]['content']
                            if part.get('text','').startswith('Timed dialogue evidence:\n'))
                self.assertLessEqual(len(packet.encode('utf-8')),8192)
                cue=json.loads(packet)['cues'][0]
                self.assertTrue(cue['excerpt'])
                self.assertEqual((cue['id'],cue['start_s'],cue['end_s'],cue['requires_review']),
                                 ('first-cue',.01,.06,True))
                self.assertEqual(json.loads(output['result'][1])['speech']['cues'][0]['text'],sentence)
                cleanup.assert_called_once()

    def test_many_sparse_gap_records_do_not_block_merge_or_disappear(self):
        client, seen=self.client()
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
            output=nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(51),fps=1,
                sampling_fps=19,frames_per_segment=4)
        body=json.loads(output['result'][1])
        gaps=body['coverage']['empty_windows']
        self.assertGreater(len(gaps),128)
        self.assertEqual(len(gaps),body['coverage']['empty_segments'])
        self.assertTrue(body['coverage']['analysis_completed'])
        self.assertEqual(body['coverage']['sample_count'],51)
        summary=[json.loads(request['messages'][-1]['content']) for request in seen
                 if isinstance(request['messages'][-1]['content'],str)]
        self.assertTrue(summary)
        for packet in summary:
            coverage=packet['coverage']
            self.assertEqual(coverage['empty_segments'],len(gaps))
            self.assertGreater(coverage['empty_window_details_omitted'],0)
        cleanup.assert_called_once()

    def test_missing_input_gets_domain_error_even_when_progress_enabled(self):
        with mock.patch.object(core,'Client') as client:
            with self.assertRaisesRegex(core.StrataError,'exactly one'):
                nodes.StrataVideoAnalyzeFull().run(self.connection,save_progress=True)
        client.assert_not_called()

    def test_max_video_generation_budget_fails_before_fingerprinting(self):
        with mock.patch.object(progress,'source_fingerprint',return_value='not visited') as fingerprint, \
             mock.patch.object(progress,'Journal') as journal:
            with self.assertRaisesRegex(core.StrataError,'4096 tokens'):
                nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(3),
                    save_progress=True,max_tokens=4097)
        fingerprint.assert_not_called()
        journal.assert_not_called()



    def test_utf8_excerpt_is_parseable_and_small_dialogue_stays_exact(self):
        stream=importlib.import_module(core.__package__+'.video_stream')
        small={'status':'complete','timing_precision':'segment','source':'fixture','cues':[
            {'id':'a','start_s':0,'end_s':1,'overlap_start_s':0,'overlap_end_s':.5,
             'timing_method':'provided_subtitle','text':'ok 🎧'}]}
        self.assertEqual(json.loads(stream.observation_dialogue(small)),small)
        long={**small,'cues':[dict(small['cues'][0],text='🎧' * 3300)]}
        rendered=stream.observation_dialogue(long).encode('utf-8')
        packet=json.loads(rendered.decode('utf-8',errors='strict'))
        self.assertLessEqual(len(rendered),8192)
        self.assertRegex(packet['cues'][0]['text'],'^🎧+…$')
        self.assertEqual(packet['cues'][0]['overlap_end_s'],.5)
        self.assertEqual(packet['cues'][0]['timing_method'],'provided_subtitle')

    def test_exact_cue_boundary_is_half_open_in_adjacent_dense_requests(self):
        hits=[('early',0,.5),('bridge',.45,.7),('next',.5,1),('tail',1,1.2)]
        timed=json.dumps({'contract_version':1,'timeline':'input','status':'complete',
            'cues':[{'id':i,'start_s':a,'end_s':b,'text':i} for i,a,b in hits]})
        client, seen=self.client()
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup'):
            nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(6),fps=4,
                sampling_fps=4,frames_per_segment=2,timed_transcript=timed)
        observation_cues=[json.loads(part['text'].split('\n',1)[1])['cues']
            for request in seen if isinstance(request['messages'][-1]['content'],list)
            for part in request['messages'][-1]['content']
            if part.get('text','').startswith('Timed dialogue evidence:\n')]
        self.assertEqual([[cue['id'] for cue in batch] for batch in observation_cues],
                         [['early','bridge'],['bridge','next'],['tail']])
        self.assertEqual([(batch[1 if i==0 else 0]['overlap_start_s'],
                           batch[1 if i==0 else 0]['overlap_end_s']) for i,batch in enumerate(observation_cues[:2])],
                         [(.45,.5),(.5,.7)])

    def test_missing_native_contract_for_later_picture_rejects_only_before_picture(self):
        client, seen=self.client()
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
            with self.assertRaisesRegex(core.StrataError,'does not advertise native'):
                nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(2),fps=1,start_s=.2,
                    duration_s=1.3,sampling_fps=8,frames_per_segment=2,mode='native',
                    timed_transcript=self.dialogue(begin=.22,end=.25))
        self.assertEqual(len(seen),1)
        self.assertIn('no_source_frames',seen[0]['messages'][-1]['content'])
        cleanup.assert_called_once()

    def test_pretallied_source_pts_chunk_rejected_before_any_post(self):
        client, seen=self.client(native_limit=1)
        with mock.patch.object(core,'Client',return_value=client), mock.patch.object(core,'cleanup') as cleanup:
            with self.assertRaisesRegex(core.StrataError,'limits native video to 1'):
                nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(5),
                    timestamps_json='[0,0.5,0.51,0.52,0.625]',sampling_strategy='source',mode='native',
                    frames_per_segment=4)
        self.assertEqual(seen,[])
        cleanup.assert_not_called()


if __name__ == '__main__':
    unittest.main()
