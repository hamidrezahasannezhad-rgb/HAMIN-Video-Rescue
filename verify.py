# -*- coding: utf-8 -*-
"""End-to-end tests of the built EXE on Windows. Run: python verify.py [path-to-exe]"""
import array
import csv
import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

ENC = str(Path('original-encoder.exe').resolve())
PRB = str(Path('original-probe.exe').resolve())
EXE = Path(sys.argv[1] if len(sys.argv) > 1 else 'dist/HAMIN-Video-Rescue.exe').resolve()
ROOT = Path.cwd() / 'verify-work'
ENV = dict(os.environ, PATH=os.environ['SystemRoot'] + '\\System32')

OK_FILES = {
    '01 HLG HDR.mov': (1280, 720, True),
    '02 SDR 1080p.mp4': (1920, 1080, True),
    '03 VFR Sync.mkv': (1280, 720, True),
    '04 No Audio.avi': (640, 480, False),
    '05 Multi Tracks.mkv': (640, 360, True),
    '06 PQ HDR.mkv': (640, 360, True),
    '08 Small 15fps.mp4': (640, 360, False),
    '09 Clip.3gp': (320, 240, True),
    '10 Clip.m2ts': (320, 240, True),
    '11 Odd Size.mkv': None,
    'sub/13 Portrait HDR.mov': (720, 1280, True),
}
ERR_FILES = {'07 Unknown Color.mkv', '12 Corrupt.mov'}


def enc(*args):
    r = sp.run([ENC, '-hide_banner', '-nostdin', '-v', 'error', '-y'] + [str(a) for a in args],
               stdout=sp.PIPE, stderr=sp.PIPE, text=True)
    if r.returncode:
        raise RuntimeError('input generation failed: ' + r.stderr[-800:])


def probe(path):
    return json.loads(sp.check_output([PRB, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)]))


def streams(info, kind):
    return [s for s in info['streams'] if s['codec_type'] == kind]


