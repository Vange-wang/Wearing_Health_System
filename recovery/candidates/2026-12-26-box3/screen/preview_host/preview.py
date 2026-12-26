"""Build the headless BOX-3 preview. All generated files stay next to this script."""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, os, re, shutil, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
BUILD = Path('build')
BUILD.mkdir(exist_ok=True)
for var in ('TEMP', 'TMP', 'TMPDIR'):
    os.environ[var] = str(BUILD.resolve())
LV = Path('../components/lvgl__lvgl')
MAIN = Path('../main')
cc = os.environ.get('BOX_PREVIEW_CC')
cc = cc or shutil.which('clang') or shutil.which('gcc')
if not cc:
    raise SystemExit('Set BOX_PREVIEW_CC to your native MinGW clang.exe or gcc.exe.')
FLAGS = ['-std=gnu11','-O1','-fno-strict-aliasing','-DLV_CONF_INCLUDE_SIMPLE=1','-DLV_KCONFIG_IGNORE=1',
         '-I.',f'-I{LV}',f'-I{MAIN}', '-ffunction-sections','-fdata-sections']
ap = argparse.ArgumentParser()
ap.add_argument('--stub', action='store_true', help='use the private test scene')
ap.add_argument('--build-only', action='store_true', help='compile LVGL and font only')
ap.add_argument('--steps',type=int,default=19,choices=range(1,121),metavar='N')
ap.add_argument('--force',action='store_true')
args=ap.parse_args()
def want(p):
    k=p.relative_to(LV/'src').as_posix()
    return bool(re.match(r'(lv_init\.c$|(?:core|display|indev|layouts|misc|themes|tick|widgets|debugging|others)/|draw/(?:[^/]+\.c$|sw/|convert/|snapshot/)|font/(?:lv_font(?:_montserrat_14)?\.c$|fmt_txt/)|stdlib/(?:[^/]+\.c$|builtin/)|osal/lv_os(?:_none)?\.c$|libs/(?:bin_decoder|rle|lodepng)/)',k))
sources=sorted(p for p in (LV/'src').rglob('*.c') if want(p))
sources.append(MAIN/'box_caption_font.c')
fingerprint = hashlib.sha256((str(cc)+repr(FLAGS)).encode()+Path('lv_conf.h').read_bytes())
for p in sorted((LV/'src').rglob('*.h'))+[LV/'lvgl.h',LV/'lv_version.h']:
    fingerprint.update(f'{p} {p.stat().st_mtime_ns}\n'.encode())
obj_dir=BUILD/fingerprint.hexdigest()[:12]
obj_dir.mkdir(exist_ok=True)
def compile_obj(source):
    output=obj_dir/f'{source.stem}.o'
    if not args.force and output.is_file() and output.stat().st_mtime_ns >= source.stat().st_mtime_ns:
        return output
    target=output.with_suffix('.part')
    subprocess.run([cc,*FLAGS,'-c',str(source),'-o',str(target)],check=True)
    target.replace(output)
    return output
print('Compiling',len(sources),'sources from',LV,flush=True)
assert len(set(p.stem for p in sources))==len(sources)
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    objs=list(pool.map(compile_obj,sources))
if args.build_only: raise SystemExit(0)
scene = Path('stub/box_scene.c') if args.stub else MAIN/'box_scene.c'
if not scene.is_file() or not scene.with_suffix('.h').is_file():
    raise SystemExit('Scene sources not present, run with --stub to test the renderer.')
name='stub' if args.stub else 'screen'
exe=BUILD/(name+'.exe')
out=Path('stub-out' if args.stub else 'out')
out.mkdir(exist_ok=True)
rsp=BUILD/'lvgl.rsp'
rsp.write_text('\n'.join(p.as_posix() for p in objs)+'\n',encoding='ascii')
predef=['-Ishim']
subprocess.run([cc,*FLAGS,*predef,'preview.c','harness.c',str(MAIN/'caption_text.c'),str(scene),'@'+str(rsp),'-o',str(exe),'-Wl,--gc-sections','-lm'],check=True)
subprocess.run([str(exe.resolve()),str(args.steps)],cwd=out,check=True,timeout=45)
hashes=[f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.as_posix()}' for p in [scene,scene.with_suffix('.h'),MAIN/'box_caption_font.c',MAIN/'box_art.h',MAIN/'caption_ui.c',MAIN/'caption_ui.h',MAIN/'caption_text.c',MAIN/'caption_text.h',MAIN/'search_runner_art.h',LV/'lv_version.h',Path('lv_conf.h'),Path('preview.c'),Path('harness.c')]]
(out/'inputs.sha256').write_text('\n'.join(hashes)+'\n','utf-8')
print((out/'overview.png').resolve())
