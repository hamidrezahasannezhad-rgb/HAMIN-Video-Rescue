# -*- coding: utf-8 -*-
"""Unit tests for HAMIN Video Rescue 2.1 logic. Run: python test_logic.py"""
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
        self.assertEqual(hv.VERSION, '2.1')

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
        self.assertGreater(hv.estimate_required(60, '1080'), hv.estimate_required(60, '720'))
        self.assertGreater(hv.estimate_required(60, '720'), 1024 * 1024)
        self.assertEqual(hv.estimate_required(0, '1080'), 1024 * 1024)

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
