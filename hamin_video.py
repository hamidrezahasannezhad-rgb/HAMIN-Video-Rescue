# -*- coding: utf-8 -*-
"""HAMIN Video Compatibility Tool. Converts copies only."""
import argparse, csv, json, os, shutil, subprocess, sys, threading, queue
from pathlib import Path
EXTS={'.mov','.mp4','.m4v','.avi','.mkv','.3gp','.mts','.m2ts'}
BASE=Path(__file__).resolve().parent
FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)

def tool(name):
    for p in (BASE / (name+'.exe'), BASE/'ffmpeg'/'bin'/(name+'.exe'),BASE/name):
        if p.is_file(): return str(p)
    p=shutil.which(name)
    if not p: raise RuntimeError(f'{name} not found. See README.')
    return p

def run(args):
    return subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=FLAGS,encoding='utf-8',errors='replace')
def checked(args):
    r=run(args)
    if r.returncode: raise RuntimeError((r.stderr or r.stdout or 'FFmpeg error')[-4000:])
    return r.stdout
def probe(p):
    return json.loads(checked([tool('ffprobe'),'-v','error','-show_format','-show_streams','-of','json',str(p)]))
def duration(info):
    try: return float(info['format']['duration'])
    except (ValueError,KeyError,TypeError): return 0
def videos(info):
    return [s for s in info['streams'] if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')]
def audios(info):
    return [s for s in info['streams'] if s.get('codec_type')=='audio']
def filter_for(v,quality):
    transfer=v.get('color_transfer')
    hdr=transfer in ('arib-std-b67','smpte2084')
    side=str(v.get('side_data_list',[])).lower()
    if (('dovi' in side or 'dolby vision' in side) or (v.get('color_space')=='bt2020nc' and transfer in (None,'unknown','unspecified'))) and not hdr:
        raise RuntimeError('ویژگی رنگ ویدئو نامشخص است. بررسی دستی لازم است.')
    if hdr:
        filters='zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=2,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,'
    else: filters=''
    big,small=(1920,1080) if quality=='1080' else (1280,720)
    # after auto rotation, respect orientation and never upscale, keep even dimensions
    filters+=f"scale=w='if(gte(iw,ih),min(iw,{big}),min(iw,{small}))':h='if(gte(iw,ih),min(ih,{small}),min(ih,{big}))':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=30,format=yuv420p"
    return filters,hdr

def convert(src,dst,quality,stop=None):
    info=probe(src); vv=videos(info); aa=audios(info)
    if not vv: raise RuntimeError('ویدئو پیدا نشد.')
    if duration(info)<=0: raise RuntimeError('مدت ورودی نامشخص یا نامعتبر است.')
    vf,hdr=filter_for(vv[0],quality)
    dst.parent.mkdir(parents=True,exist_ok=True)
    if dst.exists(): return 'EXISTS','خروجی موجود بدون تغییر باقی ماند و دوباره بررسی نشد.'
    # Temporary directory ensures incomplete output never becomes a finished MP4.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='.hamin-work-',dir=dst.parent) as td:
        tmp=Path(td)/'output.mp4'
        args=[tool('ffmpeg'),'-hide_banner','-nostdin','-v','error','-xerror','-err_detect','explode','-threads','2','-filter_threads','2','-i',str(src),'-map',f"0:{vv[0]['index']}"]
        if aa: args+=['-map',f"0:{aa[0]['index']}"]
        args+=['-vf',vf,'-c:v','libx264','-preset','veryfast','-crf','19','-profile:v','high','-level:v','4.1','-maxrate','12M','-bufsize','24M','-threads','2','-pix_fmt','yuv420p']
        if hdr: args+=['-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709']
        if aa: args+=['-c:a','aac','-b:a','192k','-ar','48000','-ac','2']
        args+=['-map_metadata','-1','-map_chapters','-1','-movflags','+faststart','-n',str(tmp)]
        checked(args)
        if stop and stop.is_set(): raise RuntimeError('تبدیل پیش از ثبت خروجی لغو شد.')
        out=probe(tmp)
        if not videos(out) or videos(out)[0].get('codec_name')!='h264' or (aa and not audios(out)): raise RuntimeError('بررسی خروجی ناموفق بود.')
        if abs(duration(out)-duration(info))>max(0.5,2/30): raise RuntimeError('مدت ورودی و خروجی متفاوت است.')
        # Decode the full output; no output is written by this check.
        checked([tool('ffmpeg'),'-hide_banner','-nostdin','-v','error','-xerror','-err_detect','explode','-threads','2','-filter_threads','2','-i',str(tmp),'-map','0:v:0','-map','0:a:0?','-f','null','-'])
        if stop and stop.is_set(): raise RuntimeError('تبدیل پیش از ثبت خروجی لغو شد.')
        if dst.exists(): return 'EXISTS','خروجی هنگام تبدیل ایجاد شد و تغییر نکرد.'
        # Windows rename refuses overwriting; on POSIX exclusive hard-link then remove temp.
        if os.name=='nt': tmp.rename(dst)
        else: os.link(tmp,dst)
    note=('HDR -> SDR; ' if hdr else '')+('فقط اولین مسیر صدا و تصویر انتخاب شد. ' if len(aa)>1 or len(vv)>1 else '')+'پخش کامل و مدت خروجی بررسی شد. هماهنگی صدا و تصویر را دستی بررسی کنید.'
    return 'OK',note

def batch(source,target,quality,emit,stop):
    source=source.resolve();target=target.resolve()
    if not source.is_dir(): raise ValueError('پوشهٔ ورودی وجود ندارد.')
    if source==target or source in target.parents or target in source.parents: raise ValueError('دو پوشهٔ جدا انتخاب کنید که داخل یکدیگر نباشند.')
    tool('ffmpeg');tool('ffprobe')
    target.mkdir(parents=True,exist_ok=True)
    files=sorted(p for p in source.rglob('*') if p.is_file() and not p.is_symlink() and p.suffix.lower() in EXTS)
    emit(f'تعداد ویدئوها: {len(files)}')
    import datetime
    report=target/f"report-{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.csv"
    counts={'OK':0,'ERROR':0,'EXISTS':0}
    with report.open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['source','output','status','details'])
        for i,p in enumerate(files,1):
            if stop.is_set(): break
            dst=target/p.relative_to(source).parent/(p.name+'.compatible.mp4')
            emit(f'[{i}/{len(files)}] {p.name}')
            try: status,note=convert(p,dst,quality,stop)
            except Exception as ex: status,note='ERROR',str(ex)
            counts[status]+=1;w.writerow([str(p.relative_to(source)),str(dst.relative_to(target)),status,note]);f.flush()
            emit({'OK':'موفق','ERROR':'خطا','EXISTS':'موجود'}[status]+': '+note[:250])
    emit(f"پایان | موفق {counts['OK']} | خطا {counts['ERROR']} | موجود {counts['EXISTS']} | گزارش: {report.name}")
    return counts