def first_pts(path, sel):
    out = sp.run([PRB, '-v', 'error', '-select_streams', sel, '-read_intervals', '%+0.3',
                  '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'csv=p=0', str(path)],
                 stdout=sp.PIPE, stderr=sp.PIPE, text=True).stdout
    vals = []
    for line in out.splitlines():
        try:
            vals.append(float(line.strip().rstrip(',')))
        except ValueError:
            pass
    return min(vals) if vals else None


def audio_samples(path, seconds=None):
    args = [ENC, '-v', 'error', '-i', str(path), '-map', '0:a:0']
    if seconds:
        args += ['-t', str(seconds)]
    args += ['-ac', '1', '-ar', '8000', '-f', 's16le', '-']
    raw = sp.check_output(args)
    arr = array.array('h')
    arr.frombytes(raw)
    return arr


def onsets(path, windows):
    """Find the start of each tone (1000 Hz) in a decoded 8 kHz mono sample array."""
    arr = audio_samples(path)
    out = []
    win = 80  # 10 ms
    for lo, hi in windows:
        found = None
        start = int(lo * 8000)
        for i in range(start, min(int(hi * 8000), len(arr) - win)):
            loud = 0
            for x in arr[i:i + win]:
                if abs(x) > 3000:
                    loud += 1
            if loud >= 50:
                j = max(0, i - win)
                while j < i + win and abs(arr[j]) <= 3000:
                    j += 1
                found = j / 8000.0
                break
        out.append(found)
    return out


def zero_crossings(path):
    arr = audio_samples(path, 1.0)
    return sum(1 for i in range(1, len(arr)) if (arr[i - 1] < 0) != (arr[i] < 0))


def read_report(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def newest(directory, pattern):
    items = sorted(Path(directory).glob(pattern), key=lambda p: p.stat().st_mtime)
    assert items, f'missing {pattern} in {directory}'
    return items[-1]


def snapshot(directory):
    snap = {}
    for p in sorted(Path(directory).rglob('*')):
        if p.is_file():
            snap[str(p.relative_to(directory))] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return snap


def run_exe(args, timeout=600):
    p = sp.run([str(EXE)] + [str(a) for a in args], cwd=str(EXE.parent), env=ENV, timeout=timeout,
               stdout=sp.PIPE, stderr=sp.PIPE)
    return p.returncode


def check_media(path, in_path, w, h, audio=True):
    assert path.is_file(), f'output missing: {path}'
    info = probe(path)
    src = probe(in_path)
    head = path.read_bytes()[:65536]
    assert head.find(b'ftyp') != -1 and head.find(b'moov') != -1
    assert head.find(b'mdat') == -1 or head.find(b'moov') < head.find(b'mdat'), 'moov is not before mdat (faststart)'
    v = streams(info, 'video')[0]
    assert v['codec_name'] == 'h264', v
    assert v.get('profile') == 'High' and int(v.get('level', 0)) == 40, (v.get('profile'), v.get('level'))
    assert v['pix_fmt'] == 'yuv420p', v['pix_fmt']
    if w is not None:
        assert (int(v['width']), int(v['height'])) == (w, h), (v['width'], v['height'])
    else:
        assert int(v['width']) % 2 == 0 and int(v['height']) % 2 == 0
        sv = streams(src, 'video')[0]
        assert int(v['width']) <= int(sv['width']) and int(v['height']) <= int(sv['height'])
    assert v['r_frame_rate'] == '30/1' and v['avg_frame_rate'] == '30/1', (v['r_frame_rate'], v['avg_frame_rate'])
    assert v.get('color_transfer') == 'bt709' and v.get('color_primaries') == 'bt709' and v.get('color_space') == 'bt709', v
    for sd in v.get('side_data_list', []) or []:
        assert not sd.get('rotation'), sd
    assert str(v.get('tags', {}).get('rotate', '0')) in ('0', 'None')
    sv = streams(src, 'video')[0]
    if w is not None:
        srot = 0
        for sd in sv.get('side_data_list', []) or []:
            if 'rotation' in sd:
                srot = int(round(float(sd['rotation']))) % 360
        sw, sh = int(sv['width']), int(sv['height'])
        if srot in (90, 270):
            sw, sh = sh, sw
        assert (sh > sw) == (int(v['height']) > int(v['width'])), 'orientation changed'
        assert int(v['width']) <= sw and int(v['height']) <= sh, 'upscaled'
    out_audio = streams(info, 'audio')
    ts = in_path.suffix.lower() in ('.m2ts', '.mts')
    if audio:
        assert len(out_audio) == 1, len(out_audio)
        a = out_audio[0]
        assert a['codec_name'] == 'aac' and a.get('profile') == 'LC', a
        assert str(a['sample_rate']) == '48000' and int(a['channels']) == 2, (a['sample_rate'], a['channels'])
        fv, fa = first_pts(path, 'v:0'), first_pts(path, 'a:0')
        assert fv is not None and fa is not None and abs(fv - fa) <= 0.12, (fv, fa)
        assert abs(float(v['duration']) - float(a['duration'])) <= (0.6 if ts else 0.25), (v['duration'], a['duration'])
        assert float(a['duration']) > 0
    else:
        assert len(out_audio) == 0, out_audio
    fmt_tol = 0.35 if ts else 0.25
    assert abs(float(info['format']['duration']) - float(src['format']['duration'])) <= fmt_tol, \
        (info['format']['duration'], src['format']['duration'])
    if v.get('nb_frames'):
        assert abs(int(v['nb_frames']) - float(v['duration']) * 30) <= 4, (v['nb_frames'], v['duration'])
    r = sp.run([ENC, '-hide_banner', '-v', 'error', '-xerror', '-err_detect', 'explode', '-i', str(path),
                '-map', '0:v:0', '-map', '0:a:0?', '-f', 'null', '-'], stdout=sp.PIPE, stderr=sp.PIPE, text=True)
    assert r.returncode == 0, 'full decode failed: ' + r.stderr[-400:]
    return info


def rotate_deg(path):
    try:
        info = probe(path)
        v = streams(info, 'video')[0]
        for sd in v.get('side_data_list', []) or []:
            if 'rotation' in sd:
                return int(round(float(sd['rotation']))) % 360
        return int(str(v.get('tags', {}).get('rotate', '0')) or 0) % 360
    except Exception:
        return 0


def make_rotated(base, out):
    r = sp.run([ENC, '-hide_banner', '-v', 'error', '-y', '-display_rotation', '90', '-i', str(base), '-c', 'copy', str(out)],
               stdout=sp.PIPE, stderr=sp.PIPE, text=True)
    if not (r.returncode == 0 and out.exists() and rotate_deg(out) in (90, 270)):
        r = sp.run([ENC, '-hide_banner', '-v', 'error', '-y', '-i', str(base), '-c', 'copy', '-metadata:s:v:0', 'rotate=90', str(out)],
                   stdout=sp.PIPE, stderr=sp.PIPE, text=True)
    assert r.returncode == 0 and out.exists() and rotate_deg(out) in (90, 270), 'cannot create rotated clip'


def make_inputs(src):
    src.mkdir(parents=True, exist_ok=True)
    enc('-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30:duration=3',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=3',
        '-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params', 'log-level=error', '-pix_fmt', 'yuv420p10le',
        '-vf', 'setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv',
        '-c:a', 'aac', '-b:a', '96k', '-ac', '2', src / '01 HLG HDR.mov')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=30:duration=3',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=3',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '1', '-b:a', '96k',
        src / '02 SDR 1080p.mp4')
    expr = '0.4*sin(2*PI*1000*t)*(between(t,2,2.5)+between(t,12,12.5))'
    enc('-f', 'lavfi', '-i', "testsrc2=size=1280x720:rate=30:duration=15,setpts='PTS+0.01*sin(N)/TB'",
        '-f', 'lavfi', '-i', f"aevalsrc='{expr}|{expr}':s=48000:d=15:c=stereo",
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-fps_mode', 'vfr', '-c:a', 'aac', '-b:a', '96k',
        src / '03 VFR Sync.mkv')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=640x480:rate=25:duration=2', '-c:v', 'mpeg4', '-q:v', '5', src / '04 No Audio.avi')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=30:duration=2',
        '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30:duration=2',
        '-f', 'lavfi', '-i', "aevalsrc='0.4*sin(2*PI*300*t)':s=44100:d=2",
        '-f', 'lavfi', '-i', "aevalsrc='0.4*sin(2*PI*3000*t)':s=48000:d=2",
        '-map', '0:v', '-map', '1:v', '-map', '2:a', '-map', '3:a', '-c:v', 'mpeg4', '-q:v', '5', '-c:a', 'aac',
        src / '05 Multi Tracks.mkv')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=24:duration=2',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
        '-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params', 'log-level=error', '-pix_fmt', 'yuv420p10le',
        '-vf', 'setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv',
        '-c:a', 'aac', '-ac', '1',
        src / '06 PQ HDR.mkv')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=30:duration=2', '-c:v', 'libx265', '-preset', 'ultrafast',
        '-x265-params', 'log-level=error', '-pix_fmt', 'yuv420p10le', '-color_primaries', 'bt2020', '-colorspace', 'bt2020nc',
        src / '07 Unknown Color.mkv')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=15:duration=2', '-c:v', 'libx264', '-preset', 'ultrafast',
        '-pix_fmt', 'yuv420p', src / '08 Small 15fps.mp4')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=15:duration=1.5',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=1.5',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', src / '09 Clip.3gp')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25:duration=1.5',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=1.5',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-f', 'mpegts', src / '10 Clip.m2ts')
    enc('-f', 'lavfi', '-i', 'testsrc2=size=642x482:rate=25:duration=1', '-vf', 'scale=641:481', '-c:v', 'ffv1',
        '-pix_fmt', 'yuv444p', src / '11 Odd Size.mkv')
    (src / '12 Corrupt.mov').write_bytes(b'not a video' * 200)
    sub = src / 'sub'
    sub.mkdir()
    base = ROOT / 'portrait-base.mov'
    enc('-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=60:duration=2',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
        '-c:v', 'libx265', '-preset', 'ultrafast', '-x265-params', 'log-level=error', '-pix_fmt', 'yuv420p10le',
        '-vf', 'setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc:range=tv',
        '-c:a', 'aac', '-b:a', '96k', '-ac', '2', base)
    make_rotated(base, sub / '13 Portrait HDR.mov')
    assert probe(src / '11 Odd Size.mkv')['streams'][0]['width'] == 641


