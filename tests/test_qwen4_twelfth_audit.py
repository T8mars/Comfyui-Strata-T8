"""Twelfth local audit: resumable synthesis, lost coverage and subtitle clocks."""
from importlib import import_module
from pathlib import Path
import json
import unittest
from unittest import mock

import jsonschema  # Import Rust extension before fixture patches sys.modules.
import test_video_nodes as fixture

core, nodes = fixture.core, fixture.nodes
stream = import_module(nodes.__package__ + '.video_stream')
speech = import_module(nodes.__package__ + '.speech')
progress = import_module(nodes.__package__ + '.video_progress')


def captions(rows, timeline='selected_window'):
    return {'contract_version':1, 'timeline':timeline, 'status':'complete',
            'cues':[{'id': identity, 'start_s': start, 'end_s': end, 'text': phrase}
                    for identity,start,end,phrase in rows]}


class TwelfthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def workflow(self, *, save=True, failure=None):
        sent = []
        batches = []
        real = core.generate_video_pipeline
        client = mock.Mock()
        def respond(path, body=None, **kwargs):
            if path == '/v1/status':
                return self.status
            if path == '/v1/video/capabilities':
                return {'runtime_context':'a'*64}
            self.assertEqual(path,'/v1/chat/completions')
            content=body['messages'][-1]['content']
            if isinstance(content,list):
                value=json.loads(content[0]['text'])
                sent.append(('window',value['frames'][0]['index']))
                return fixture.completion(fixture.result('Observed'))
            info=json.loads(content)
            sent.append(('merge', info['evidence_frames'][0]['index']))
            if len([x for x in sent if x[0]=='merge'])==2 and failure=='disconnect':
                raise InterruptedError('fixture brief network interruption')
            if len([x for x in sent if x[0]=='merge'])==2 and failure=='invalid second':
                return fixture.completion({'report':'incomplete structured data'})
            return fixture.completion(fixture.result('Merged'))
        def wrap(connection, requests, continuation, **kwargs):
            def step(answers,status):
                pending=continuation(answers,status)
                if pending and isinstance(pending[0]['messages'][-1]['content'],str):
                    batches.append(len(pending))
                return pending
            return real(connection,requests,step,**kwargs)
        client.request.side_effect=respond
        def run():
            with mock.patch.object(core,'Client',return_value=client), \
                 mock.patch.object(core,'cleanup') as cleanup, \
                 mock.patch.object(progress,'source_fingerprint',return_value='twelfth-fixture-source'), \
                 mock.patch.object(core,'generate_video_pipeline',side_effect=wrap):
                try:
                    return nodes.StrataVideoAnalyzeFull().run(self.connection,
                       images=fixture.images(16), fps=2, sampling_fps=2,
                       frames_per_segment=2, save_progress=save)
                finally:
                    cleanup.assert_called_once()
        return run,sent,batches

    def saved(self):
        files=list((core.HOME/'video-progress').glob('*.json'))
        self.assertEqual(len(files),1)
        return json.loads(files[0].read_text(encoding='utf-8'))['responses']

    def test_r11_completed_merge_survives_later_disconnect(self):
        first,sent,_=self.workflow(failure='disconnect')
        with self.assertRaisesRegex(InterruptedError,'network interruption'):
            first()
        self.assertEqual([i for kind,i in sent if kind=='merge'],[0,8])
        saved=self.saved()
        self.assertEqual(len(saved),9)
        second,resent,_=self.workflow()
        usage=json.loads(second()['result'][4])
        self.assertEqual(usage['checkpoint']['reused_requests'],9)
        self.assertEqual(resent,[('merge',8),('merge',0)])

    def test_r12_invalid_merge_does_not_erase_earlier_valid_reduction(self):
        first,_,_=self.workflow(failure='invalid second')
        with self.assertRaises(nodes.StructuredOutputError):
            first()
        rows=list(self.saved().values())
        parsed=[json.loads(x['choices'][0]['message']['content']) for x in rows]
        self.assertEqual([x['report'] for x in parsed].count('Merged'),1)
        self.assertTrue(all(value['report']!='incomplete structured data' for value in parsed))
        second,resent,_=self.workflow()
        second()
        self.assertEqual(resent,[('merge',8),('merge',0)])

    def test_r13_no_progress_keeps_batched_merges_under_single_lease(self):
        run,sent,batches=self.workflow(save=False)
        outcome=run()
        self.assertEqual(batches,[2,1])
        self.assertEqual(len(sent),11)
        self.assertNotIn('checkpoint',json.loads(outcome['result'][4]))
        self.assertFalse((core.HOME/'video-progress').exists())

    def one_omission(self,left='shared',right='omitted'):
        value=fixture.result('note')
        group, scope=stream.compact_merge(
             [value,value],[stream.EvidenceScope(speech_ids=[left]),
                            stream.EvidenceScope(speech_ids=[right])],cue_limit=0)
        self.assertEqual(scope.omitted_speech,2)
        return value,scope

    def test_r14_noncompact_upper_merge_keeps_previous_omissions(self):
        value,cropped=self.one_omission()
        groups, compact=stream.ordered_merge_groups([value,value],
            [cropped,stream.EvidenceScope(speech_ids={'current'})],lambda *_a,**_k: '{}')
        self.assertFalse(compact)
        scope=groups[0][1]
        self.assertEqual(scope.speech_ids,{'current'})
        self.assertEqual(scope.omitted_speech,2)

    def test_r15_compact_upper_merge_deduplicates_and_accepts_sibling_evidence(self):
        value,left=self.one_omission()
        _,right=self.one_omission('shared','behind')
        _, upper=stream.compact_merge([value]*3,[left,right,stream.EvidenceScope(speech_ids={'shared','current'})])
        self.assertEqual(upper.speech_ids,{'shared','current'})
        self.assertEqual(upper.omitted_speech,2)

    def test_r16_dense_final_prompt_discloses_all_unique_unavailable_cues(self):
        cues=[]
        for window in range(4):
            for i in range(28):
                begin=window*2 + i*.06
                cues.append((f'cue-{window}-{i}',begin,begin+.03,'对白详细记录'*50))
        timed=json.dumps(captions(cues,'input'),ensure_ascii=False)
        client=mock.Mock()
        merges=[]
        def respond(path,body=None,**kwargs):
            if path=='/v1/status':return self.status
            content=body['messages'][-1]['content']
            if isinstance(content,str):merges.append(json.loads(content))
            val=fixture.result('Observed')
            val['dialogue']=[]
            return fixture.completion(val)
        client.request.side_effect=respond
        with mock.patch.object(core,'Client',return_value=client),mock.patch.object(core,'cleanup'):
            result=nodes.StrataVideoAnalyzeFull().run(self.connection,images=fixture.images(8),
                      fps=1,sampling_fps=1,frames_per_segment=2,timed_transcript=timed,max_tokens=512)
        self.assertEqual(len(json.loads(result['result'][1])['speech']['cues']),112)
        self.assertGreaterEqual(len(merges),3)
        final=merges[-1]['speech_evidence']
        ids={cue['id'] for cue in final['cues']}
        self.assertGreater(len(cues)-len(ids),0)
        self.assertEqual(final.get('omitted_cues',0),len(cues)-len(ids))

    def exported(self, rows, *, start=12.5, timeline='selected_window'):
        with mock.patch.object(core,'Client',side_effect=AssertionError('manual subtitle must stay offline')):
            return nodes.StrataSpeechTranscribe().run(self.connection,start_s=start,duration_s=1,
                       timed_transcript=json.dumps(captions(rows,timeline)),enable_asr=True)

    def test_r17_selected_window_srt_projects_to_input_and_keeps_original_json(self):
        text,timed,srt=self.exported([('a',.125,.375,'保留相对时标')])
        self.assertEqual(text,'保留相对时标')
        self.assertEqual(json.loads(timed)['timeline'],'selected_window')
        self.assertEqual(json.loads(timed)['cues'][0]['start_s'],.125)
        self.assertIn('00:00:12,625 --> 00:00:12,875',srt)

    def test_r18_existing_input_subtitle_is_not_shifted_twice(self):
        _,timed,srt=self.exported([('old',.125,.375,'already input')],timeline='input')
        self.assertEqual(json.loads(timed)['timeline'],'input')
        self.assertIn('00:00:00,125 --> 00:00:00,375',srt)

    def test_r19_selected_window_srt_drops_only_cues_beyond_input_day(self):
        _,timed,srt=self.exported([('inside',.125,.5,'到午夜'),('outside',.75,1,'越界')],start=86399.75)
        self.assertEqual(len(json.loads(timed)['cues']),2)
        self.assertIn('23:59:59,875 --> 24:00:00,000',srt)
        self.assertIn('到午夜',srt)
        self.assertNotIn('越界',srt)

    def test_r20_exported_srt_matches_timed_json_in_later_sampled_analysis(self):
        _,timed,srt = self.exported([('a',.125,.375,'the same utterance')],start=2)
        frames, manifest=nodes.StrataVideoSample().run(images=fixture.images(16),fps=4,
                                                       start_s=2,end_s=3,sampling_fps=4)
        observed=[]
        client=mock.Mock()
        def respond(path,body=None,**kwargs):
            if path=='/v1/status':return self.status
            content=body['messages'][-1]['content']
            timed=next(p['text'].split('\n',1)[1] for p in content if p.get('text','').startswith('Timed dialogue evidence:\n'))
            observed.append([(c['start_s'],c['end_s'],c['text']) for c in json.loads(timed)['cues']])
            value=fixture.result('Observed')
            value['dialogue']=[]
            return fixture.completion(value)
        client.request.side_effect=respond
        with mock.patch.object(core,'Client',return_value=client),mock.patch.object(core,'cleanup'):
            for value in (timed,srt):
                nodes.StrataVideoAnalyze().run(self.connection,frames,manifest,timed_transcript=value)
        self.assertEqual(observed, [[(2.125,2.375,'the same utterance')]]*2)


if __name__ == '__main__':
    unittest.main()
