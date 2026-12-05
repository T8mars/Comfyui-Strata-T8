"""Ninth pass: restore-at-capacity, partial Windows cleanup, and speech clocks."""
import importlib
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image
import test_video_nodes as fixture
import test_speech as speech_fixture

core, nodes, video = fixture.core, fixture.nodes, fixture.video
progress = importlib.import_module(core.__package__+'.video_progress')
speech = speech_fixture.speech


class Qwen4NinthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def journal_path(self, key):
        directory = core.HOME/'video-progress'
        directory.mkdir(exist_ok=True)
        return directory/(key+'.json')

    def state(self, key, *, expired=False, payload='quiet stage'):
        path = self.journal_path(key)
        data = {'contract_version':1,'config':{'fixture':True}, 'expires':time.time()+(-60 if expired else 3600),
                'responses':{'e'*64:{'text':payload}}}
        path.write_text(json.dumps(data),encoding='utf-8')
        return path

    def journal(self):
        return progress.Journal('a'*64,{'fixture':True})

    def test_r11_restored_expiry_frees_the_last_record_slot(self):
        stale = self.state(f'{0:064x}',expired=True)
        for i in range(1,128):
            self.state(f'{i:064x}')
        self.assertLess(abs(time.time()-stale.stat().st_mtime),60)
        self.assertEqual(self.journal().value['responses'],{})
        self.assertFalse(stale.exists())
        self.assertEqual(len(list(stale.parent.glob('*.json'))),127)

    def test_r12_live_records_at_the_limit_are_kept_byte_for_byte(self):
        paths = [self.state(f'{i:064x}') for i in range(128)]
        before = {p:p.read_bytes() for p in paths}
        old = time.time()-2*86400
        os.utime(paths[0],(old,old))
        with self.assertRaisesRegex(core.StrataError,'Clear older saved video progress'):
            self.journal()
        self.assertEqual({p:p.read_bytes() for p in paths},before)

    def test_r13_restored_expiry_frees_storage_for_existing_task(self):
        journal = self.journal()
        journal.record({'stage':1},{'text':'accepted checkpoint'})
        journal.commit()
        stale = self.state('b'*64,expired=True,payload='legacy '*200)
        self.assertGreater(stale.stat().st_size,1024)
        journal.record({'stage':2},{'text':'accepted second checkpoint'})
        with mock.patch.object(progress,'MAX_TOTAL',1024):
            journal.commit()
        self.assertFalse(stale.exists())
        self.assertEqual(len(self.journal().value['responses']),2)

    def test_r14_live_storage_limit_still_preserves_committed_data(self):
        journal = self.journal()
        journal.record({'stage':1},{'text':'retained checkpoint'})
        journal.commit()
        committed = journal.path.read_bytes()
        live = self.state('b'*64,payload='recent '*200)
        other = live.read_bytes()
        journal.record({'stage':2},{'text':'unpublished'})
        with mock.patch.object(progress,'MAX_TOTAL',1024):
            with self.assertRaisesRegex(core.StrataError,'storage is full'):
                journal.commit()
        self.assertEqual(journal.path.read_bytes(),committed)
        self.assertEqual(live.read_bytes(),other)
        self.assertEqual(len(journal.pending),1)

    def test_r15_locked_expired_own_state_is_ignored_and_retryable(self):
        old = self.state('a'*64,expired=True)
        before = old.read_bytes()
        unlink = Path.unlink
        def locked(path,*args,**kwargs):
            if path == old:raise PermissionError('Windows test double: open handle')
            return unlink(path,*args,**kwargs)
        with mock.patch.object(Path,'unlink',new=locked):
            fresh = self.journal()
            self.assertEqual(fresh.value['responses'],{})
            self.assertEqual(old.read_bytes(),before)
        fresh.record({'stage':2},{'text':'newly accepted'})
        fresh.commit()
        self.assertEqual(list(self.journal().value['responses'].values()),[{'text':'newly accepted'}])

    def sampled_dialogue(self, stamp, *, cue_start, cue_end, times=(1.5,2.), upper=2.25, first_end=None):
        image = Image.new('RGB',(32,24))
        sampled = video.shared().sample_images([image]*len(times), timestamps=list(times), fps=2,
            preselected=True, start_s=1, end_s=upper, source_duration_s=4, max_frames=len(times))
        content = speech_fixture.timed()
        content['cues'][0].update(start_s=cue_start,end_s=cue_end)
        client = mock.Mock()
        def respond(path,body=None,**kwargs):
            if path=='/v1/status':return self.status
            parts=body['messages'][-1]['content']
            value=fixture.result('observed')
            value['dialogue']=[]
            if isinstance(parts,list):
                frames=json.loads(parts[0]['text'])['frames']
                start=stamp if frames[0]['index']==0 else frames[0]['timestamp_s']
                end=first_end if first_end is not None and frames[0]['index']==0 else frames[-1]['timestamp_s']
                value['events']=[{'start_s':start,'end_s':end,'description':'visible',
                    'evidence_frames':[frame['index'] for frame in frames]}]
            return fixture.completion(value)
        client.request.side_effect=respond
        with mock.patch.object(core,'Client',return_value=client),mock.patch.object(core,'cleanup') as release:
            out=nodes.StrataVideoAnalyze().run(self.connection,fixture.images(len(times)),
                json.dumps(sampled.manifest),frames_per_segment=2,timed_transcript=json.dumps(content))
        release.assert_called_once()
        return json.loads(out['result'][1])

    def test_r16_sampled_view_grounds_dialogue_clock_to_cited_frames(self):
        data=self.sampled_dialogue(.35,cue_start=1.35,cue_end=1.6)
        event=data['analysis']['events'][0]
        self.assertEqual((event['start_s'],event['end_s']),(.5,1.))
        self.assertEqual(data['speech']['cues'][0]['start_s'],1.35)

    def test_r17_out_of_stage_dialogue_does_not_validate_an_event(self):
        with self.assertRaisesRegex(nodes.StructuredOutputError,'outside its evidence'):
            self.sampled_dialogue(.5,cue_start=3.1,cue_end=3.2,times=(1.5,2,3,3.5),upper=3.75,first_end=2.1)

    def test_r18_local_dialogue_does_not_excuse_an_unrelated_time(self):
        with self.assertRaisesRegex(nodes.StructuredOutputError,'outside its evidence'):
            self.sampled_dialogue(.32,cue_start=1.35,cue_end=1.6)

    def fake_asr(self,config):
        client = mock.Mock()
        def respond(path,body=None,**kwargs):
            if path=='/v1/asr/settings':return config
            if path=='/v1/audio/transcribe':return speech_fixture.timed()
            raise AssertionError('Unexpected ASR command '+path)
        client.request.side_effect=respond
        return client

    def test_r19_incompatible_asr_settings_fail_with_actionable_error(self):
        invalid = ({'error':{'message':'settings not available'}},
                   {'settings':None,'capabilities':{'supported':True}},
                   {'settings':{},'capabilities':None},
                   {'settings':{},'capabilities':{'supported':True,'expected_device_guard':True}},
                   {'settings':{'device':'cuda'},'capabilities':{'supported':'true'}})
        for config in invalid:
            client = self.fake_asr(config)
            with self.subTest(config=config),mock.patch.object(core,'Client',return_value=client):
                with self.assertRaisesRegex(core.StrataError,'ASR settings.*incompatible'):
                    speech.prepare(self.connection,audio=speech_fixture.SpeechMediaAndTransport.audio(),
                                   enable_asr=True,start_s=0,end_s=1)
                self.assertEqual([c.args[0] for c in client.request.call_args_list],['/v1/asr/settings'])

    def test_r20_older_cpu_asr_settings_remain_usable(self):
        client = self.fake_asr({'settings':{'channel':'mean'},'capabilities':{'supported':True}})
        with mock.patch.object(core,'Client',return_value=client):
            result=speech.prepare(self.connection,audio=speech_fixture.SpeechMediaAndTransport.audio(),
                                  enable_asr=True,start_s=0,end_s=1)
        self.assertEqual(result['cues'][0]['id'],'u1')
        self.assertEqual([c.args[0] for c in client.request.call_args_list],['/v1/asr/settings','/v1/audio/transcribe'])
        self.assertNotIn('expected_device',client.request.call_args.args[1])
