"""Caller-owned media cursors and adaptive final-output metadata."""
import io
import pathlib
import unittest
from unittest import mock

import test_video_nodes as fixture

core,video=fixture.core,fixture.video


class SixteenthAudit(unittest.TestCase):
    setUp=fixture.VideoLease.setUp

    def file_fixture(self,start=None,length=None):
        from tools.test_strata_video import write_video
        path=pathlib.Path(core.HOME)/'sixteenth-vfr.mkv'
        write_video(path,[0,.1,.23,.47,.58,.81,1.1],rate=10)
        source=io.BytesIO(path.read_bytes())
        native=type('VideoFromFile',(),{'get_stream_source':lambda self:source})()
        state=vars(native);state['_VideoFromFile__file']=source
        if start is not None:
            state.update(_VideoFromFile__start_time=start,_VideoFromFile__duration=length,_VideoFromFile__crop=None)
        return native,source

    def sample(self,native,**kwargs):
        return video.file_adapter(native,start_s=kwargs.pop('start_s',0),end_s=kwargs.pop('end_s',.95),
            sampling_fps=kwargs.pop('sampling_fps',2),max_frames=kwargs.pop('max_frames',8),
            max_pixels=65536,cancel=lambda:None,**kwargs)

    def images(self,**kwargs):
        return video.sample_input(images=fixture.images(4),fps=1,timestamps_json='[0,0.2,0.6,1.2]',
            start_s=kwargs.pop('start_s',0),end_s=kwargs.pop('end_s',.95),sampling_fps=1,
            max_frames=kwargs.pop('max_frames',4),max_pixels=131072,**kwargs)

    def test_r11_uniform_file_sampling_keeps_the_callers_initial_cursor(self):
        native,source=self.file_fixture()
        source.seek(7)
        sampled=self.sample(native)
        self.assertEqual([frame.source_timestamp_s for frame in sampled.frames],[0.,.58])
        self.assertEqual(source.tell(),7)

    def test_r12_downstream_can_decode_the_same_buffer_without_extra_seek(self):
        import av
        native,source=self.file_fixture()
        self.sample(native)
        with av.open(source,mode='r') as container:
            frame=next(container.decode(video=0))
        self.assertEqual(frame.pts,0)

    def test_r13_original_index_with_trim_keeps_cursor_and_original_timestamp(self):
        native,source=self.file_fixture(start=.1,length=.8)
        source.seek(3)
        sampled=self.sample(native,max_frames=2,sampling_strategy='source-index')
        self.assertEqual(sampled.manifest['source']['indexed_window_frame_counts'],[2,2,1])
        self.assertEqual([item['source_timestamp_s'] for item in sampled.manifest['frames']],[.1,.23])
        self.assertEqual(source.tell(),3)

    def test_r14_cancelled_sampling_restores_caller_position_before_reraising(self):
        native,source=self.file_fixture()
        source.seek(11)
        def cancel_after_read(stream,**kwargs):
            self.assertIs(stream,source)
            stream.seek(0,io.SEEK_END)
            raise InterruptedError('cancelled after media read began')
        with mock.patch.object(video.shared(),'sample_video',side_effect=cancel_after_read):
            with self.assertRaisesRegex(InterruptedError,'media read began'):
                self.sample(native)
        self.assertEqual(source.tell(),11)

    def test_r15_empty_file_window_restores_cursor_and_surfaces_its_typed_result(self):
        native,source=self.file_fixture()
        source.seek(13)
        with self.assertRaises(video.shared().VideoWindowEmpty) as result:
            self.sample(native,start_s=.25,end_s=.40)
        self.assertEqual(result.exception.manifest['frames'],[])
        self.assertEqual(result.exception.manifest['coverage']['input_window_end_s'],.40)
        self.assertEqual(source.tell(),13)

    def test_r16_adaptive_file_resampling_preserves_the_original_buffer_position(self):
        native,source=self.file_fixture()
        source.seek(9)
        with mock.patch.object(video,'official_type',return_value='VideoFromFile'):
            result=video.sample_input(video=native,start_s=0,end_s=1.2,sampling_fps=3,
                max_frames=4,max_pixels=65536,sampling_strategy='adaptive')
        self.assertEqual(result.manifest['sampling']['strategy'],'adaptive')
        self.assertEqual(len(result.frames),4)
        self.assertEqual(source.tell(),9)

    def test_r17_sparse_adaptive_sampling_reports_its_reached_targets_as_complete(self):
        sampled=self.images(sampling_strategy='adaptive')
        self.assertEqual(sampled.manifest['sampling']['requested_targets_s'],[0.])
        self.assertEqual([frame.source_timestamp_s for frame in sampled.frames],[0.])
        self.assertTrue(sampled.manifest['coverage']['sampling_completed'])
        self.assertFalse(sampled.manifest['coverage']['continuous_observation'])

    def test_r18_empty_adaptive_scan_uses_final_settings_not_temporary_scan_grid(self):
        with self.assertRaises(video.shared().VideoWindowEmpty) as out:
            self.images(start_s=.7,end_s=.8,sampling_strategy='adaptive')
        sampling=out.exception.manifest['sampling']
        self.assertEqual((sampling['sampling_fps'],sampling['max_frames'],sampling['max_pixels']),(1.,4,131072))
        self.assertEqual(sampling['strategy'],'adaptive')
        self.assertEqual(sampling['requested_targets_s'],[])
        self.assertEqual(sampling['scan_frames'],0)
        self.assertFalse(out.exception.manifest['coverage']['sampling_completed'])

    def test_r19_a_missed_adaptive_recapture_does_not_inherit_scan_completion(self):
        # The low-res scan succeeds at 0 and 0.5. During a fresh high-res
        # recapture the source presents 0.6 instead of the selected 0.5.
        values='[0,0.5,0.6,1.2]'
        scan=video.sample_input(images=fixture.images(4),fps=1,timestamps_json=values,
            start_s=0,end_s=.9,sampling_fps=2,max_frames=64,max_pixels=65536)
        first=video.sample_input(images=fixture.images(4),fps=1,timestamps_json=values,
            start_s=0,end_s=.9,sampling_fps=2,max_frames=1,max_pixels=131072)
        later=video.sample_input(images=fixture.images(4),fps=1,timestamps_json=values,
            start_s=.55,end_s=.9,sampling_fps=2,max_frames=1,max_pixels=131072)
        self.assertTrue(scan.manifest['coverage']['sampling_completed'])
        with mock.patch.object(video,'sample_input',side_effect=[scan,first,later]):
            sampled=video.adaptive_input(images=fixture.images(4),fps=1,timestamps_json=values,
                start_s=0,end_s=.9,sampling_fps=2,max_frames=4,max_pixels=131072)
        self.assertEqual(sampled.manifest['sampling']['requested_targets_s'],[0.,.5])
        self.assertEqual([frame.source_timestamp_s for frame in sampled.frames],[0.,.6])
        self.assertFalse(sampled.manifest['coverage']['sampling_completed'])

    def test_r20_uniform_sparse_control_retains_its_own_sampling_grid(self):
        sampled=self.images(end_s=1.2,sampling_strategy='uniform')
        self.assertEqual(sampled.manifest['sampling']['requested_targets_s'],[0.,1.])
        self.assertEqual([frame.source_timestamp_s for frame in sampled.frames],[0.])
        self.assertFalse(sampled.manifest['coverage']['sampling_completed'])
