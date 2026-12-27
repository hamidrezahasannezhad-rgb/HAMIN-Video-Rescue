# -*- coding: utf-8 -*-
"""Tk GUI for HAMIN Video Rescue 2.3 beta."""
import queue, threading
from pathlib import Path



def build_gui(root):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from hamin_video import batch, check_folders, diagnose_batch, fa_digits
    root.title('HAMIN 2.3 beta | سازگاری ویدئو')
    root.geometry('840x660')
    root.minsize(700, 540)
    src, dst = tk.StringVar(), tk.StringVar()
    quality, threads = tk.StringVar(value='1080'), tk.StringVar(value='2')
    low, pretest = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
    q = queue.Queue()
    stop = threading.Event()
    state = {'running': False, 'kind': None}
    outer = ttk.Frame(root, padding=14)
    outer.pack(fill='both', expand=True)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(11, weight=1)
    ttk.Label(outer, text='آرشیو فیلم‌های حامین — تبدیل روی کپی، بدون تغییر اصل', font=('Segoe UI', 14, 'bold')).grid(
        row=0, column=0, columnspan=2, sticky='e', pady=8)
    ttk.Label(outer, text='پوشه فیلم‌های اصلی').grid(row=1, column=0, columnspan=2, sticky='e')
    ttk.Entry(outer, textvariable=src).grid(row=2, column=0, sticky='ew', pady=5)
    ttk.Button(outer, text='انتخاب پوشه', command=lambda: src.set(filedialog.askdirectory() or src.get())).grid(
        row=2, column=1, padx=5)
    ttk.Label(outer, text='پوشه خروجی جداگانه').grid(row=3, column=0, columnspan=2, sticky='e')
    ttk.Entry(outer, textvariable=dst).grid(row=4, column=0, sticky='ew', pady=5)
    ttk.Button(outer, text='انتخاب پوشه', command=lambda: dst.set(filedialog.askdirectory() or dst.get())).grid(
        row=4, column=1, padx=5)
    opts = ttk.Frame(outer)
    opts.grid(row=5, column=0, columnspan=2, sticky='ew', pady=8)
    ttk.Label(opts, text='کیفیت:').pack(side='right')
    ttk.Radiobutton(opts, text='1080p (پیشنهادی)', variable=quality, value='1080').pack(side='right')
    ttk.Radiobutton(opts, text='720p (سبک‌تر)', variable=quality, value='720').pack(side='right')
    ttk.Label(opts, text='  قدرت پردازش:').pack(side='right')
    ttk.Radiobutton(opts, text='۲ رشته (کم‌مصرف)', variable=threads, value='2').pack(side='right')
    ttk.Radiobutton(opts, text='۴ رشته (سریع‌تر)', variable=threads, value='4').pack(side='right')
    opts2 = ttk.Frame(outer)
    opts2.grid(row=6, column=0, columnspan=2, sticky='ew')
    ttk.Checkbutton(opts2, text='کاهش اولویت پردازنده', variable=low).pack(side='right')
    ttk.Checkbutton(opts2, text='آزمایش خودکار سه فیلم اول', variable=pretest).pack(side='right', padx=12)
    colors = ttk.Frame(outer)
    colors.grid(row=7, column=0, columnspan=2, sticky='ew', pady=4)
    mode = tk.StringVar(value='auto')
    saturation, contrast = tk.IntVar(value=0), tk.IntVar(value=0)
    radios, scales = [], []

    def update_colors():
        for button in radios:
            button.config(state='disabled' if state['running'] else 'normal')
        for slider in scales:
            slider.config(state='normal' if mode.get() == 'manual' and not state['running'] else 'disabled')

    for label, value in [('رنگ و کنتراست خودکار هر فیلم', 'auto'), ('دستی کل صف', 'manual')]:
        button = ttk.Radiobutton(colors, text=label, variable=mode, value=value, command=update_colors)
        button.pack(side='right', padx=4)
        radios.append(button)
    for label, var in [('اشباع رنگ', saturation), ('کنتراست', contrast)]:
        ttk.Label(colors, text=label).pack(side='right')
        slider = tk.Scale(colors, variable=var, from_=-20, to=20, orient='horizontal', length=105)
        slider.pack(side='right', padx=3)
        scales.append(slider)
    update_colors()
    controls = ttk.Frame(outer)
    controls.grid(row=8, column=0, columnspan=2, sticky='ew', pady=8)
    go = ttk.Button(controls, text='شروع تبدیل')
    cancel = ttk.Button(controls, text='توقف پس از فایل فعلی', command=stop.set, state='disabled')
    diag_btn = ttk.Button(controls, text='عیب‌یابی فیلم‌ها')
    go.pack(side='right')
    cancel.pack(side='right', padx=8)
    diag_btn.pack(side='right')
    prog_frame = ttk.Frame(outer)
    prog_frame.grid(row=9, column=0, columnspan=2, sticky='ew', pady=(0, 6))
    bar = ttk.Progressbar(prog_frame, mode='determinate', maximum=100, value=0)
    bar.pack(side='right', fill='x', expand=True)
    pct_var = tk.StringVar(value='۰٪')
    ttk.Label(prog_frame, textvariable=pct_var, width=6).pack(side='left', padx=(6, 0))
    ttk.Label(outer, text='خروجی: MP4 / H.264 هشت‌بیتی / AAC استریو ۴۸ کیلوهرتز / SDR bt709 — برای ادامه همان دو پوشه و تنظیمات را انتخاب کنید.').grid(
        row=10, column=0, columnspan=2, sticky='e', pady=(0, 6))
    log_frame = ttk.Frame(outer)
    log_frame.grid(row=11, column=0, columnspan=2, sticky='nsew')
    log_frame.columnconfigure(0, weight=1)
    log_frame.rowconfigure(0, weight=1)
    log = tk.Text(log_frame, height=12, wrap='word', font=('Tahoma', 10))
    log.grid(row=0, column=0, sticky='nsew')
    sb = ttk.Scrollbar(log_frame, orient='vertical', command=log.yview)
    sb.grid(row=0, column=1, sticky='ns')
    log.configure(yscrollcommand=sb.set)

    def logline(m):
        log.insert('end', m + '\n')
        log.see('end')

    def reset_progress():
        bar['value'] = 0
        pct_var.set('۰٪')

    def set_running(flag, kind=None):
        state['running'] = flag
        update_colors()
        state['kind'] = kind
        go.config(state='disabled' if flag else 'normal')
        diag_btn.config(state='disabled' if flag else 'normal')
        cancel.config(state='normal' if flag and kind == 'convert' else 'disabled')

    def start_convert():
        if state['running']:
            return
        if not src.get() or not dst.get():
            messagebox.showerror('HAMIN', 'هر دو پوشه را انتخاب کنید.')
            return
        a, b = Path(src.get()), Path(dst.get())
        try:
            check_folders(a, b)
        except ValueError as ex:
            messagebox.showerror('HAMIN', str(ex))
            return
        manual = (saturation.get(), contrast.get()) if mode.get() == 'manual' else None
        th = 4 if threads.get() == '4' else 2
        quality_val, low_val, pretest_val = quality.get(), low.get(), pretest.get()
        stop.clear()
        reset_progress()
        set_running(True, 'convert')

        def worker():
            try:
                batch(a, b, quality_val, q.put, stop, th, low_val, pretest_val,
                      lambda frac: q.put(('progress', frac)), manual)
            except Exception as ex:
                q.put('خطا: ' + str(ex))
            finally:
                q.put(None)

        threading.Thread(target=worker, daemon=True).start()

    def start_diag():
        if state['running']:
            return
        if not src.get():
            messagebox.showerror('HAMIN', 'پوشه فیلم‌های اصلی را انتخاب کنید.')
            return
        src_path = Path(src.get())
        stop.clear()
        reset_progress()
        set_running(True, 'diagnose')

        def worker():
            try:
                diagnose_batch(src_path, None, q.put, stop)
            except Exception as ex:
                q.put('خطا: ' + str(ex))
            finally:
                q.put(None)

        threading.Thread(target=worker, daemon=True).start()

    def poll():
        while not q.empty():
            m = q.get()
            if m is None:
                set_running(False)
                state['kind'] = None
            elif isinstance(m, tuple) and m and m[0] == 'progress':
                v = max(0.0, min(1.0, float(m[1])))
                bar['value'] = v * 100
                pct_var.set(fa_digits(str(int(round(v * 100)))) + '٪')
            else:
                logline(m)
        root.after(120, poll)

    def close():
        if state['running']:
            messagebox.showinfo('HAMIN', 'ابتدا توقف را بزنید و تا پایان پردازش فایل فعلی صبر کنید.')
        else:
            root.destroy()

    go.config(command=start_convert)
    diag_btn.config(command=start_diag)
    root.protocol('WM_DELETE_WINDOW', close)
    root.after(120, poll)
    return {'mode': mode, 'saturation': saturation, 'contrast': contrast, 'root': root, 'src': src, 'dst': dst, 'quality': quality, 'threads': threads, 'low': low,
            'pretest': pretest, 'start': start_convert, 'start_diag': start_diag, 'stop': stop,
            'progressbar': bar, 'percent': pct_var, 'log': log, 'cancel': cancel, 'diagnose_button': diag_btn,
            'start_button': go, 'is_running': lambda: state['running']}


def gui():
    import tkinter as tk
    root = tk.Tk()
    build_gui(root)
    root.mainloop()
