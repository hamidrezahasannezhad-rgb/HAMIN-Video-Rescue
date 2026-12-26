# -*- coding: utf-8 -*-
"""GUI workflow test through Tk on Windows. Run after ffmpeg.exe/ffprobe.exe exist in cwd."""
import csv
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import tkinter as tk
import tkinter.messagebox as mb

import hamin_gui

ENC = str(Path('original-encoder.exe').resolve())


def pump(root, cond, timeout):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.03)
    return False


def newest(directory, pattern):
    items = sorted(Path(directory).glob(pattern), key=lambda p: p.stat().st_mtime)
    assert items, f'no {pattern} in {directory}'
    return items[-1]


def read_report(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def opt(widget, name):
    return str(widget.cget(name))


def bar_value(widget):
    return float(str(widget['value']))


def main():
    work = Path(tempfile.mkdtemp(prefix='hamin-gui-'))
    src = work / 'src'
    src.mkdir()
    clip = src / 'clip.mp4'
    subprocess.run([ENC, '-hide_banner', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=30:duration=1.5',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=1.5',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)], check=True)

    errors = []
    orig_showerror = mb.showerror
    mb.showerror = lambda *a, **k: errors.append(a)
    root = tk.Tk()
    root.withdraw()
    app = hamin_gui.build_gui(root)
    root.update()
    try:
        # All new controls exist.
        assert opt(app['progressbar'], 'mode') == 'determinate', opt(app['progressbar'], 'mode')
        assert opt(app['diagnose_button'], 'text') == 'عیب‌یابی فیلم‌ها'
        assert opt(app['cancel'], 'text') == 'توقف پس از فایل فعلی'
        assert app['threads'].get() == '2' and app['low'].get() is True and app['pretest'].get() is True
        assert app['quality'].get() == '1080'

        # Folder guard uses a message box and does not start a run.
        app['src'].set(str(src))
        app['dst'].set(str(src))
        app['start']()
        root.update()
        assert errors, 'same-folder guard did not show an error'
        assert not app['is_running']()

        # Full GUI run with default options: pretest + convert, progress bar reaches 100%.
        out1 = work / 'out1'
        app['dst'].set(str(out1))
        app['quality'].set('720')
        app['start']()
        assert pump(root, lambda: not app['is_running'](), 150), 'GUI run did not finish'
        root.update()
        log_text = app['log'].get('1.0', 'end')
        files = [str(x) for x in out1.glob('*')] if out1.exists() else []
        assert (out1 / 'clip.mp4.compatible.mp4').is_file(), 'output missing after GUI run; log=%r files=%r' % (log_text, files)
        assert abs(bar_value(app['progressbar']) - 100.0) < 0.01, bar_value(app['progressbar'])
        assert app['percent'].get() == '۱۰۰٪', app['percent'].get()
        assert 'آزمایش خودکار' in log_text and 'آزمایش موفق' in log_text, log_text[-500:]
        log1 = newest(out1, 'log-*.txt').read_text(encoding='utf-8')
        assert 'کیفیت: 720p | رشته‌ها: 2 | اولویت پایین: بله | آزمایش خودکار سه فیلم اول: بله' in log1
        assert 'آزمایش خودکار موفق بود. تبدیل گروهی آغاز شد.' in log1
        rep = read_report(newest(out1, 'report-*.csv'))
        assert len(rep) == 1 and rep[0]['status'] == 'OK', rep

        # Diagnose button writes log lines only, no output folder and no conversion.
        app['start_diag']()
        assert pump(root, lambda: not app['is_running'](), 60), 'GUI diagnose did not finish'
        root.update()
        log_text = app['log'].get('1.0', 'end')
        assert 'عیب‌یابی 1 ویدئو' in log_text and 'H264' in log_text, log_text[-500:]

        # 720p + 4 threads + pretest off.
        out2 = work / 'out2'
        app['dst'].set(str(out2))
        app['threads'].set('4')
        app['pretest'].set(False)
        app['quality'].set('720')
        app['start']()
        assert pump(root, lambda: not app['is_running'](), 150), 'GUI run 2 did not finish'
        root.update()
        log_text = app['log'].get('1.0', 'end')
        files = [str(x) for x in out2.glob('*')] if out2.exists() else []
        assert (out2 / 'clip.mp4.compatible.mp4').is_file(), 'output missing after GUI run 2; log=%r files=%r' % (log_text, files)
        log2 = newest(out2, 'log-*.txt').read_text(encoding='utf-8')
        assert 'کیفیت: 720p | رشته‌ها: 4' in log2 and 'آزمایش خودکار سه فیلم اول: خیر' in log2
        assert 'آزمایش خودکار 1 فیلم اول:' not in log2
        assert abs(bar_value(app['progressbar']) - 100.0) < 0.01

        # Stop button: the current file finishes, is verified and saved; later files do not start.
        stop_src = work / 'src-stop'
        stop_src.mkdir()
        subprocess.run([ENC, '-hide_banner', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30:duration=8',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=8',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                        str(stop_src / 'long1.mp4')], check=True)
        subprocess.run([ENC, '-hide_banner', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=30:duration=1.5',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=1.5',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                        str(stop_src / 'long2.mp4')], check=True)
        out3 = work / 'out3'
        app['src'].set(str(stop_src))
        app['dst'].set(str(out3))
        app['pretest'].set(False)
        app['quality'].set('720')
        app['start']()
        assert pump(root, lambda: '[1/2] long1.mp4' in app['log'].get('1.0', 'end'), 60), 'first stop-test file did not start'
        app['stop'].set()
        assert pump(root, lambda: not app['is_running'](), 120), 'GUI stop run did not finish'
        root.update()
        first = out3 / 'long1.mp4.compatible.mp4'
        assert first.is_file() and first.stat().st_size > 0, 'current file was not saved after stop'
        r = subprocess.run([ENC, '-hide_banner', '-v', 'error', '-xerror', '-i', str(first), '-f', 'null', '-'],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert r.returncode == 0, 'saved file after stop is not readable: ' + r.stderr[-300:]
        assert not (out3 / 'long2.mp4.compatible.mp4').exists(), 'next file started after stop'
        log3 = newest(out3, 'log-*.txt').read_text(encoding='utf-8')
        assert 'توقف درخواست شد' in log3 and 'پردازش فایل‌های بعدی انجام نشد' in log3, log3
        assert 'موفق: ' in log3, log3
        rep3 = read_report(newest(out3, 'report-*.csv'))
        assert len(rep3) == 1 and rep3[0]['status'] == 'OK' and rep3[0]['source'] == 'long1.mp4', rep3
        print('GUI workflow tests passed')
    finally:
        mb.showerror = orig_showerror
        try:
            root.destroy()
        except Exception:
            pass


if __name__ == '__main__':
    main()