def test_full_batch(src):
    out = ROOT / 'out-full'
    out.mkdir()
    before = snapshot(src)
    rc = run_exe(['--source', src, '--output', out])
    assert rc == 1, f'full batch exit code {rc}'
    rep = read_report(newest(out, 'report-*.csv'))
    log = newest(out, 'log-*.txt').read_text(encoding='utf-8')
    by = {r['source'].replace('\\', '/'): r for r in rep}
    assert set(by) == set(OK_FILES) | ERR_FILES, sorted(by)
    for name in OK_FILES:
        r = by[name]
        assert r['status'] == 'OK', (name, r)
        assert r['output'].replace('\\', '/') == name + '.compatible.mp4', r['output']
        assert 'عیب‌یابی: ' in r['details'] and 'زمان‌بندی خروجی بررسی شد' in r['details'], r['details']
        assert (out / (name + '.compatible.mp4')).is_file()
    # The three pretest films keep their outputs and are not converted a second time.
    for name in list(OK_FILES)[:3]:
        assert 'خروجی آزمایش‌شده حفظ شد' in by[name]['details'], by[name]['details']
        assert 'آزمایش خودکار موفق' in by[name]['details'], by[name]['details']
    for name in list(OK_FILES)[3:]:
        assert 'خروجی آزمایش‌شده حفظ شد' not in by[name]['details'], by[name]['details']
    for name in ERR_FILES:
        assert by[name]['status'] == 'ERROR', by[name]
        assert not (out / (name + '.compatible.mp4')).exists()
    assert 'ویژگی رنگ ویدئو نامشخص' in by['07 Unknown Color.mkv']['details']
    assert 'آزمایش خودکار 3 فیلم اول:' in log, log[-1500:]
    assert log.count('آزمایش موفق:') == 3, log[-1500:]
    assert log.count('خروجی آزمایش‌شده حفظ شد و دوباره تبدیل نمی‌شود:') == 3, log[-1500:]
    assert 'آزمایش خودکار موفق بود. تبدیل گروهی آغاز شد.' in log
    for n, name in enumerate(list(OK_FILES)[:3], 1):
        # A main-loop line starts at the beginning of a line; diagnose lines start with 'عیب‌یابی'.
        assert f'\n[{n}/13] {name}' not in log, f'pretest film converted again in the main loop: {name}'
    assert '\n[4/13] 04 No Audio.avi' in log, log[-1500:]
    assert 'HAMIN Video Rescue 2.3-beta | کیفیت: 1080p | رشته‌ها: 2 | اولویت پایین: بله | آزمایش خودکار سه فیلم اول: بله' in log
    assert 'فضای لازم تقریبی:' in log and 'فضای خالی:' in log
    assert 'HLG HDR' in log and 'PQ HDR' in log and 'چرخش 90 درجه' in log
    assert not [p.name for p in out.iterdir() if p.name.startswith('.hamin-') and not (p.is_file() and p.name == '.hamin-resume-v1.jsonl')], 'temporary folder left behind'
    assert snapshot(src) == before, 'source files changed'
    for name, spec in OK_FILES.items():
        path = out / (name + '.compatible.mp4')
        if spec:
            check_media(path, src / name, spec[0], spec[1], spec[2])
        else:
            check_media(path, src / name, None, None, audio=False)
    # A/V sync: beeps at 2.0 s and 12.0 s keep their place in the converted file, with no drift.
    windows = [(1.5, 2.6), (11.5, 12.6)]
    o_in = onsets(src / '03 VFR Sync.mkv', windows)
    o_out = onsets(out / ('03 VFR Sync.mkv.compatible.mp4'), windows)
    assert all(v is not None for v in o_in + o_out), (o_in, o_out)
    for a, b in zip(o_in, o_out):
        assert abs(a - b) <= 0.06, (o_in, o_out)
    assert abs((o_in[1] - o_in[0]) - (o_out[1] - o_out[0])) <= 0.03, (o_in, o_out)
    for t, b in zip((2.0, 12.0), o_out):
        assert abs(b - t) <= 0.15, (t, b)
    # Only the first audio track (300 Hz) is kept from the multi-track file.
    zc = zero_crossings(out / ('05 Multi Tracks.mkv.compatible.mp4'))
    assert 400 <= zc <= 900, zc
    assert (out / '.hamin-resume-v1.jsonl').stat().st_size > 0
    mtimes = {p.name: p.stat().st_mtime_ns for p in out.iterdir()}
    rc2 = run_exe(['--source', src, '--output', out])
    assert rc2 == 1, rc2
    rep2 = read_report(newest(out, 'report-*.csv'))
    by2 = {r['source'].replace('\\', '/'): r for r in rep2}
    for name in OK_FILES:
        assert by2[name]['status'] == 'EXISTS', (name, by2[name])
        assert 'قبلاً تکمیل شده؛ مشخصات فایل مطابق سابقه است.' in by2[name]['details']
    for name in ERR_FILES:
        assert by2[name]['status'] == 'ERROR', by2[name]
    log2 = newest(out, 'log-*.txt').read_text(encoding='utf-8')
    assert 'ادامه از سابقه؛ آزمایش قبلی تکرار نشد.' in log2, log2[-1500:]
    for p in out.iterdir():
        if p.name in mtimes:
            assert p.stat().st_mtime_ns == mtimes[p.name], 'existing output was changed: ' + p.name
    assert snapshot(src) == before, 'source files changed after rerun'
    print('PASS full batch 1080p: 10 OK, 2 ERROR, pretest kept, reports, source integrity, EXISTS guard, HDR, formats, sync')


