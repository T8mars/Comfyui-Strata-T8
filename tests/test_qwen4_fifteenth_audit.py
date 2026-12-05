"""Service load confirmation and original-clock metadata for accumulated VIDEO."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import threading
import unittest
from unittest import mock

import jsonschema
import test_video_nodes as fixture
from test_audit_round2 import idle_status
from test_video_audit20_second import official_list, MODULE

core, nodes, video = fixture.core, fixture.nodes, fixture.video


class FifteenthAudit(unittest.TestCase):
    setUp = fixture.VideoLease.setUp

    def load_service(self, *, before, after, during=None):
        calls, loaded = [], []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def reply(self, status, value):
                raw = json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def do_GET(self):
                calls.append((self.path,None))
                self.reply(200, before if len(calls)==1 else after)
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path,body))
                if self.path!='/v1/load':
                    self.reply(500,{'error':'unexpected service mutation'})
                    return
                active=during or before['model']
                if body.get('model') not in (None,active):
                    self.reply(404,{'error':{'message':'model not found'}})
                    return
                loaded.append(active)
                self.reply(200,{'status':'loaded'})
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        core.save_profile('load-test',{'mode':'external','url':f'http://127.0.0.1:{server.server_port}',
                                      'allow_lifecycle':True,'cleanup_timeout_s':.3})
        return core.Connection('load-test'),calls,loaded

    def load_status(self, model='current-model', instance='instance-before', loaded=False):
        value=idle_status(model=model,loaded=loaded)
        if instance is not None:value['instance_id']=instance
        return value

    def test_r11_load_posts_explicitly_selected_model_and_keeps_passthrough(self):
        connection,calls,loaded=self.load_service(before=self.load_status(),after=self.load_status(loaded=True))
        output=nodes.StrataControl().run(connection,'load',text='keep original workflow text')
        self.assertEqual(loaded,['current-model'])
        self.assertEqual(calls,[('/v1/status',None),('/v1/load',{'model':'current-model'}),('/v1/status',None)])
        self.assertEqual(output['result'][2],'keep original workflow text')
        self.assertTrue(json.loads(output['result'][1])['loaded'])

    def test_r12_same_model_new_server_instance_does_not_confirm_old_load(self):
        connection,calls,_=self.load_service(before=self.load_status(),
            after=self.load_status(instance='instance-restarted',loaded=True))
        with self.assertRaisesRegex(core.StrataError,'changed before load confirmation'):
            nodes.StrataControl().run(connection,'load',text='do not publish')
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/load','/v1/status'])

    def test_r13_model_change_is_not_confirmed_even_with_legacy_status(self):
        connection,calls,_=self.load_service(before=self.load_status(instance=None),
            after=self.load_status('replacement-model',instance=None,loaded=True))
        with self.assertRaisesRegex(core.StrataError,'changed before load confirmation'):
            core.control(connection,'load')
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/load','/v1/status'])

    def test_r14_model_switch_before_load_never_loads_the_replacement(self):
        connection,calls,loaded=self.load_service(before=self.load_status(),during='replacement-model',
            after=self.load_status('replacement-model',instance='replacement-instance',loaded=True))
        with self.assertRaisesRegex(core.StrataError,'HTTP 404.*model not found|service identity changed'):
            core.control(connection,'load')
        self.assertEqual(loaded,[])
        self.assertEqual(calls[:2],[('/v1/status',None),('/v1/load',{'model':'current-model'})])
        self.assertNotIn('/v1/unload',[path for path,_ in calls])

    def test_r15_legacy_stable_model_without_instance_still_loads(self):
        connection,calls,loaded=self.load_service(before=self.load_status(instance=None),
            after=self.load_status(instance=None,loaded=True))
        status=core.control(connection,'load')
        self.assertEqual((status['model'],status['loaded']),('current-model',True))
        self.assertEqual(loaded,['current-model'])
        self.assertEqual([path for path,_ in calls],['/v1/status','/v1/load','/v1/status'])

    def composite(self):
        from tools.test_strata_video import write_video
        obj,module=official_list()
        module.VideoFromFile.get_stream_source=lambda item: item._VideoFromFile__file
        for i,times in enumerate(([0,.14,.39,.84],[0,.24,.58,.83])):
            path=core.HOME/f'short-vfr-{i}.mkv'
            write_video(path,times,origin=3*i,rate=10)
            obj.videos[i]._VideoFromFile__file=path
        return obj,module

    def sample(self, *, start=0, stop=None, strategy='source-index', fps=2, cap=8, media=None):
        obj,module=media if media is not None else self.composite()
        with mock.patch.dict(sys.modules,{MODULE:module}):
            return video.sample_input(video=obj,start_s=start,end_s=stop,
                                      sampling_strategy=strategy,sampling_fps=fps,max_frames=cap,max_pixels=65536)

    @staticmethod
    def targets(sampled):
        origin=sampled.manifest['source']['time_origin_s']
        return [item['source_timestamp_s']-origin for item in sampled.manifest['frames']]

    def test_r16_original_composite_manifest_lists_actual_vfr_targets(self):
        sampled=self.sample()
        manifest=video.shared().validate_manifest(sampled.manifest,4)
        targets=self.targets(sampled)
        self.assertEqual(len(targets),4)
        self.assertNotAlmostEqual(targets[1]-targets[0],targets[2]-targets[1])
        self.assertEqual(manifest['sampling']['requested_targets_s'],targets)

    def test_r17_empty_original_window_has_no_fabricated_targets(self):
        with self.assertRaises(video.shared().VideoWindowEmpty) as raised:
            self.sample(start=.17,stop=.23)
        manifest=raised.exception.manifest
        self.assertEqual(manifest['frames'],[])
        self.assertEqual(manifest['sampling']['requested_targets_s'],[])
        self.assertFalse(manifest['coverage']['sampling_completed'])

    def test_r18_original_index_keeps_cut_boundaries_and_per_window_counts(self):
        sampled=self.sample(cap=2)
        manifest=video.shared().validate_manifest(sampled.manifest,2)
        source=manifest['source']
        self.assertEqual(source['indexed_frame_count'],8)
        self.assertEqual(source['indexed_window_frame_counts'],[2,2,2,2])
        self.assertEqual([f['component_index'] for f in manifest['frames']],[0,0])
        first_child_end=source['indexed_window_edges_s'][2]
        self.assertGreater(first_child_end,.84)
        self.assertAlmostEqual(source['indexed_window_edges_s'][-1],source['duration_s'])

    def test_r19_uniform_composite_keeps_global_grid(self):
        sampled=self.sample(stop=.9,strategy='uniform',fps=2)
        manifest=video.shared().validate_manifest(sampled.manifest,len(sampled.frames))
        self.assertEqual(manifest['sampling']['requested_targets_s'],[0,.5])
        self.assertNotEqual(self.targets(sampled),[0,.5])
        self.assertEqual(manifest['coverage']['sample_count'],2)

    def test_r20_late_composite_original_window_uses_composite_clock(self):
        media=self.composite()
        first=self.sample(media=media)
        cut=first.manifest['source']['indexed_window_edges_s'][1]
        sampled=self.sample(media=media,start=cut+.12,stop=cut+.75,strategy='source',fps=20,cap=6)
        manifest=video.shared().validate_manifest(sampled.manifest,2)
        self.assertEqual([f['component_index'] for f in manifest['frames']],[1,1])
        self.assertEqual(manifest['sampling']['requested_targets_s'],self.targets(sampled))
        self.assertTrue(manifest['coverage']['sampling_completed'])
        self.assertFalse(manifest['coverage']['frame_cap_applied'])
