"""Full real hint C red/green and data validation; no real NVS/network."""
from pathlib import Path
import argparse,ctypes as C,hashlib,json,re,subprocess,sys
sys.dont_write_bytecode=True
from reconstruct import reconstruct
H=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('--clang',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
O=args.output.resolve();O.mkdir(parents=True,exist_ok=True)
assert O!=H and not O.is_relative_to(H), 'Keep generated DLLs outside the public candidate directory'
original,candidate=reconstruct()
(O/'original.c').write_bytes(original);(O/'candidate.c').write_bytes(candidate)
seed=re.search(rb'const uint8_t seed\[4\]=\{([0-9,]+)\};',original)
assert seed is not None
seed_prefix=[int(x) for x in seed[1].split(b',')[:3]]
shim=(H/'fixture_shim.h').read_text(encoding='utf-8')
shim=shim.replace('static unsigned opens,reads,closes;','static unsigned opens,reads,closes;')
shim=shim.replace('static service_origin_snapshot_t current;', 'static service_origin_snapshot_t current;static int open_error,read_error;static size_t read_size=16;')
shim=shim.replace('opens++;*h=1;return ESP_OK;', 'opens++;*h=1;return open_error;')
shim=shim.replace('reads++;if(!nvs_present)', 'reads++;if(read_error)return read_error;if(!nvs_present)')
shim=shim.replace('*s=16;return ESP_OK;', '*s=read_size;return ESP_OK;')
wrap=r'''
static uint8_t own[4],mask[4],answer[4];
__declspec(dllexport) void reset(void){memset(&h,0,sizeof(h));memset(&current,0,sizeof(current));memset(fixture,0,16);memset(answer,0xee,4);opens=reads=closes=0;lock_depth=0;nvs_present=false;ready_present=false;open_error=read_error=0;read_size=16;uint8_t a[4]={198,51,100,2},m[4]={255,255,255,240};memcpy(own,a,4);memcpy(mask,m,4);}
__declspec(dllexport) void record(unsigned last){memset(fixture,0,16);fixture[0]=1;fixture[4]=own[0];fixture[5]=own[1];fixture[6]=own[2];fixture[7]=(uint8_t)last;fixture[8]=own[0];fixture[9]=own[1];fixture[10]=own[2];memcpy(fixture+12,mask,4);nvs_present=true;}
__declspec(dllexport) void corrupt(unsigned at,unsigned value){if(at<16)fixture[at]=(uint8_t)value;}
__declspec(dllexport) void errors(int o,int r,unsigned size){open_error=o;read_error=r;read_size=size;}
__declspec(dllexport) void init(void){discovery_hint_init();}
__declspec(dllexport) void network(unsigned g,unsigned up){discovery_hint_network(g,up!=0,own,mask);}
__declspec(dllexport) void subnet(unsigned a,unsigned b,unsigned c,unsigned m){own[0]=(uint8_t)a;own[1]=(uint8_t)b;own[2]=(uint8_t)c;mask[3]=(uint8_t)m;}
__declspec(dllexport) void ready(unsigned generation,unsigned last,unsigned mismatch){
 memset(&current,0,sizeof(current));current.epoch=7;current.wifi_generation=generation;current.port=8710;current.ipv4[0]=own[0];current.ipv4[1]=own[1];current.ipv4[2]=own[2];current.ipv4[3]=(uint8_t)last;current.instance[0]=5;ready_present=true;
 service_origin_snapshot_t borrowed=current;
 if(mismatch==1)borrowed.epoch++;if(mismatch==2)borrowed.wifi_generation++;if(mismatch==3)borrowed.port++;if(mismatch==4)borrowed.ipv4[3]++;if(mismatch==5)borrowed.instance[0]++;if(mismatch==6)ready_present=false;
 discovery_hint_note_ready(&borrowed);
}
__declspec(dllexport) unsigned select(unsigned null_arg){return discovery_hint_target(null_arg==1?NULL:own,null_arg==2?NULL:mask,null_arg==3?NULL:answer);}
__declspec(dllexport) unsigned metric(unsigned k){switch(k){case 0:return answer[3];case 1:return h.stored_valid;case 2:return h.ram_valid;case 3:return opens;case 4:return reads;case 5:return closes;case 6:return lock_depth;}return 0;}
'''
cc=args.clang.resolve()
assert cc.is_file() and cc.with_name('lld-link.exe').is_file()
def build(source,name):
 s=source.read_text(encoding='utf-8');body='\n'.join(l for l in s.splitlines() if not l.startswith('#include '))
 f=O/(name+'.c');f.write_text(shim+'\n'+body+'\n'+wrap,encoding='utf-8');obj=f.with_suffix('.obj');dll=f.with_suffix('.dll')
 for cmd in ([str(cc),'-target','x86_64-pc-windows-msvc','-ffreestanding','-fno-builtin','-c',str(f),'-o',str(obj)],[str(cc.with_name('lld-link.exe')),'/dll','/noentry','/nodefaultlib','/machine:x64',str(obj),'/out:'+str(dll)]):subprocess.run(cmd,check=True,capture_output=True,text=True)
 return C.CDLL(str(dll))
old=build(O/'original.c','red');lib=build(O/'candidate.c','green');checks=[]
def check(name,yes):
 checks.append(dict(name=name,pass_=bool(yes)));assert yes,name
# The red case derives only the already-public old seed prefix, never a live LAN address.
for handle in (old,lib):handle.reset();handle.subnet(*seed_prefix,240);handle.record(3);handle.init();handle.network(9,1)
check('real red stored overridden',old.select(0)==3 and old.metric(0)!=3)
check('green stored selected',lib.select(0)==2 and lib.metric(0)==3)
lib.ready(9,5,0);check('RAM wins over different stored',lib.select(0)==2 and lib.metric(0)==5)
for last in (0,2,15,16):
 lib.reset();lib.record(last);lib.init();check('bad peer '+str(last),lib.select(0)==0)
for offset,value in ((0,2),(1,1),(2,1),(3,1),(4,127),(4,224),(5,21),(8,171),(11,1),(12,0),(15,253)):
 lib.reset();lib.record(3);lib.corrupt(offset,value);lib.init();check('record rejects '+str((offset,value)),lib.select(0)==0)
lib.reset();lib.init();check('missing record broadcast',lib.select(0)==0)
lib.reset();lib.record(3);lib.init();lib.subnet(203,0,113,240);check('cross subnet broadcast',lib.select(0)==0)
lib.reset();lib.record(3);lib.init();lib.subnet(198,51,100,248);check('changed mask broadcast',lib.select(0)==0)
for i in (1,2,3):
 lib.reset();lib.record(3);lib.init();check('null argument '+str(i),lib.select(i)==0 and lib.metric(0)==0xee)
for o,r,size in ((1,0,16),(4354,0,16),(0,1,16),(0,4354,16),(0,0,15),(0,0,17)):
 lib.reset();lib.record(3);lib.errors(o,r,size);lib.init();lib.init();check('NVS errors '+str((o,r,size)),lib.select(0)==0 and lib.metric(3)==1 and lib.metric(5)==(0 if o else 1))
for mismatch in range(1,7):
 lib.reset();lib.init();lib.network(9,1);lib.ready(9,3,mismatch);check('READY tuple mismatch '+str(mismatch),lib.metric(2)==0 and lib.select(0)==0)
lib.reset();lib.init();lib.network(9,0);lib.ready(9,3,0);check('down cannot note',lib.metric(2)==0)
lib.reset();lib.init();lib.network(10,1);lib.ready(9,3,0);check('old generation cannot note',lib.metric(2)==0)
lib.reset();lib.init();lib.network(9,1);lib.ready(9,3,0);check('valid READY notes RAM',lib.metric(2)==1 and lib.select(0)==2 and lib.metric(0)==3)
check('all locks balanced',lib.metric(6)==0)
result=dict(status='PASS',count=len(checks),checks=checks,source_sha256=hashlib.sha256((O/'candidate.c').read_bytes()).hexdigest(),limits='Full fixed C with synthetic NVS/origin. No network, credentials, real stored device record, SDK or hardware test.')
(O/'results.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k!='checks'}))
