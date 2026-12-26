import hashlib,subprocess as sp,os,pathlib,json
root=pathlib.Path(__file__).resolve().parent
os.chdir(root)
def git(*args):
    return sp.check_output(['git',*args])
R='13f8d0d5f742df8cb33f4c40690ec4ced42222b0'
B='64bc1b994f0a7ee1dd1e2139800acf0e25c4eb23'
D='d8582a7d8dae6489a21e8b92eb0d74e0a93f314f'
refs={'refs/heads/codex/reliability-20261201':R,'refs/tags/before-round-recovery-20261201^{}':D,'refs/tags/box3-before-mic-boot-20261110^{}':B}
live=git('ls-remote','origin',*refs).decode().splitlines()
assert {v+'\t'+k for k,v in refs.items()}==set(live)
path='recovery/box3/2026-11-10-running/firmware/'
c='recovery/candidates/2026-12-01-'
assert not git('diff','--name-only',D,R,'--',':(top)'+path,':(top)'+c+'wifi-recovery')
dest=root/'baseline'
dest.mkdir()
for p in git('ls-tree','-r','--full-tree','--name-only',B,path).decode().splitlines():
    file=dest/p[len(path):]
    file.parent.mkdir(exist_ok=True,parents=True)
    file.write_bytes(git('show',B+':'+p))
m=dest/'main'
w=git('show',R+':'+c+'wifi-recovery/wifi.patch')
sp.run(['git','apply','--whitespace=nowarn','-'],input=w,cwd=m,check=True,env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(dest)))
for name in ['wifi_recovery_guard.h','wifi_recovery_adapter.inc']:
    p=m/name
    p.write_bytes(p.read_bytes().replace(b'\r\n',b'\n'))
def hint(name):return git('show',R+':'+c+'discovery-hint/'+name)
manifest=json.loads(hint('source-manifest.json'))
sha=lambda b:hashlib.sha256(b).hexdigest()
patch=hint('hint.patch').replace(b'\r\n',b'\n')
assert sha(patch)==manifest['patch_sha256']
p=m/'discovery_hint.c'
assert sha(p.read_bytes())==manifest['baseline_sha256']
block=b''.join(l[1:]+b'\r\n' for l in patch.splitlines() if l.startswith(b'-') and not l.startswith(b'---'))
assert p.read_bytes().count(block)==1
p.write_bytes(p.read_bytes().replace(block,b''))
checks={'voice_agent.c':'445f74ec9410f74e3aa9944e6078934f25b208d19b67d9951dc8c03077ce4c0c','wifi_recovery_guard.h':'c67da64c8a73f6309d80e5237e40e3d06e4d147d8bb69b6e55a93c8c588a5ee4','wifi_recovery_adapter.inc':'2b40db9d56acfb7d5d415cd7813f9e8113cd1ae2ea2167294e60b9e75972ead6','discovery_hint.c':manifest['candidate_sha256']}
for name,d in checks.items():assert sha((m/name).read_bytes())==d,name
files={p.relative_to(dest).as_posix():sha(p.read_bytes()) for p in dest.rglob('*') if p.is_file()}
assert len(files)>70
(root/'baseline.json').write_text(json.dumps(dict(remote=live,files=files,historical_image=manifest['normal_candidate_image_sha256']),indent=2),encoding='utf8')
print(len(files),'files verified',checks)
