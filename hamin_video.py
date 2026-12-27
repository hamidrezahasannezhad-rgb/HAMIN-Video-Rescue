# -*- coding: utf-8 -*-
"""HAMIN Video Rescue 2.4 beta. Converts copies only. Never changes source videos."""
import argparse, csv, datetime, json, os, queue, shutil, subprocess, sys, tempfile, threading
from pathlib import Path

import hamin_gui

VERSION = '2.4-beta'
EXTS = {'.mov', '.mp4', '.m4v', '.avi', '.mkv', '.3gp', '.mts', '.m2ts'}
BASE = Path(__file__).resolve().parent
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
AUDIO_FILTER = 'aresample=async=1:first_pts=0'
TOL_DURATION = 0.25
TOL_START = 0.12
THREAD_CHOICES = (2, 4)
# Real encoder limits. The disk-space estimate must use the same video cap as encode_args.
VIDEO_MAXRATE = 20_000_000
AUDIO_BITRATE = 192_000
SPACE_MARGIN = 1.15
SPACE_MIN = 1024 * 1024


def creationflags(low_priority=True):
    flags = CREATE_NO_WINDOW
    if low_priority:
        flags |= BELOW_NORMAL_PRIORITY_CLASS
    return flags if os.name == 'nt' else 0


def tool(name):
    for p in (BASE / (name + '.exe'), BASE / 'ffmpeg' / 'bin' / (name + '.exe'), BASE / name):
        if p.is_file():
            return str(p)
    p = shutil.which(name)
    if not p:
        raise RuntimeError(f'{name} not found. See README.')
    return p


def run(args, low_priority=True):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=creationflags(low_priority), encoding='utf-8', errors='replace')


def checked(args, low_priority=True):
    r = run(args, low_priority)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout or 'FFmpeg error')[-4000:])
    return r.stdout


def run_progress(args, on_time=None, low_priority=True):
    """Run FFmpeg and read its -progress lines from stdout. Raises on failure."""
    with tempfile.TemporaryFile() as errf:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errf, creationflags=creationflags(low_priority))
        try:
            for raw in iter(p.stdout.readline, b''):
                line = raw.decode('utf-8', 'replace').strip()
                if on_time and line.startswith('out_time_us='):
                    try:
                        on_time(int(line.split('=', 1)[1]) / 1000000.0)
                    except ValueError:
                        pass
            p.stdout.close()
            rc = p.wait()
        except BaseException:
            try:
                p.kill()
            except Exception:
                pass
            raise
        errf.seek(0)
        err = errf.read().decode('utf-8', 'replace')
    if rc:
        raise RuntimeError(err[-4000:] or 'FFmpeg error')
    return err


