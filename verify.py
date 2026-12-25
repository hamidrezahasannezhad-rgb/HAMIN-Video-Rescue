import subprocess as sp, os, hashlib, json, csv, time, ctypes
from pathlib import Path
exe=Path('dist/HAMIN-Video-Rescue.exe').absolute()
src=Path('فیلم ها').absolute()
src.mkdir()
v=src/'نمونه.mkv'
sp.run(['.\\original-encoder.exe','-v','error','-f','lavfi','-i','testsrc2=size=1920x1080:rate=25','-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','1','-c:v','libx264','-preset','ultrafast',str(v)],check=True)
digest=lambda p:hashlib.sha256(p.read_bytes()).digest()
original=digest(v)
env=dict(os.environ,PATH=os.environ['SystemRoot']+'\\System32')
for quality in ('720','1080'):
    dst=Path(quality).absolute()
    cmd=[exe,'--source',src,'--output',dst,'--quality',quality]
    sp.run(cmd,cwd=exe.parent,env=env,timeout=120,check=True)
    out=dst/(v.name+'.compatible.mp4')
    data=json.loads(sp.check_output(['.\\original-probe.exe','-v','error','-show_streams','-of','json',out]))['streams']
    assert data[1]['codec_name']=='aac' and data[0]['height']==int(quality) and data[0]['codec_name']=='h264'
    stamp=out.stat().st_mtime_ns
    sp.run(cmd,cwd=exe.parent,env=env,timeout=120,check=True)
    assert stamp==out.stat().st_mtime_ns and original==digest(v)
    assert any('EXISTS' in p.read_text(encoding='utf-8-sig') for p in dst.glob('*.csv'))
    print(quality,'conversion, source integrity, overwrite guard passed')
p=sp.Popen([exe],cwd=exe.parent,env=env)
try:
    for i in range(90):
        if ctypes.windll.user32.FindWindowW(None,'HAMIN | سازگاری ویدئو'):break
        time.sleep(1)
    else:raise RuntimeError('Window missing')
    print('Persian GUI opened')
finally:
    sp.run(['taskkill','/T','/F','/PID',str(p.pid)])