def gui():
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    root=tk.Tk();root.title('HAMIN | سازگاری ویدئو');root.geometry('760x520')
    src=tk.StringVar();dst=tk.StringVar();quality=tk.StringVar(value='1080'); q=queue.Queue();stop=threading.Event(); running=False
    outer=ttk.Frame(root,padding=14);outer.pack(fill='both',expand=True);outer.columnconfigure(0,weight=1);outer.rowconfigure(8,weight=1)
    ttk.Label(outer,text='آرشیو فیلم‌های حامین — تبدیل روی کپی، بدون تغییر اصل',font=('Segoe UI',14,'bold')).grid(row=0,column=0,columnspan=2,sticky='e',pady=8)
    for n,label,var in [(1,'پوشه فیلم‌های اصلی',src),(3,'پوشه خروجی جداگانه',dst)]:
        ttk.Label(outer,text=label).grid(row=n,column=0,columnspan=2,sticky='e')
        ttk.Entry(outer,textvariable=var).grid(row=n+1,column=0,sticky='ew',pady=5)
        ttk.Button(outer,text='انتخاب پوشه',command=lambda v=var: v.set(filedialog.askdirectory() or v.get())).grid(row=n+1,column=1,padx=5)
    opt=ttk.Frame(outer);opt.grid(row=5,column=0,columnspan=2,sticky='e',pady=8)
    ttk.Label(opt,text='کیفیت:').pack(side='right')
    ttk.Radiobutton(opt,text='1080p (پیشنهادی)',variable=quality,value='1080').pack(side='right')
    ttk.Radiobutton(opt,text='720p (سبک‌تر)',variable=quality,value='720').pack(side='right')
    ttk.Label(outer,text='ابتدا فقط چند فایل نمونه را امتحان کنید. خروجی SDR / MP4 / H.264 / AAC').grid(row=6,column=0,columnspan=2,sticky='e')
    controls=ttk.Frame(outer);controls.grid(row=7,column=0,columnspan=2,sticky='ew',pady=8)
    log=tk.Text(outer,height=12,wrap='word',font=('Consolas',10));log.grid(row=8,column=0,columnspan=2,sticky='nsew')
    def start():
        nonlocal running
        if running:return
        if not src.get() or not dst.get():messagebox.showerror('HAMIN','هر دو پوشه را انتخاب کنید.');return
        a,b,c=Path(src.get()),Path(dst.get()),quality.get();stop.clear();running=True;go.config(state='disabled');cancel.config(state='normal')
        def worker():
            try:batch(a,b,c,q.put,stop)
            except Exception as ex:q.put('خطا: '+str(ex))
            finally:q.put(None)
        threading.Thread(target=worker,daemon=True).start()
    def poll():
        nonlocal running
        while not q.empty():
            m=q.get()
            if m is None:running=False;go.config(state='normal');cancel.config(state='disabled')
            else:log.insert('end',m+'\n');log.see('end')
        root.after(150,poll)
    def close():
        if running:messagebox.showinfo('HAMIN','ابتدا توقف را بزنید و تا پایان پردازش فایل فعلی صبر کنید.')
        else:root.destroy()
    go=ttk.Button(controls,text='شروع تبدیل',command=start);go.pack(side='right')
    cancel=ttk.Button(controls,text='توقف پس از فایل فعلی',command=stop.set,state='disabled');cancel.pack(side='right',padx=8)
    root.protocol('WM_DELETE_WINDOW',close);root.after(150,poll);root.mainloop()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path);p.add_argument('--output',type=Path);p.add_argument('--quality',choices=['1080','720'],default='1080');a=p.parse_args()
    if a.source and a.output:
        c=batch(a.source,a.output,a.quality,print if sys.stdout else lambda msg:None,threading.Event());sys.exit(int(c['ERROR']>0))
    elif a.source or a.output:p.error('Both --source and --output are required')
    else:gui()
