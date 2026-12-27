# -*- coding: utf-8 -*-
"""Unit tests for HAMIN Video Rescue 2.2 logic. Run: python test_logic.py"""
import ctypes
import os
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import hamin_video as hv


class LogicTests(unittest.TestCase):
    def test_version(self):
        self.assertEqual(hv.VERSION, '2.4-beta')

    def test_filter_sdr(self):
        v = {'color_transfer': 'bt709', 'color_space': 'bt709'}
        f, hdr = hv.filter_for(v, '1080')
        self.assertFalse(hdr)
        self.assertNotIn('tonemap', f)
        self.assertIn('fps=30', f)
        self.assertIn('min(iw,1920)', f)
        self.assertIn('force_divisible_by=2', f)
        self.assertIn('format=yuv420p', f)
        self.assertIn('setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv', f)

    def test_filter_hlg_and_pq_tonemap(self):
        for trc in ('arib-std-b67', 'smpte2084'):
            v = {'color_transfer': trc, 'color_space': 'bt2020nc'}
            f, hdr = hv.filter_for(v, '720')
            self.assertTrue(hdr)
            self.assertIn('zscale=t=linear', f)
            self.assertIn('tonemap=tonemap=hable', f)
            self.assertIn('zscale=t=bt709:m=bt709:r=tv', f)
            self.assertIn('setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv', f)
            self.assertIn('min(iw,1280)', f)
            self.assertIn('min(ih,720)', f)

    def test_filter_dovi_with_hdr_is_tonemapped(self):
        v = {'color_transfer': 'arib-std-b67', 'color_space': 'bt2020nc', 'codec_tag_string': 'dvh1',
             'side_data_list': [{'side_data_type': 'DOVI configuration record'}]}
        f, hdr = hv.filter_for(v, '1080')
        self.assertTrue(hdr)
        self.assertIn('tonemap', f)

    def test_filter_dovi_or_unknown_wide_gamut_goes_to_manual_review(self):
        cases = [
            {'color_transfer': 'unknown', 'color_space': 'bt2020nc', 'codec_tag_string': 'dvh1'},
            {'color_transfer': 'unknown', 'color_space': 'bt2020nc', 'side_data_list': [{'side_data_type': 'Dolby Vision'}]},
            {'color_transfer': None, 'color_space': 'bt2020nc'},
            {'color_transfer': 'unspecified', 'color_space': 'bt2020nc'},
        ]
        for v in cases:
            with self.assertRaises(RuntimeError):
                hv.filter_for(v, '1080')

    def test_estimate_required(self):
        # The estimate uses the real 20 Mbps video cap, the 192 kbps audio, a 15% margin and one MiB.
        self.assertEqual(hv.VIDEO_MAXRATE, 20_000_000)
        self.assertEqual(hv.AUDIO_BITRATE, 192_000)
        for seconds, quality in ((60, '1080'), (60, '720'), (3600.5, '1080'), (15, '720')):
            expected = int(seconds * (20_000_000 + 192_000) / 8 * 1.15) + 1024 * 1024
            self.assertEqual(hv.estimate_required(seconds, quality), expected)
        self.assertGreater(hv.estimate_required(60, '1080'), 1024 * 1024)
        self.assertEqual(hv.estimate_required(0, '1080'), 1024 * 1024)
        self.assertEqual(hv.estimate_required(-5, '1080'), 1024 * 1024)
        # An hour of video must be estimated above the real 20 Mbps ceiling, not the old 12 Mbps one.
        hour = hv.estimate_required(3600, '1080')
        self.assertGreater(hour, 3600 * 20_000_000 / 8)
        self.assertGreater(hour, int(3600 * (20_000_000 + 192_000) / 8))

    def test_disk_space_check(self):
        usage = namedtuple('usage', 'total used free')
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(hv.shutil, 'disk_usage', return_value=usage(10 ** 12, 0, 500 * 1024 * 1024)):
                free = hv.ensure_space(td, 100 * 1024 * 1024)
                self.assertEqual(free, 500 * 1024 * 1024)
            with mock.patch.object(hv.shutil, 'disk_usage', return_value=usage(10 ** 12, 0, 10 * 1024 * 1024)):
                with self.assertRaises(ValueError):
                    hv.ensure_space(td, 100 * 1024 * 1024)
            with mock.patch.object(hv.shutil, 'disk_usage', return_value=usage(10 ** 12, 0, 310 * 1024 * 1024)):
                # 100 MB needed + 200 MB reserve fits in 310 MB.
                hv.ensure_space(td, 100 * 1024 * 1024)
            with mock.patch.object(hv.shutil, 'disk_usage', return_value=usage(10 ** 12, 0, 299 * 1024 * 1024)):
                with self.assertRaises(ValueError):
                    hv.ensure_space(td, 100 * 1024 * 1024)

    def test_encode_args_threads_and_sync_options(self):
        v = {'index': 0, 'color_transfer': 'bt709', 'color_space': 'bt709'}
        a = {'index': 1}
        args, hdr = hv.encode_args('in.mov', 'out.mp4', v, a, '1080', 4)
        self.assertEqual(args[args.index('-threads') + 1], '4')
        self.assertEqual(args[args.index('-filter_threads') + 1], '4')
        self.assertEqual(args[args.index('-af') + 1], 'aresample=async=1:first_pts=0')
        self.assertEqual(args[args.index('-fps_mode') + 1], 'cfr')
        self.assertEqual(args[args.index('-r') + 1], '30')
        self.assertEqual(args[args.index('-profile:v') + 1], 'high')
        self.assertEqual(args[args.index('-level:v') + 1], '4.0')
        self.assertEqual(args[args.index('-maxrate') + 1], '20M')
        self.assertEqual(args[args.index('-bufsize') + 1], '40M')
        self.assertEqual(hv.VIDEO_MAXRATE, 20_000_000)
        self.assertEqual(args[args.index('-video_track_timescale') + 1], '30000')
        self.assertIn('+faststart', args)
        self.assertNotIn('-avoid_negative_ts', args)
        self.assertIn('aac_low', args)
        self.assertEqual(args[args.index('-ar') + 1], '48000')
        self.assertEqual(args[args.index('-ac') + 1], '2')

        args2, _ = hv.encode_args('in.mov', 'out.mp4', v, None, '720', 2)
        self.assertNotIn('-af', args2)
        self.assertNotIn('-c:a', args2)
        self.assertEqual(args2[args2.index('-threads') + 1], '2')
        self.assertIn('min(iw,1280)', args2[args2.index('-vf') + 1])

    def test_priority_flags(self):
        if os.name == 'nt':
            self.assertTrue(hv.creationflags(True) & 0x4000)
            self.assertFalse(hv.creationflags(False) & 0x4000)
            p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'], creationflags=hv.creationflags(True))
            try:
                k = ctypes.windll.kernel32
                h = k.OpenProcess(0x1000, False, p.pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                self.assertTrue(h)
                self.assertEqual(k.GetPriorityClass(h), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
                k.CloseHandle(h)
            finally:
                p.kill()
                p.wait()
        else:
            self.assertEqual(hv.creationflags(True), 0)

    def test_list_inputs_and_folder_guard(self):
        with tempfile.TemporaryDirectory() as td:
            s = Path(td) / 's'
            (s / 'sub').mkdir(parents=True)
            (s / 'a.mov').write_bytes(b'x')
            (s / 'sub' / 'b.MP4').write_bytes(b'x')
            (s / 'sub' / 'c.txt').write_text('x')
            (s / 'd.mkv').write_bytes(b'x')
            names = sorted(p.name for p in hv.list_inputs(s))
            self.assertEqual(names, ['a.mov', 'b.MP4', 'd.mkv'])
            self.assertEqual(hv.check_folders(s, Path(td) / 'o'), (s.resolve(), (Path(td) / 'o').resolve()))
            for bad in (s, s / 'sub', Path(td)):
                with self.assertRaises(ValueError):
                    hv.check_folders(s, bad)
            with self.assertRaises(ValueError):
                hv.check_folders(Path(td) / 'nope', Path(td) / 'o')

    def _fake_batch(self, td, names, convert):
        # resolve() gives the same long path form that check_folders() uses (Windows short paths differ).
        source, target = (Path(td) / 'src').resolve(), (Path(td) / 'out').resolve()
        source.mkdir()
        files = []
        for n in names:
            p = source / n
            p.write_bytes(b'x')
            files.append(p)

        def diag(p):
            return {'file': str(p), 'ok': True, 'issues': [], 'notes': [], 'summary': 'SDR H264',
                    'duration': 2.0, 'video_duration': 2.0, 'audio_duration': 2.0, 'has_audio': True,
                    'vfr': False, 'hdr': False, 'color_transfer': 'bt709', 'rotation': 0, 'codec': 'h264',
                    'pix_fmt': 'yuv420p', 'width': 640, 'height': 360}

        logs = []
        stop = hv.threading.Event()
        calls = []

        def fake_convert(p, dst, quality, threads, low_priority, stop_, on_progress, manual=None):
            calls.append(p.name)
            return convert(p, dst, calls, stop)

        with mock.patch.object(hv, 'list_inputs', return_value=files), \
                mock.patch.object(hv, 'diagnose', side_effect=diag), \
                mock.patch.object(hv, 'tool', return_value='ffmpeg'), \
                mock.patch.object(hv, 'convert', side_effect=fake_convert):
            counts = hv.batch(source, target, '1080', logs.append, stop, 2, True, True, None)
        return source, target, files, calls, counts, logs, stop

    def test_pretest_outputs_are_kept_and_not_converted_again(self):
        with tempfile.TemporaryDirectory() as td:
            def ok(p, dst, calls, stop):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b'mp4:' + p.name.encode('utf-8'))
                return 'OK', 'بررسی شد'
            source, target, files, calls, counts, logs, _ = self._fake_batch(
                td, ['1.mov', '2.mov', '3.mov', '4.mov', '5.mov'], ok)
            # Each file is converted exactly once: the three pretest files are not converted again.
            self.assertEqual(calls, ['1.mov', '2.mov', '3.mov', '4.mov', '5.mov'])
            self.assertEqual(counts, {'OK': 5, 'ERROR': 0, 'EXISTS': 0})
            for n in ('1.mov', '2.mov', '3.mov', '4.mov', '5.mov'):
                self.assertTrue((target / (n + '.compatible.mp4')).is_file())
            log_text = '\n'.join(logs)
            self.assertEqual(log_text.count('آزمایش موفق:'), 3)
            self.assertIn('تبدیل گروهی آغاز شد.', log_text)
            self.assertNotIn('\n[1/5] 1.mov', log_text)
            self.assertNotIn('\n[2/5] 2.mov', log_text)
            self.assertNotIn('\n[3/5] 3.mov', log_text)
            self.assertIn('\n[4/5] 4.mov', log_text)
            self.assertIn('\n[5/5] 5.mov', log_text)
            report = next(target.glob('report-*.csv'))
            rows = report.read_text(encoding='utf-8-sig').splitlines()
            self.assertEqual(len(rows), 6)  # header + 5 files
            for row in rows[1:4]:
                self.assertIn(',OK,', row)
                self.assertIn('حفظ شد', row)
            self.assertTrue('پایان | موفق 5 | خطا 0 | موجود 0' in logs[-1])

    def test_pretest_rerun_does_not_fail_on_existing_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            def ok(p, dst, calls, stop):
                if dst.exists():
                    return 'EXISTS', 'موجود'
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b'mp4')
                return 'OK', 'بررسی شد'
            source, target, files, calls, counts, logs, _ = self._fake_batch(td, ['1.mov', '2.mov'], ok)
            self.assertEqual(counts, {'OK': 2, 'ERROR': 0, 'EXISTS': 0})
            again = []
            with mock.patch.object(hv, 'list_inputs', return_value=files), \
                    mock.patch.object(hv, 'diagnose') as dg, \
                    mock.patch.object(hv, 'tool', return_value='ffmpeg'), \
                    mock.patch.object(hv, 'convert', side_effect=lambda p, dst, *a: (
                        again.append(p.name), ('EXISTS', 'موجود'))[1]):
                dg.side_effect = lambda p: {'duration': 2.0, 'issues': [], 'notes': [], 'summary': 'SDR'}
                logs2 = []
                counts2 = hv.batch(source, target, '1080', logs2.append, hv.threading.Event(), 2, True, True, None)
            # Existing outputs pass the pretest and are not converted again.
            self.assertEqual(counts2, {'OK': 0, 'ERROR': 0, 'EXISTS': 2})
            self.assertEqual(again, [])
            dg.assert_not_called()

    def test_auto_steps_for_older_video(self):
        self.assertEqual(hv.choose_adjustment([(60, 165, 11)] * 5), (12, 9))
        self.assertEqual(hv.choose_adjustment([(38, 196, 24)] * 5), (8, 3))
        self.assertEqual(hv.choose_adjustment([(60, 165, 1)] * 5), (0, 0))
        self.assertEqual(hv.choose_adjustment([(24, 162, 23), (31, 158, 32), (24, 157, 27),
                                               (23, 153, 24), (23, 152, 25)]), (8, 0))

    def test_color_guards(self):
        flat = [(55, 186, 16)] * 5
        self.assertEqual(hv.choose_adjustment(flat), (8, 6))
        for frame in [(16, 235, 16), (50, 180, 0), (50, 180, 70), (85, 100, 8)]:
            self.assertEqual(hv.choose_adjustment(flat[:4] + [frame]), (0, 0))

    def test_independent_auto_corrections(self):
        self.assertEqual(hv.choose_adjustment([(25, 224, 19)] * 5), (8, 0))
        self.assertEqual(hv.choose_adjustment([(60, 191, 37)] * 5), (0, 6))
        self.assertEqual(hv.choose_adjustment([(25, 224, 32)] * 5), (0, 0))
        self.assertEqual(hv.choose_adjustment([(60, 191, 19)] * 2), (0, 0))

    def test_hlg_and_pq_are_separate(self):
        v = dict(color_space='bt2020nc', color_transfer='arib-std-b67', index=0)
        vf, _ = hv.filter_for(v, '1080')
        self.assertIn('npl=190', vf)
        self.assertIn('desat=0:peak=10', vf)
        self.assertLess(vf.index('format=yuv420p10le'), vf.index('tonemap='))
        v['color_transfer'] = 'smpte2084'
        self.assertNotIn('npl=190', hv.filter_for(v, '1080')[0])

    def test_manual_and_tv_quality(self):
        v = dict(color_space='bt709', color_transfer='bt709', index=0)
        fx, _ = hv.color_plan(None, v, 5, '1080', 2, True, (8, 0))
        self.assertEqual(fx, 'hue=s=1.080,')
        args, _ = hv.encode_args('a', 'b', v, None, '1080', 2, fx)
        self.assertEqual(args[args.index('-crf')+1], '16')
        self.assertEqual(args[args.index('-preset')+1], 'slow')
        self.assertEqual(args[args.index('-vf')+1].count('hue='), 1)
        self.assertEqual(hv.color_plan(None, v, 5, '1080', 2, True, (0, 0))[0], '')

    def test_torn_journal(self):
        with tempfile.TemporaryDirectory() as td:
            j, dst = Path(td)/'journal', Path(td)/'video'
            dst.write_bytes(b'video')
            hv.remember(j, 'first', [1, 2], dst, ['720', 'auto-v1'])
            with j.open('ab') as f:
                f.write(b'{"file":"lost')
            hv.remember(j, 'next', [1, 3], dst, ['720', 'auto-v1'])
            self.assertEqual(set(hv.load_resume(j)), {'first', 'next'})

    def test_failed_pretest_removes_its_outputs_and_aborts(self):
        with tempfile.TemporaryDirectory() as td:
            def first_ok_second_fail(p, dst, calls, stop):
                if p.name == '2.mov':
                    return 'ERROR', 'خراب'
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b'mp4')
                return 'OK', 'بررسی شد'
            source, target, files, calls, counts, logs, _ = self._fake_batch(
                td, ['1.mov', '2.mov', '3.mov'], first_ok_second_fail)
            self.assertEqual(calls, ['1.mov', '2.mov', '3.mov'])
            self.assertEqual(counts, {'OK': 0, 'ERROR': 1, 'EXISTS': 0})
            self.assertFalse((target / '1.mov.compatible.mp4').exists())
            self.assertFalse((target / '3.mov.compatible.mp4').exists())
            self.assertIn('تبدیل گروهی آغاز نشد', '\n'.join(logs))
            report = next(target.glob('report-*.csv')).read_text(encoding='utf-8-sig').splitlines()
            self.assertEqual(len(report), 2)
            self.assertIn('2.mov', report[1])
            self.assertIn(',ERROR,', report[1])

    def test_stop_after_current_file_keeps_finished_file(self):
        with tempfile.TemporaryDirectory() as td:
            def ok_then_stop(p, dst, calls, stop):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b'mp4')
                if p.name == '2.mov':
                    stop.set()  # user presses Stop while this file is being converted
                return 'OK', 'بررسی شد'
            source, target, files, calls, counts, logs, stop = self._fake_batch(
                td, ['1.mov', '2.mov', '3.mov', '4.mov'], ok_then_stop)
            # Pretest files 1 and 2; after 2 finishes and is saved, the batch does not continue.
            self.assertEqual(calls, ['1.mov', '2.mov'])
            self.assertEqual(counts, {'OK': 2, 'ERROR': 0, 'EXISTS': 0})
            self.assertTrue((target / '1.mov.compatible.mp4').is_file())
            self.assertTrue((target / '2.mov.compatible.mp4').is_file())
            self.assertFalse((target / '3.mov.compatible.mp4').exists())
            self.assertFalse((target / '4.mov.compatible.mp4').exists())
            self.assertIn('توقف درخواست شد', '\n'.join(logs))

    def test_stop_in_main_loop_finishes_current_file(self):
        with tempfile.TemporaryDirectory() as td:
            def ok_then_stop(p, dst, calls, stop):
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(b'mp4')
                if p.name == '4.mov':
                    stop.set()
                return 'OK', 'بررسی شد'
            source, target, files, calls, counts, logs, stop = self._fake_batch(
                td, ['1.mov', '2.mov', '3.mov', '4.mov', '5.mov'], ok_then_stop)
            self.assertEqual(calls, ['1.mov', '2.mov', '3.mov', '4.mov'])
            self.assertEqual(counts, {'OK': 4, 'ERROR': 0, 'EXISTS': 0})
            self.assertTrue((target / '4.mov.compatible.mp4').is_file())
            self.assertFalse((target / '5.mov.compatible.mp4').exists())
            log_text = '\n'.join(logs)
            self.assertIn('توقف درخواست شد', log_text)
            self.assertIn('پردازش فایل‌های بعدی انجام نشد', log_text)

    def test_convert_has_no_stop_abort(self):
        # convert() must finish, verify and save the current file even when stop is set.
        import inspect
        src = inspect.getsource(hv.convert)
        self.assertNotIn('stop.is_set()', src)
        self.assertIn('verify_output', src)

    def test_diagnose_fields_without_ffmpeg(self):
        rec = hv.diagnose(tempfile.gettempdir() + '/does-not-exist-hamin.mov')
        self.assertFalse(rec['ok'])
        self.assertTrue(rec['issues'])
        self.assertEqual(rec['duration'], 0.0)

    def test_helpers(self):
        self.assertEqual(hv.rotation_of({'side_data_list': [{'rotation': -90}]}), 270)
        self.assertEqual(hv.rotation_of({'tags': {'rotate': '90'}}), 90)
        self.assertEqual(hv.rate_value('30/1'), 30.0)
        self.assertEqual(hv.rate_value('bad'), 0.0)
        self.assertTrue(hv.is_dovi({'codec_tag_string': 'dvh1'}))
        self.assertEqual(hv.fa_digits('100'), '۱۰۰')


if __name__ == '__main__':
    unittest.main(verbosity=2)