def probe(p):
    return json.loads(checked([tool('ffprobe'), '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(p)]))


def duration(info):
    try:
        return float(info['format']['duration'])
    except (ValueError, KeyError, TypeError):
        return 0.0


def videos(info):
    return [s for s in info['streams'] if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')]


def audios(info):
    return [s for s in info['streams'] if s.get('codec_type') == 'audio']


def stream_duration(stream, fallback):
    try:
        val = float(stream.get('duration'))
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return fallback


def rate_value(text):
    try:
        a, b = str(text).split('/')
        a, b = float(a), float(b)
        return a / b if b else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def rotation_of(stream):
    try:
        for sd in stream.get('side_data_list', []) or []:
            if 'rotation' in sd:
                return int(round(float(sd['rotation']))) % 360
    except (TypeError, ValueError):
        pass
    try:
        return int(round(float(stream.get('tags', {}).get('rotate', 0)))) % 360
    except (TypeError, ValueError):
        return 0


def is_dovi(stream):
    tag = str(stream.get('codec_tag_string', '')).lower()
    side = json.dumps(stream.get('side_data_list', []) or [], ensure_ascii=False).lower()
    return tag in ('dvh1', 'dvhe', 'dva1', 'dvav') or 'dovi' in side or 'dolby vision' in side


def color_problem(v):
    transfer = v.get('color_transfer')
    hdr = transfer in ('arib-std-b67', 'smpte2084')
    unknown_wide = v.get('color_space') == 'bt2020nc' and transfer in (None, 'unknown', 'unspecified')
    if (is_dovi(v) or unknown_wide) and not hdr:
        return 'ویژگی رنگ ویدئو نامشخص است. بررسی دستی لازم است.'
    return None


def filter_for(v, quality):
    transfer = v.get('color_transfer')
    hdr = transfer in ('arib-std-b67', 'smpte2084')
    problem = color_problem(v)
    if problem:
        raise RuntimeError(problem)
    big, small = (1920, 1080) if quality == '1080' else (1280, 720)
    # After auto rotation: respect orientation, never upscale, force even dimensions, CFR 30 fps.
    matrix = {'smpte170m': 'bt601', 'bt470bg': 'bt601', 'bt709': 'bt709',
              'bt2020nc': 'bt2020'}.get(v.get('color_space'))
    options = 'out_range=tv:'
    if not hdr and matrix:
        options += f'in_color_matrix={matrix}:out_color_matrix=bt709:'
    if not hdr and v.get('color_range') == 'pc':
        options += 'in_range=pc:'
    resize = (f"scale={options}w='if(gte(iw,ih),min(iw,{big}),min(iw,{small}))':"
              f"h='if(gte(iw,ih),min(ih,{small}),min(ih,{big}))':"
              'force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1')
    if transfer == 'arib-std-b67' and v.get('color_space') == 'bt2020nc':
        # Disable the FFmpeg bright-pixel desaturation stage here. In HLG home
        # video it can bleach bright skin and create abrupt patches of white.
        # Resize in 10-bit HLG before tone mapping. Includes Dolby Vision 8.4 base layers.
        base = (resize + ',format=yuv420p10le,zscale=t=linear:npl=190,format=gbrpf32le,'
                'zscale=p=bt709,tonemap=tonemap=hable:desat=0:peak=10,'
                'zscale=t=bt709:m=bt709:r=tv,format=yuv420p')
    elif hdr:
        base = ('zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=2,'
                'zscale=t=bt709:m=bt709:r=tv,format=yuv420p,' + resize)
    else:
        base = resize
    filters = (base + ',fps=30,format=yuv420p,'
               'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv')
    return filters, hdr


def diagnose(p):
    """Independent per-file diagnostics. Never writes anything."""
    rec = {'file': str(p), 'ok': False, 'issues': [], 'notes': [], 'summary': '', 'duration': 0.0,
           'video_duration': 0.0, 'audio_duration': 0.0, 'has_audio': False, 'vfr': False, 'hdr': False,
           'color_transfer': None, 'rotation': 0, 'codec': None, 'pix_fmt': None, 'width': 0, 'height': 0}
    try:
        info = probe(p)
    except Exception:
        rec['issues'].append('فایل سالم خوانده نشد.')
        rec['summary'] = 'فایل سالم خوانده نشد.'
        return rec
    vv, aa = videos(info), audios(info)
    d = duration(info)
    rec['duration'] = d
    if not vv:
        rec['issues'].append('مسیر ویدئو پیدا نشد.')
    if d <= 0:
        rec['issues'].append('مدت ورودی نامشخص یا نامعتبر است.')
    parts = []
    if vv:
        v = vv[0]
        rot = rotation_of(v)
        width, height = int(v.get('width') or 0), int(v.get('height') or 0)
        disp_w, disp_h = (height, width) if rot in (90, 270) else (width, height)
        transfer = v.get('color_transfer')
        hdr = transfer in ('arib-std-b67', 'smpte2084')
        dovi = is_dovi(v)
        bits = str(v.get('pix_fmt') or '?')
        r, avg = rate_value(v.get('r_frame_rate')), rate_value(v.get('avg_frame_rate'))
        vfr = bool(r and avg and abs(r - avg) > max(0.5, 0.05 * r))
        shown_rate = avg or r
        part = f"{str(v.get('codec_name') or '?').upper()} {bits} | {disp_w}x{disp_h} | {shown_rate:.2f} فریم بر ثانیه"
        if vfr:
            part += ' (متغیر)'
        if hdr:
            part += ' | ' + ('HLG HDR' if transfer == 'arib-std-b67' else 'PQ HDR')
        if dovi:
            part += ' | Dolby Vision'
        if rot:
            part += f' | چرخش {rot} درجه'
        parts.append(part)
        rec.update(video_duration=stream_duration(v, d), hdr=hdr, color_transfer=transfer, vfr=vfr,
                   rotation=rot, codec=str(v.get('codec_name') or ''), pix_fmt=bits, width=disp_w, height=disp_h)
        if vfr:
            rec['notes'].append('نرخ فریم متغیر است و به ۳۰ ثابت تبدیل می‌شود.')
        problem = color_problem(v)
        if problem:
            rec['issues'].append(problem)
    if aa:
        a = aa[0]
        rec['has_audio'] = True
        rec['audio_duration'] = stream_duration(a, d)
        parts.append(f"صدا: {str(a.get('codec_name') or '?').upper()} {a.get('channels', '?')} کانال {a.get('sample_rate', '?')} هرتز")
        try:
            sv, sa = (vv[0].get('start_time') if vv else None), a.get('start_time')
            if sv is not None and sa is not None:
                gap = float(sa) - float(sv)
                if abs(gap) > 0.15:
                    rec['notes'].append(f'شروع صدا و تصویر {abs(gap):.2f} ثانیه اختلاف دارد؛ در تبدیل حفظ می‌شود.')
                    parts.append(f'اختلاف شروع صدا و تصویر: {gap:+.2f} ثانیه')
        except (TypeError, ValueError):
            pass
    else:
        parts.append('بدون صدا')
    rec['summary'] = ' | '.join(parts) if parts else 'اطلاعات کافی پیدا نشد.'
    rec['ok'] = not rec['issues']
    return rec


def estimate_required(duration_seconds, quality):
    # Worst case for either quality: video up to the real 20 Mbps encoder cap plus 192 kbps audio,
    # then a 15% safety margin and one extra MiB.
    seconds = max(float(duration_seconds), 0.0)
    return int(seconds * (VIDEO_MAXRATE + AUDIO_BITRATE) / 8 * SPACE_MARGIN) + SPACE_MIN


def fmt_size(n):
    return f'{n / (1024 ** 3):.2f} گیگابایت'


def ensure_space(target, needed, reserve=200 * 1024 * 1024):
    probe_path = Path(target)
    while not probe_path.exists() and probe_path.parent != probe_path:
        probe_path = probe_path.parent
    free = shutil.disk_usage(str(probe_path)).free
    if free < needed + reserve:
        raise ValueError(f'فضای خالی هارد کافی نیست. فضای لازم: {fmt_size(needed + reserve)}، فضای خالی: {fmt_size(free)}')
    return free


def measure_frame(raw):
    # Limited-range YUV420, exclude outer margins (bars and timestamps).
    size = 160 * 90
    if len(raw) != size * 3 // 2:
        return None

    def center(data, w, h):
        return sorted(b for y in range(h//6, h-h//6)
                      for b in data[y*w+w//8:y*w+w-w//8])

    y = center(raw[:size], 160, 90)
    u = center(raw[size:size+size//4], 80, 45)
    v = center(raw[size+size//4:], 80, 45)
    chroma = max(max(128-c[len(c)//20], c[-len(c)//20]-128) for c in (u, v))
    return y[len(y)//100], y[-len(y)//100], chroma


def choose_adjustment(samples):
    # Require consistent evidence. One setting per clip prevents visible pumping.
    if len(samples) < 3:
        return 0, 0
    # Decide independently. Avoid boosting near-monochrome or already vivid scenes.
    n = len(samples)
    muted = sum(8 <= c <= 28 for lo, hi, c in samples)
    safe_color = all(5 <= c <= 40 and 18 <= lo and hi <= 232 and hi-lo >= 48 for lo, hi, c in samples)
    saturation = 8 if safe_color and muted * 4 >= n * 3 else 0
    # Stronger correction only for consistently faded, non-monochrome footage.
    if safe_color and all(8 <= c <= 14 for lo, hi, c in samples):
        saturation = 12
    flat = sum(42 <= lo and hi <= 209 and hi-lo <= 150 for lo, hi, c in samples)
    safe_contrast = all(23 <= lo and hi <= 228 and hi-lo >= 48 and 5 <= c <= 48
                        for lo, hi, c in samples)
    contrast = 6 if safe_contrast and flat * 4 >= n * 3 else 0
    if safe_contrast and all(52 <= lo and hi <= 195 and hi-lo <= 120 for lo, hi, c in samples):
        contrast = 9
    elif safe_contrast and not contrast and all(36 <= lo and hi <= 214 and hi-lo <= 165 for lo, hi, c in samples):
        contrast = 3
    return saturation, contrast


def color_plan(src, v, duration_s, quality, threads, low_priority, manual):
    if manual is not None:
        sat, contrast = manual
        if not all(isinstance(x, int) and -20 <= x <= 20 for x in manual):
            raise ValueError('مقدار رنگ و کنتراست باید بین منفی و مثبت ۲۰ باشد')
        mode = 'دستی'
    else:
        vf, hdr = filter_for(v, quality)
        # Sample the same SDR representation used in the encode, before CFR.
        vf = vf.split(',fps=30')[0] + ',format=yuv420p,scale=160:90'
        samples = []
        for pos in (.10, .30, .50, .70, .90):
            cmd = [tool('ffmpeg'), '-v', 'error', '-nostdin', '-threads', str(threads),
                   '-filter_threads', str(threads), '-ss', '%.4f' % (duration_s * pos),
                   '-i', str(src), '-map', '0:%s' % v['index'], '-vf', vf,
                   '-frames:v', '1', '-threads', '1', '-pix_fmt', 'yuv420p',
                   '-f', 'rawvideo', 'pipe:1']
            try:
                result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=creationflags(low_priority), timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                break
            frame = measure_frame(result.stdout) if result.returncode == 0 else None
            if frame:
                samples.append(frame)
        if len(samples) < 3:
            return '', 'نمونه کافی نبود؛ بدون تقویت رنگ'
        sat, contrast = choose_adjustment(samples)
        mode = 'خودکار (%d نمونه)' % len(samples)
    note = f'{mode} | اشباع {sat:+d}% | کنتراست {contrast:+d}%'
    if not (sat or contrast):
        return '', note
    # Soft contrast curve with fixed video black/white; avoid clipping highlights.
    y = 'clip((val-16)/219,0,1)'
    curve = f"lutyuv=y='val+({contrast/100:.3f})*(val-125.5)*4*{y}*(1-{y})'"
    if not contrast:
        curve = ''
    if sat:
        curve += (',' if curve else '') + f'hue=s={1+sat/100:.3f}'
    return curve + ',', note


def encode_args(src, tmp, v, a, quality, threads, enhancement=""):
    vf, hdr = filter_for(v, quality)
    vf = vf.replace('setparams=', enhancement + 'setparams=')
    args = [tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
            '-threads', str(threads), '-filter_threads', str(threads), '-i', str(src), '-map', f"0:{v['index']}"]
    if a is not None:
        args += ['-map', f"0:{a['index']}", '-af', AUDIO_FILTER]
    args += ['-vf', vf, '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-profile:v', 'high', '-level:v', '4.0',
             '-maxrate', f'{VIDEO_MAXRATE // 1_000_000}M', '-bufsize', f'{2 * VIDEO_MAXRATE // 1_000_000}M',
             '-g', '60', '-threads', str(threads), '-pix_fmt', 'yuv420p',
             '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv',
             '-r', '30', '-fps_mode', 'cfr', '-video_track_timescale', '30000']
    if a is not None:
        args += ['-c:a', 'aac', '-profile:a', 'aac_low', '-b:a', '192k', '-ar', '48000', '-ac', '2']
    # No -avoid_negative_ts: MP4 edit lists keep the first audio and video frame at 0.000 s.
    args += ['-map_metadata', '-1', '-map_chapters', '-1', '-movflags', '+faststart',
             '-max_muxing_queue_size', '1024', '-progress', 'pipe:1', '-nostats', '-n', str(tmp)]
    return args, hdr


def first_pts(path, selector):
    out = checked([tool('ffprobe'), '-v', 'error', '-select_streams', selector, '-read_intervals', '%+0.3',
                   '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'csv=p=0', str(path)])
    vals = []
    for line in out.splitlines():
        try:
            vals.append(float(line.strip().rstrip(',')))
        except ValueError:
            pass
    return min(vals) if vals else None


def verify_output(in_info, out_info, path, quality, threads, low_priority=True):
    iv, ia = videos(in_info), audios(in_info)
    ov, oa = videos(out_info), audios(out_info)
    if not ov:
        raise RuntimeError('بررسی خروجی ناموفق بود: مسیر تصویر وجود ندارد.')
    v = ov[0]
    if v.get('codec_name') != 'h264':
        raise RuntimeError('بررسی خروجی ناموفق بود: کدک تصویر H.264 نیست.')
    if v.get('pix_fmt') != 'yuv420p':
        raise RuntimeError('بررسی خروجی ناموفق بود: تصویر باید ۸ بیتی yuv420p باشد.')
    if v.get('profile') not in (None, 'High'):
        raise RuntimeError('بررسی خروجی ناموفق بود: پروفایل تصویر High نیست.')
    if (v.get('color_transfer') != 'bt709' or v.get('color_primaries') != 'bt709'
            or v.get('color_space') != 'bt709'):
        raise RuntimeError('بررسی خروجی ناموفق بود: برچسب رنگ SDR کامل نیست.')
    if abs(rate_value(v.get('r_frame_rate')) - 30) > 0.1 or abs(rate_value(v.get('avg_frame_rate')) - 30) > 0.1:
        raise RuntimeError('بررسی خروجی ناموفق بود: نرخ فریم ثابت ۳۰ نیست.')
    w, h = int(v.get('width') or 0), int(v.get('height') or 0)
    if w <= 0 or h <= 0 or w % 2 or h % 2:
        raise RuntimeError('بررسی خروجی ناموفق بود: اندازه تصویر نامعتبر است.')
    big, small = (1920, 1080) if quality == '1080' else (1280, 720)
    landscape = w >= h
    if (landscape and (w > big or h > small)) or (not landscape and (h > big or w > small)):
        raise RuntimeError('بررسی خروجی ناموفق بود: اندازه تصویر از کیفیت انتخاب‌شده بزرگ‌تر است.')
    if rotation_of(v):
        raise RuntimeError('بررسی خروجی ناموفق بود: چرخش در خروجی باقی مانده است.')
    if iv:
        src_v = iv[0]
        sw_, sh_ = int(src_v.get('width') or 0), int(src_v.get('height') or 0)
        if rotation_of(src_v) in (90, 270):
            sw_, sh_ = sh_, sw_
        if sw_ and sh_:
            if w > sw_ or h > sh_:
                raise RuntimeError('بررسی خروجی ناموفق بود: تصویر بزرگ‌نمایی شده است.')
            if (sh_ > sw_) != (h > w) and sw_ != sh_ and w != h:
                raise RuntimeError('بررسی خروجی ناموفق بود: جهت تصویر با ورودی یکی نیست.')
    if ia:
        if not oa:
            raise RuntimeError('بررسی خروجی ناموفق بود: صدا در خروجی نیست.')
        a = oa[0]
        if a.get('codec_name') != 'aac':
            raise RuntimeError('بررسی خروجی ناموفق بود: کدک صدا AAC نیست.')
        if str(a.get('sample_rate')) != '48000' or int(a.get('channels') or 0) != 2:
            raise RuntimeError('بررسی خروجی ناموفق بود: صدا باید ۴۸ کیلوهرتز استریو باشد.')
        if a.get('profile') not in (None, 'LC'):
            raise RuntimeError('بررسی خروجی ناموفق بود: پروفایل صدا AAC-LC نیست.')
    elif oa:
        raise RuntimeError('بررسی خروجی ناموفق بود: ویدئوی بدون صدا نباید مسیر صدا داشته باشد.')
    d_in, d_out = duration(in_info), duration(out_info)
    if abs(d_out - d_in) > TOL_DURATION:
        raise RuntimeError(f'مدت ورودی و خروجی متفاوت است ({d_in:.2f} در برابر {d_out:.2f} ثانیه).')
    iv_d = stream_duration(iv[0], d_in) if iv else d_in
    ov_d = stream_duration(ov[0], d_out)
    ia_d = stream_duration(ia[0], d_in) if ia else None
    oa_d = stream_duration(oa[0], d_out) if oa else None
    if abs(ov_d - iv_d) > TOL_DURATION:
        raise RuntimeError(f'زمان‌بندی تصویر با ورودی فرق دارد ({iv_d:.2f} در برابر {ov_d:.2f} ثانیه).')
    transport = 'mpegts' in str(in_info.get('format', {}).get('format_name', ''))
    if ia and not transport and abs(oa_d - ia_d) > TOL_DURATION:
        raise RuntimeError(f'زمان‌بندی صدا با ورودی فرق دارد ({ia_d:.2f} در برابر {oa_d:.2f} ثانیه).')
    if ia and transport and abs(oa_d - d_out) > 0.6:
        # Transport streams do not store a reliable audio duration; only reject a large gap.
        raise RuntimeError(f'زمان‌بندی صدا در خروجی با تصویر فرق دارد ({oa_d:.2f} در برابر {d_out:.2f} ثانیه).')
    nb = v.get('nb_frames')
    if nb:
        try:
            if abs(int(nb) - ov_d * 30) > 4:
                raise RuntimeError('بررسی خروجی ناموفق بود: تعداد فریم‌ها با نرخ ثابت ۳۰ جور نیست.')
        except ValueError:
            pass
    start_v = first_pts(path, 'v:0')
    start_a = first_pts(path, 'a:0') if oa else None
    if start_v is not None and start_a is not None and abs(start_v - start_a) > TOL_START:
        raise RuntimeError(f'بررسی خروجی ناموفق بود: شروع صدا و تصویر {abs(start_v - start_a):.3f} ثانیه اختلاف دارد.')
    # Full decode of the finished file. This check writes no output.
    checked([tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
             '-threads', str(threads), '-filter_threads', str(threads), '-i', str(path),
             '-map', '0:v:0', '-map', '0:a:0?', '-f', 'null', '-'], low_priority)
    return {'start_v': start_v, 'start_a': start_a, 'video_duration': ov_d, 'audio_duration': oa_d,
            'input_video_duration': iv_d, 'input_audio_duration': ia_d, 'duration': d_out}


def convert(src, dst, quality, threads=2, low_priority=True, stop=None, on_progress=None, manual=None):
    info = probe(src)
    vv, aa = videos(info), audios(info)
    if not vv:
        raise RuntimeError('ویدئو پیدا نشد.')
    in_dur = duration(info)
    if in_dur <= 0:
        raise RuntimeError('مدت ورودی نامشخص یا نامعتبر است.')
    v, a = vv[0], (aa[0] if aa else None)
    filter_for(v, quality)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return 'EXISTS', 'خروجی موجود بدون تغییر باقی ماند و دوباره بررسی نشد.'
    # Temporary directory: an incomplete file never becomes a finished MP4.
    with tempfile.TemporaryDirectory(prefix='.hamin-work-', dir=str(dst.parent)) as td:
        tmp = Path(td) / 'output.mp4'
        fx, color_note = color_plan(src, v, in_dur, quality, threads, low_priority, manual)
        args, hdr = encode_args(src, tmp, v, a, quality, threads, fx)
        run_progress(args, on_progress, low_priority)
        if on_progress:
            on_progress(in_dur)
        out = probe(tmp)
        check = verify_output(info, out, tmp, quality, threads, low_priority)
        with tmp.open('rb+') as finished:
            os.fsync(finished.fileno())
        # A stop request never drops this file: it is marked, verified and saved first.
        if dst.exists():
            return 'EXISTS', 'خروجی هنگام تبدیل ایجاد شد و تغییر نکرد.'
        try:
            if os.name == 'nt':
                tmp.rename(dst)  # Windows rename refuses to overwrite.
            else:
                os.link(tmp, dst)
        except FileExistsError:
            return 'EXISTS', 'خروجی هنگام تبدیل ایجاد شد و تغییر نکرد.'
    parts = [color_note, 'تبدیل به H.264 هشت‌بیتی' + (' و HDR به SDR' if hdr else '')]
    if len(aa) > 1 or len(vv) > 1:
        parts.append('فقط اولین مسیر تصویر و صدا انتخاب شد')
    sv, sa = check['start_v'], check['start_a']
    if sv is not None and sa is not None:
        parts.append(f'اختلاف شروع صدا و تصویر {abs(sv - sa):.3f} ثانیه')
    if check['audio_duration'] is not None:
        parts.append(f"اختلاف مدت صدا و تصویر {abs(check['video_duration'] - check['audio_duration']):.3f} ثانیه")
    parts.append('پخش کامل و زمان‌بندی خروجی بررسی شد')
    return 'OK', '؛ '.join(parts) + '. هماهنگی صدا و تصویر را با پخش دستی هم بررسی کنید.'


def list_inputs(source):
    return sorted(p for p in Path(source).rglob('*') if p.is_file() and not p.is_symlink() and p.suffix.lower() in EXTS)


def check_folders(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_dir():
        raise ValueError('پوشهٔ ورودی وجود ندارد.')
    if source == target or source in target.parents or target in source.parents:
        raise ValueError('دو پوشهٔ جدا انتخاب کنید که داخل یکدیگر نباشند.')
    return source, target


def diagnose_batch(source, output, emit, stop=None):
    source = Path(source).resolve()
    if not source.is_dir():
        raise ValueError('پوشهٔ ورودی وجود ندارد.')
    tool('ffprobe')

    def say(m):
        if emit:
            try:
                emit(m)
            except Exception:
                pass

    files = list_inputs(source)
    say(f'عیب‌یابی {len(files)} ویدئو:')
    rows = []
    for i, p in enumerate(files, 1):
        if stop is not None and stop.is_set():
            break
        rec = diagnose(p)
        text = rec['summary']
        if rec['notes']:
            text += ' | هشدار: ' + '؛ '.join(rec['notes'])
        if rec['issues']:
            text += ' | مشکل: ' + '؛ '.join(rec['issues'])
        say(f'[{i}/{len(files)}] {p.name} | {text}')
        rows.append([str(p.relative_to(source)), 'ERROR' if rec['issues'] else 'INFO', text])
    if output:
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        report = output / f"diagnose-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.csv"
        with report.open('x', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(['source', 'status', 'details'])
            w.writerows(rows)
        say('گزارش عیب‌یابی: ' + report.name)
    say(f"پایان عیب‌یابی | تعداد: {len(rows)} | مشکل‌دار: {sum(1 for r in rows if r[1] == 'ERROR')}")
    return rows


def fingerprint(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def load_resume(path):
    done = {}
    if path.exists():
        with path.open('rb') as stream:
            for line in stream:
                try:
                    record = json.loads(line.decode('utf-8'))
                    if isinstance(record, dict) and isinstance(record.get('file'), str):
                        done[record['file']] = record
                except (UnicodeError, ValueError):
                    continue  # interrupted last append
    return done


def remember(path, key, src_stamp, dst, settings):
    record = dict(file=key, source=src_stamp, output=fingerprint(dst), settings=settings)
    # A leading newline isolates a torn previous record after power loss.
    with path.open('ab') as stream:
        stream.write(('\n' + json.dumps(record) + '\n').encode('ascii'))
        stream.flush()
        os.fsync(stream.fileno())


def batch(source, target, quality, emit, stop, threads=2, low_priority=True, pretest=True, on_progress=None, manual=None):
    if threads not in THREAD_CHOICES:
        threads = 2
    source, target = check_folders(source, target)
    tool('ffmpeg')
    tool('ffprobe')
    target.mkdir(parents=True, exist_ok=True)
    files = list_inputs(source)
    stamp = f'{datetime.datetime.now():%Y%m%d-%H%M%S-%f}'
    n = 1
    while (target / f'log-{stamp}.txt').exists() or (target / f'report-{stamp}.csv').exists():
        # The Windows clock is coarse; two runs can get the same stamp.
        n += 1
        stamp = f'{stamp.rsplit("~", 1)[0]}~{n}'
    report = target / f'report-{stamp}.csv'
    log_path = target / f'log-{stamp}.txt'
    counts = {'OK': 0, 'ERROR': 0, 'EXISTS': 0}
    with log_path.open('x', encoding='utf-8') as logf:
        def say(m):
            logf.write(m + '\n')
            logf.flush()
            if emit:
                try:
                    emit(m)
                except Exception:
                    pass

        say(f'HAMIN Video Rescue {VERSION} | کیفیت: {quality}p | رشته‌ها: {threads} | '
            f'اولویت پایین: {"بله" if low_priority else "خیر"} | آزمایش خودکار سه فیلم اول: {"بله" if pretest else "خیر"}')
        say(f'تعداد ویدئوها: {len(files)}')
        def out_path(p):
            return target / p.relative_to(source).parent / (p.name + '.compatible.mp4')

        journal = target / '.hamin-resume-v1.jsonl'
        history = load_resume(journal)
        settings = [quality, list(manual) if manual is not None else 'auto-v3', 'tv-3']
        existing, conflicts = {}, {}

        def key(p):
            return p.relative_to(source).as_posix()

        def process(p, dst, progress):
            stamp = fingerprint(p)
            status, details = convert(p, dst, quality, threads, low_priority, stop, progress, manual)
            if status == 'OK':
                remember(journal, key(p), stamp, dst, settings)
            return status, details

        for p in files:
            dst = out_path(p)
            if not dst.is_file():
                continue
            record = history.get(key(p))
            if record is None:
                existing[p] = 'خروجی قدیمی بدون سابقه؛ بررسی نشده. برای تبدیل مجدد مقصد تازه انتخاب کنید.'
            elif (record.get('source') != fingerprint(p) or record.get('output') != fingerprint(dst)
                  or record.get('settings') != settings):
                conflicts[p] = 'فایل یا تنظیمات تغییر کرده؛ برای جلوگیری از بازنویسی مقصد تازه انتخاب کنید.'
            else:
                existing[p] = 'قبلاً تکمیل شده؛ مشخصات فایل مطابق سابقه است.'
        if conflicts:
            say(f'تعارض با خروجی قبلی: {len(conflicts)} | مقصد تازه انتخاب کنید.')
        if any(key(p) not in history for p in existing):
            say('خروجی قدیمی بدون سابقه یافت شد. برای اصلاح مجدد، پوشه خروجی تازه انتخاب کنید.')
        say(f'خروجی موجود (بدون بررسی مجدد): {len(existing)} | باقی‌مانده: {len(files)-len(existing)-len(conflicts)}')
        diags = {}
        total_dur = 0.0
        needed = 0
        for i, p in enumerate(files, 1):
            if stop is not None and stop.is_set():
                say('توقف در مرحله عیب‌یابی')
                return counts
            if p in existing or p in conflicts:
                continue
            rec = diagnose(p)
            diags[p] = rec
            total_dur += rec['duration'] if rec['duration'] > 0 else 0.0
            needed += estimate_required(rec['duration'], quality) if not rec['issues'] else 1024 * 1024
            line = f'عیب‌یابی [{i}/{len(files)}] {p.name}: {rec["summary"]}'
            if rec['notes']:
                line += ' | هشدار: ' + '؛ '.join(rec['notes'])
            if rec['issues']:
                line += ' | مشکل: ' + '؛ '.join(rec['issues'])
            say(line)
        try:
            free = ensure_space(target, needed)
        except ValueError as ex:
            say(str(ex))
            raise
        say(f'فضای لازم تقریبی: {fmt_size(needed)} | فضای خالی: {fmt_size(free)}')

        with report.open('x', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(['source', 'output', 'status', 'details'])
            f.flush()
            completed = 0.0
            pretest_kept = {}
            # Completed pretest files count on resume. Do not turn later errors into a startup failure.
            tests = [p for p in files[:3] if p not in existing and p not in conflicts]
            if pretest and not tests and existing:
                say('ادامه از سابقه؛ آزمایش قبلی تکرار نشد.')
            if pretest and tests:
                say(f'آزمایش خودکار {len(tests)} فیلم اول:')
                failed = False
                created = []
                for j, p in enumerate(tests, 1):
                    if stop is not None and stop.is_set():
                        break
                    say(f'آزمایش [{j}/{len(tests)}] {p.name}')
                    dst = out_path(p)
                    try:
                        st, note = process(p, dst, None)
                    except Exception as ex:
                        st, note = 'ERROR', str(ex)
                    if st == 'OK':
                        created.append(dst)
                        pretest_kept[p] = note
                        say(f'آزمایش موفق: {p.name}')
                    elif st == 'EXISTS':
                        say(f'خروجی این فیلم از قبل موجود است و دوباره ساخته نشد: {p.name}')
                    else:
                        failed = True
                        counts['ERROR'] += 1
                        w.writerow([str(p.relative_to(source)), str(dst.relative_to(target)), 'ERROR',
                                    'آزمایش خودکار ناموفق: ' + note])
                        f.flush()
                        say(f'آزمایش ناموفق: {p.name} | {note[:250]}')
                if failed:
                    # The pretest did not pass: remove the outputs this pretest created.
                    for path in created:
                        try:
                            path.unlink()
                        except OSError:
                            pass
                    say('آزمایش خودکار ناموفق بود. تبدیل گروهی آغاز نشد. مشکل را بررسی کنید.')
                    say(f"پایان | موفق {counts['OK']} | خطا {counts['ERROR']} | موجود {counts['EXISTS']} | گزارش: {report.name}")
                    return counts
                # The whole pretest passed: keep its outputs and do not convert those files again.
                for p in tests:
                    if p not in pretest_kept:
                        continue
                    rec = diags[p]
                    dur = max(rec['duration'], 0.0)
                    dst = out_path(p)
                    counts['OK'] += 1
                    w.writerow([str(p.relative_to(source)), str(dst.relative_to(target)), 'OK',
                                'عیب‌یابی: ' + rec['summary'] + ' | آزمایش خودکار موفق؛ خروجی آزمایش‌شده حفظ شد | '
                                + pretest_kept[p]])
                    f.flush()
                    completed += dur
                    if on_progress and total_dur > 0:
                        on_progress(min(0.999, completed / total_dur))
                    say(f'خروجی آزمایش‌شده حفظ شد و دوباره تبدیل نمی‌شود: {p.name}')
                if stop is not None and stop.is_set():
                    say('توقف درخواست شد. تبدیل گروهی آغاز نشد.')
                    say(f"پایان | موفق {counts['OK']} | خطا {counts['ERROR']} | موجود {counts['EXISTS']} | گزارش: {report.name}")
                    return counts
                say('آزمایش خودکار موفق بود. تبدیل گروهی آغاز شد.')
            for i, p in enumerate(files, 1):
                if stop is not None and stop.is_set():
                    break
                if p in existing or p in conflicts:
                    status = 'ERROR' if p in conflicts else 'EXISTS'
                    counts[status] += 1
                    w.writerow([str(p.relative_to(source)), str(out_path(p).relative_to(target)),
                                status, conflicts.get(p) or existing[p]])
                    continue
                if p in pretest_kept:
                    continue
                rec = diags[p]
                dur = max(rec['duration'], 0.0)
                dst = out_path(p)
                say(f'[{i}/{len(files)}] {p.name}')

                def prog(t, dur=dur, base=completed):
                    if on_progress and total_dur > 0:
                        on_progress(min(0.999, (base + min(max(t, 0.0), dur)) / total_dur))

                try:
                    st, note = process(p, dst, prog)
                except Exception as ex:
                    st, note = 'ERROR', str(ex)
                counts[st] += 1
                w.writerow([str(p.relative_to(source)), str(dst.relative_to(target)), st,
                            'عیب‌یابی: ' + rec['summary'] + ' | ' + note])
                f.flush()
                completed += dur
                if on_progress and total_dur > 0 and st != 'EXISTS':
                    on_progress(min(0.999, completed / total_dur))
                say({'OK': 'موفق', 'ERROR': 'خطا', 'EXISTS': 'موجود'}[st] + ': ' + note[:250])
            if stop is not None and stop.is_set():
                say('توقف درخواست شد؛ پردازش فایل‌های بعدی انجام نشد.')
        if on_progress and not (stop is not None and stop.is_set()):
            on_progress(1.0)
        say(f"پایان | موفق {counts['OK']} | خطا {counts['ERROR']} | موجود {counts['EXISTS']} | گزارش: {report.name}")
    return counts


def fa_digits(text):
    return str(text).translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))


def safe_print(msg):
    try:
        print(msg)
    except Exception:
        pass


def cli(argv=None):
    p = argparse.ArgumentParser(prog='HAMIN-Video-Rescue')
    p.add_argument('--source', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--quality', choices=['1080', '720'], default='1080')
    p.add_argument('--threads', type=int, choices=list(THREAD_CHOICES), default=2)
    p.add_argument('--normal-priority', action='store_true')
    p.add_argument('--no-pretest', action='store_true')
    p.add_argument('--diagnose', action='store_true')
    p.add_argument('--manual', type=int, nargs=2, metavar=('SATURATION', 'CONTRAST'))
    a = p.parse_args(argv)
    if a.manual and any(abs(x) > 20 for x in a.manual):
        p.error('--manual expects two percentages from -20 to 20')
    out = safe_print if sys.stdout else (lambda msg: None)
    stop = threading.Event()
    if a.diagnose:
        if not a.source:
            p.error('--diagnose needs --source')
        try:
            rows = diagnose_batch(a.source, a.output, out, stop)
        except Exception as ex:
            out('خطا: ' + str(ex))
            return 1
        return int(any(r[1] == 'ERROR' for r in rows))
    if a.source and a.output:
        last = {'pct': -1}

        def prog(frac):
            pct = int(frac * 100)
            if pct != last['pct']:
                last['pct'] = pct
                out(f'پیشرفت: {pct}%')

        try:
            counts = batch(a.source, a.output, a.quality, out, stop, a.threads,
                           not a.normal_priority, not a.no_pretest, prog, a.manual)
        except Exception as ex:
            out('خطا: ' + str(ex))
            return 1
        return int(counts['ERROR'] > 0)
    if a.source or a.output:
        p.error('Both --source and --output are required')
    hamin_gui.gui()
    return 0


if __name__ == '__main__':
    sys.exit(cli())