def test_720_threads(src):
    s = ROOT / 'src-720'
    s.mkdir()
    shutil.copy2(src / '02 SDR 1080p.mp4', s / '02 SDR 1080p.mp4')
    out = ROOT / 'out-720'
    out.mkdir()
    rc = run_exe(['--source', s, '--output', out, '--quality', '720', '--threads', '4', '--no-pretest'])
    assert rc == 0, f'720 run exit code {rc}'
    rep = read_report(newest(out, 'report-*.csv'))
    assert len(rep) == 1 and rep[0]['status'] == 'OK', rep
    log = newest(out, 'log-*.txt').read_text(encoding='utf-8')
    assert 'کیفیت: 720p | رشته‌ها: 4 | اولویت پایین: بله | آزمایش خودکار سه فیلم اول: خیر' in log
    assert 'آزمایش خودکار 1 فیلم اول:' not in log and 'آزمایش [' not in log
    check_media(out / '02 SDR 1080p.mp4.compatible.mp4', s / '02 SDR 1080p.mp4', 1280, 720, True)
    print('PASS 720p quality, 4 threads, pretest off')


def test_diagnose(src):
    out = ROOT / 'diag'
    out.mkdir()
    rc = run_exe(['--diagnose', '--source', src, '--output', out])
    assert rc == 1, rc
    rep = read_report(newest(out, 'diagnose-*.csv'))
    by = {r['source'].replace('\\', '/'): r for r in rep}
    assert set(by) == set(OK_FILES) | ERR_FILES, sorted(by)
    for name in OK_FILES:
        assert by[name]['status'] == 'INFO', (name, by[name])
    for name in ERR_FILES:
        assert by[name]['status'] == 'ERROR', by[name]
    assert 'HEVC' in by['01 HLG HDR.mov']['details'] and 'HLG HDR' in by['01 HLG HDR.mov']['details']
    assert 'PQ HDR' in by['06 PQ HDR.mkv']['details']
    assert 'چرخش 90 درجه' in by['sub/13 Portrait HDR.mov']['details'] and 'HLG' in by['sub/13 Portrait HDR.mov']['details']
    assert 'بدون صدا' in by['04 No Audio.avi']['details']
    assert 'ویژگی رنگ ویدئو نامشخص' in by['07 Unknown Color.mkv']['details']
    assert not list(out.glob('*.mp4')), 'diagnose mode must not convert'
    print('PASS independent diagnostics for all test files')


