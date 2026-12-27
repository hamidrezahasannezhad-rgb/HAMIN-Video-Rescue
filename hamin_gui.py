# -*- coding: utf-8 -*-
"""Tk GUI for HAMIN Video Rescue 2.3 beta."""
import queue, threading
from pathlib import Path



def build_gui(root):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from hamin_video import batch, check_folders, diagnose_batch, fa_digits
    import re
    root.title('HAMIN Video Rescue  2.3  |  آرشیو فیلم‌های حامین')
    root.geometry('960x%d' % min(742, max(610, root.winfo_screenheight()-88)))
    root.minsize(826, 596)
    src, dst = tk.StringVar(), tk.StringVar()
    quality, threads = tk.StringVar(value='1080'), tk.StringVar(value='2')
    low, pretest = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
    mode = tk.StringVar(value='auto')
    saturation, contrast = tk.IntVar(value=0), tk.IntVar(value=0)
    q = queue.Queue()
    stop = threading.Event()
    state = {'running': False, 'kind': None}
    navy, card, ink = '#0b1429', '#162441', '#f3f7ff'
    dim, mint, blue, violet, rose = '#b8c8e6', '#40ebcb', '#75bdff', '#c9a8ff', '#ff93ab'
    ui = ('Segoe UI', -15)
    bold = ('Segoe UI', -16, 'bold')
    root.configure(bg=navy)
    logo=tk.PhotoImage(master=root,width=32,height=32)
    logo.put(navy,to=(0,0,32,32))
    for y in range(5,28):
        logo.put(blue if y<14 else mint,to=(9,y,10+int((11-abs(y-16))*1.55),y+1))
    root.iconphoto(True,logo)
    root._hamin_logo=logo
    root.option_add('*Font', ui)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('H.Horizontal.TProgressbar', troughcolor='#304569', background=mint,
                    lightcolor=mint, darkcolor=mint, bordercolor='#304569', thickness=10)
    style.configure('Vertical.TScrollbar', background='#344969', troughcolor=navy, arrowcolor=ink)
    editable, sliders = [], []

    def panel(parent, bg=card, **kw):
        return tk.Frame(parent, bg=bg, bd=0, **kw)

    def label(parent, text='', color=ink, font=ui, **kw):
        return tk.Label(parent, text=text, font=font, bg=parent['bg'], fg=color, bd=0, **kw)

    def button(parent, text, command=None, bg='#283e63', fg=ink, **kw):
        return tk.Button(parent, text=text, command=command, font=bold, relief='flat',
                         bd=0, padx=13, pady=5, bg=bg, fg=fg, cursor='hand2',
                         activebackground=blue, activeforeground=navy, disabledforeground='#8297b7', **kw)

    header = tk.Canvas(root, height=68, bg=navy, bd=0, highlightthickness=0)
    header.pack(fill='x')
    def draw(event):
        w = event.width
        header.delete('all')
        for x, color in ((0, '#173765'), (115, '#433886'), (230, '#176480')):
            header.create_polygon(x,68,x+50,0,x+204,0,x+154,68,fill=color,outline='')
        header.create_polygon(0,0,244,0,193,68,0,68,fill='#172c57',outline='')
        header.create_polygon(26,13,26,55,60,34,fill=mint,outline='')
        header.create_polygon(26,13,26,34,45,25,fill=blue,outline='')
        header.create_text(74,24,text='HAMIN',anchor='w',font=('Segoe UI',-25,'bold'),fill=ink)
        header.create_text(75,49,text='VIDEO RESCUE   /   2.3',anchor='w',font=('Segoe UI',-11,'bold'),fill=mint)
        header.create_text(w-22,22,text='آرشیو فیلم‌های حامین',anchor='e',font=('Segoe UI',-23,'bold'),fill=ink)
        header.create_text(w-22,49,text='تبدیل روی نسخهٔ جداگانه  •  فیلم‌های اصلی دست‌نخورده می‌مانند',anchor='e',font=ui,fill=dim)
    header.bind('<Configure>', draw)
    outer = panel(root, navy)
    outer.pack(fill='both',expand=True,padx=16,pady=9)
    folders = panel(outer,padx=12,pady=6)
    folders.pack(fill='x')
    folders.columnconfigure(1,weight=1)
    for row, (name, var, color) in enumerate([('فیلم‌های اصلی',src,blue),('پوشهٔ خروجی',dst,mint)]):
        label(folders,name,color,bold,width=15,anchor='e').grid(row=row,column=2,padx=(6,0))
        entry = tk.Entry(folders,textvariable=var,font=('Segoe UI',-15),bg=navy,fg=ink,
                         insertbackground=mint,selectbackground='#305da3',relief='flat',bd=6)
        entry.grid(row=row,column=1,sticky='ew',padx=8,pady=3)
        pick = button(folders,'انتخاب پوشه',lambda v=var: v.set(filedialog.askdirectory() or v.get()),fg=color)
        pick.grid(row=row,column=0,pady=2)
        editable.extend((entry,pick))

    settings = panel(outer,navy)
    settings.pack(fill='x',pady=8)
    for col in range(2):
        settings.columnconfigure(col,weight=1,uniform='settings')
    video = panel(settings,padx=10,pady=6)
    video.grid(row=0,column=1,sticky='nsew',padx=(4,0))
    colors = panel(settings,padx=10,pady=6)
    colors.grid(row=0,column=0,sticky='nsew',padx=(0,4))
    def update_colors(*args):
        for slider in sliders:
            slider.config(state='normal' if mode.get()=='manual' and not state['running'] else 'disabled')
    def choices(parent,title,var,items,tint):
        line=panel(parent)
        line.pack(fill='x',pady=2)
        label(line,title,tint,bold).pack(side='right',padx=6)
        for title,value in items:
            b=tk.Radiobutton(line,text=title,variable=var,value=value,indicatoron=False,
                             bg='#25385c',fg=ink,selectcolor='#3051a4' if tint==blue else '#6246a5',
                             activebackground='#365584',activeforeground=ink,disabledforeground=dim,
                             relief='flat',offrelief='flat',bd=0,padx=10,pady=4,cursor='hand2')
            b.pack(side='right',padx=3)
            editable.append(b)
    choices(video,'کیفیت تصویر',quality,[('1080p   Full HD','1080'),('720p   HD','720')],blue)
    choices(video,'پردازش',threads,[('۲ رشته','2'),('۴ رشته','4')],blue)
    checks=panel(video)
    checks.pack(fill='x',pady=3)
    for title,var in [('آزمایش سه فیلم اول',pretest),('اولویت پایین پردازنده',low)]:
        b=tk.Checkbutton(checks,text=title,variable=var,bg=card,fg=dim,selectcolor=navy,
                         activebackground=card,activeforeground=mint,disabledforeground=dim,cursor='hand2')
        b.pack(side='right',padx=4)
        editable.append(b)
    choices(colors,'رنگ و کنتراست',mode,[('خودکار هر فیلم','auto'),('دستی','manual')],violet)
    for title,var in [('اشباع رنگ',saturation),('کنتراست',contrast)]:
        line=panel(colors)
        line.pack(fill='x',pady=1)
        label(line,title,dim,width=10,anchor='e').pack(side='right',padx=6)
        label(line,textvariable=var,color=violet,width=4).pack(side='left')
        s=tk.Scale(line,variable=var,from_=-20,to=20,orient='horizontal',showvalue=False,
                   bg=violet,troughcolor='#314460',activebackground=mint,highlightthickness=0,
                   sliderlength=15,width=10,bd=0)
        s.pack(side='right',fill='x',expand=True,padx=6,ipady=7)
        sliders.append(s)
    mode.trace_add('write',update_colors)
    update_colors()

    actions=panel(outer,navy)
    actions.pack(fill='x',pady=(0,8))
    go=button(actions,'شروع یا ادامهٔ تبدیل',bg=mint,fg=navy)
    go.pack(side='right',ipadx=15)
    cancel=button(actions,'توقف پس از فایل فعلی',stop.set,bg='#492844',fg=rose,state='disabled')
    cancel.pack(side='right',padx=8)
    diag_btn=button(actions,'عیب‌یابی فیلم‌ها',fg=blue)
    diag_btn.pack(side='right')
    label(actions,'MP4    /    H.264    /    AAC',dim,('Segoe UI',-13,'bold')).pack(side='left')
    stats=panel(outer,navy)
    stats.pack(fill='x')
    numbers={}
    for i,(key,title,tint,bg) in enumerate([('errors','خطا',rose,'#38223e'),('left','باقی‌مانده',violet,'#302858'),
                                          ('done','موفق',mint,'#103c44'),('existing','موجود',blue,'#18365a'),
                                          ('total','کل فیلم‌ها',ink,'#263759')]):
        stats.columnconfigure(i,weight=1,uniform='counts')
        box=panel(stats,bg,padx=10,pady=5)
        box.grid(row=0,column=i,sticky='ew',padx=(0 if not i else 6,0))
        label(box,title,tint).pack(side='right')
        numbers[key]=tk.StringVar(value='۰')
        label(box,color=tint,font=('Segoe UI',-20,'bold'),textvariable=numbers[key]).pack(side='left')
    live=panel(outer,padx=12,pady=7)
    live.pack(fill='x',pady=8)
    pct_var=tk.StringVar(value='۰٪')
    current=tk.StringVar(value='آماده برای انتخاب پوشه‌ها')
    label(live,color=mint,font=bold,textvariable=pct_var,width=6).grid(row=0,column=0)
    live.columnconfigure(1,weight=1)
    label(live,color=ink,textvariable=current,anchor='e',width=1).grid(row=0,column=1,sticky='ew')
    bar=ttk.Progressbar(live,mode='determinate',maximum=100,value=0,style='H.Horizontal.TProgressbar')
    bar.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(5,2))
    log_frame=panel(outer)
    log_frame.pack(fill='both',expand=True)
    label(log_frame,'گزارش عملیات',dim,bold,anchor='e',padx=12,pady=3).pack(fill='x')
    sb=ttk.Scrollbar(log_frame,orient='vertical')
    sb.pack(side='right',fill='y')
    log=tk.Text(log_frame,height=2,wrap='word',font=('Tahoma',-14),bg='#101d36',fg=dim,
                padx=10,pady=5,spacing3=4,relief='flat',bd=0,yscrollcommand=sb.set,state='disabled')
    log.pack(fill='both',expand=True)
    sb.config(command=log.yview)
    for tag,tint in [('info',dim),('ok',mint),('err',rose)]:
        log.tag_configure(tag,justify='right',foreground=tint)
    counts=dict.fromkeys(numbers,0)
    def refresh():
        counts['left']=max(0,counts['total']-counts['existing']-counts['done']-counts['errors'])
        for k,v in counts.items():
            numbers[k].set(fa_digits(str(v)))

    def logline(m):
        error=m.startswith(('خطا:', 'آزمایش ناموفق:', 'آزمایش خودکار ناموفق'))
        ok=m.startswith(('موفق:', 'خروجی آزمایش‌شده حفظ شد'))
        if m.startswith('عیب‌یابی ') and re.match(r'عیب‌یابی [0-9]+ ویدئو',m):
            counts['total']=int(m.split()[1])
        elif state['kind']=='diagnose' and m.startswith('['):
            counts['errors' if ' | مشکل:' in m else 'done']+=1
            current.set(m.split(' | ')[0][:95])
        elif m.startswith('تعداد ویدئوها:'):
            counts['total']=int(m.split(':')[-1])
        elif m.startswith('خروجی موجود (بدون بررسی مجدد):'):
            counts['existing']=int(m.split(':')[1].split('|')[0])
        elif m.startswith('پایان |'):
            vals=re.findall(r'\d+',m)
            counts['done'],counts['errors'],counts['existing']=map(int,vals[:3])
            current.set('توقف پس از فایل فعلی' if stop.is_set() else
                        ('پایان با خطا؛ گزارش را ببینید' if counts['errors'] else 'پردازش تمام شد'))
        elif ok:
            counts['done']+=1
        elif error:
            current.set('خطا در پردازش؛ گزارش را ببینید')
            if m.startswith(('خطا:', 'آزمایش ناموفق:')):
                counts['errors']+=1
        elif m.startswith(('آزمایش [','[','عیب‌یابی [')):
            current.set(m.split(': ',1)[0][:95])
        refresh()
        log.config(state='normal')
        log.insert('end',m+'\n','err' if error else 'ok' if ok else 'info')
        if int(log.index('end-1c').split('.')[0])>600:
            log.delete('1.0','101.0')
        log.see('end')
        log.config(state='disabled')

    def reset_progress():
        counts.update(dict.fromkeys(numbers,0))
        refresh()
        current.set('در حال بررسی فیلم‌ها…')
        bar['value'] = 0
        pct_var.set('۰٪')

    def set_running(flag, kind=None):
        state['running'] = flag
        for item in editable:
            item.config(state='disabled' if flag else 'normal')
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
        for _ in range(50):
            if q.empty():
                break
            m = q.get()
            if m is None:
                if state['kind']=='diagnose' and not current.get().startswith('خطا'):
                    current.set('پایان عیب‌یابی')
                elif stop.is_set():
                    current.set('متوقف شد')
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
    return {'numbers':numbers, 'current':current, 'mode': mode, 'saturation': saturation, 'contrast': contrast, 'root': root, 'src': src, 'dst': dst, 'quality': quality, 'threads': threads, 'low': low,
            'pretest': pretest, 'start': start_convert, 'start_diag': start_diag, 'stop': stop,
            'progressbar': bar, 'percent': pct_var, 'log': log, 'cancel': cancel, 'diagnose_button': diag_btn,
            'start_button': go, 'is_running': lambda: state['running']}


def gui():
    import tkinter as tk
    root = tk.Tk()
    build_gui(root)
    root.mainloop()
