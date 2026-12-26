import subprocess as sp,ctypes as ct,sys,os,json,shutil
from pathlib import Path
os.chdir(Path(__file__).parent)
os.environ['TMP']=os.environ['TEMP']=str(Path('tmp').resolve())
cc=next(Path('D:/esp-idf-tools/tools/esp-clang').glob('*/*/bin/clang.exe'))
def build(old):
    if old: raise ValueError("The original SDK is not included. Pass new to test the candidate.")
    main='main'
    name='old' if old else 'new'
    cmd=[cc,'--target=x86_64-pc-windows-msvc','-O2','-ffreestanding','-fno-builtin','-std=c11','-Wall','-Werror','-Wno-unused-function','-Wno-unused-variable','-Wno-unused-but-set-variable','-DCAPTION_UI_HOST_TEST','-Ihost','-I'+main,'-c']
    if not old:cmd+=['-DUPDATED']
    for src,target in [('host/fixture.c','ui'),(main+'/caption_text.c','text')]:
        sp.run(cmd+[src,'-o','tmp/'+name+target+'.obj'],check=True)
    f=Path('tmp/'+name+'.dll')
    sp.run([cc.with_name('lld-link.exe'),'/dll','/noentry','/nodefaultlib','/out:'+str(f),'tmp/'+name+'ui.obj','tmp/'+name+'text.obj'],check=True)
    d=ct.CDLL(str(f.resolve()));d.value.restype=ct.c_char_p
    if not old:
        bypass=Path('tmp/no-store.dll')
        shutil.copyfile(f,bypass)
        e=ct.CDLL(str(bypass.resolve()));e.value.restype=ct.c_char_p
        e.setup(1);e.prepare_ui(1,1);e.played(1,1,1);e.paint(100,1,0)
        flags={'storage_failure':e.value().decode()=='字幕不可用'}
        e.end_ui(1,1,0);e.paint(102,1,0)
        flags['storage_cancel']=not e.value() and e.metric(6)==1
        e.fallback()
        flags['task_failure']=e.value().decode()=='屏幕更新不可用' and e.metric(6)==0 and e.metric(0)==0
        d.fault_flags=flags
    d.setup(0)
    return d
def run(old):
    d=build(old)
    def draw(t=0):
        d.paint(t,1,0);return d.value().decode()
    r={}
    d.start(1);d.submit(b'BOX3',1)
    r['latin_before_finish']=draw()=='BOX3'
    d.finish(1);assert draw(1)=='BOX3'
    d.owner(0);r['normal_rearm_keeps_last']=draw(2)=='BOX3'
    r['expired']=draw(3100)==''
    d.owner(2);d.start(2);d.submit(('汉'*110+'末字').encode(),2)
    for t in range(3200,3400,20):v=draw(t)
    r['long_current_tail']=v.endswith('末字')
    d.cancel(2);r['cancel']=not draw(3410)
    d.start(3);d.owner(3);d.submit('测试'.encode(),3);d.paint(3420,1,1)
    r['cancel_during_paint']=not d.value()
    r['no_lvgl_without_lock']=not d.metric(0)
    if not old:
        import extra
        r.update(extra.checks(d))
    print(r)
    Path('old-results.json' if old else 'ui-results.json').write_text(json.dumps(r,indent=2))
    assert all(r.values())
if __name__=='__main__':run(sys.argv[1]=='old')