def test_pretest_failure(src):
    s = ROOT / 'src-bad'
    s.mkdir()
    (s / '1 Bad.mov').write_bytes(b'broken' * 300)
    shutil.copy2(src / '08 Small 15fps.mp4', s / '2 Good.mp4')
    out = ROOT / 'out-bad'
    out.mkdir()
    before = snapshot(s)
    rc = run_exe(['--source', s, '--output', out])
    assert rc == 1, rc
    log = newest(out, 'log-*.txt').read_text(encoding='utf-8')
    assert 'آزمایش ناموفق: 1 Bad.mov' in log and 'تبدیل گروهی آغاز نشد' in log, log
    assert not (out / '2 Good.mp4.compatible.mp4').exists(), 'output of a failed pretest was left behind'
    assert not [p.name for p in out.iterdir() if p.name.startswith('.hamin-') and not (p.is_file() and p.name == '.hamin-resume-v1.jsonl')], 'temporary folder left behind'
    rep = read_report(newest(out, 'report-*.csv'))
    assert len(rep) == 1 and rep[0]['status'] == 'ERROR' and rep[0]['source'].replace('\\', '/') == '1 Bad.mov', rep
    assert 'آزمایش خودکار ناموفق' in rep[0]['details']
    assert snapshot(s) == before
    print('PASS failed pretest removes its outputs and stops the batch')


def test_guards(src):
    assert run_exe(['--source', src, '--output', src]) == 1, 'same folder was accepted'
    inside = src / 'inside-out'
    assert run_exe(['--source', src, '--output', inside]) == 1, 'nested output was accepted'
    assert not inside.exists()
    assert run_exe(['--source', src / 'sub', '--output', src]) == 1, 'parent output was accepted'
    missing_out = ROOT / 'out-missing'
    assert run_exe(['--source', ROOT / 'missing-src', '--output', missing_out]) == 1, 'missing source was accepted'
    assert not missing_out.exists()
    assert run_exe(['--source', src]) == 2, 'missing --output was accepted'
    print('PASS folder guards and argument errors')


def test_gui():
    p = sp.Popen([str(EXE)], cwd=str(EXE.parent), env=ENV)
    try:
        import ctypes
        for _ in range(120):
            if ctypes.windll.user32.FindWindowW(None, 'HAMIN Video Rescue  2.3  |  آرشیو فیلم‌های حامین'):
                break
            time.sleep(1)
        else:
            raise RuntimeError('GUI window not found')
        print('PASS GUI exe window opened')
    finally:
        sp.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], stdout=sp.DEVNULL, stderr=sp.DEVNULL)


def main():
    assert EXE.is_file(), f'missing EXE: {EXE}'
    if ROOT.exists():
        shutil.rmtree(ROOT)
    ROOT.mkdir()
    t0 = time.time()
    src = ROOT / 'src'
    make_inputs(src)
    print('test inputs built in %.0fs' % (time.time() - t0))
    test_full_batch(src)
    test_720_threads(src)
    test_diagnose(src)
    test_pretest_failure(src)
    test_guards(src)
    test_gui()
    print('ALL EXE TESTS PASSED in %.0fs' % (time.time() - t0))


if __name__ == '__main__':
    main()
