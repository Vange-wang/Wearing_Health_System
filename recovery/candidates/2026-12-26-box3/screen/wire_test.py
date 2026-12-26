from host_test import Path,sp,ct,cc,json
import struct,io,wave
s=Path('main/voice_v2_runtime.inc').read_text(encoding='utf8')
types=s[s.index('typedef struct { uint32_t generation, revision;'):s.index('typedef struct {voice_v2_identity_t id;char body')]
Path('tmp/wire_types.h').write_text(types)
body=s[s.index('static uint32_t v2_be32('):s.index('static bool v2_input_continued(')]
assert body.count('while(true) {')==1
body=body.replace('while(true) {','do {').replace('    }\n}\n\n/* RX never','    } while(0);\n}\n\n/* RX never')
assert 'while(0);' in body
Path('tmp/wire_runtime.h').write_text(body,encoding='utf8')
cmd=[cc,'--target=x86_64-pc-windows-msvc','-O2','-ffreestanding','-fno-builtin','-std=c11','-Wall','-Werror','-Wno-unused-function','-Wno-unused-variable','-Wno-unused-but-set-variable','-DCAPTION_UI_HOST_TEST','-DUPDATED','-Ihost','-Itmp','-Imain','-c']
for i,p in enumerate(['host/wire.c','main/caption_text.c']):
    sp.run(cmd+[p,'-o',f'tmp/wire{i}.obj'],check=True)
sp.run([cc.with_name('lld-link.exe'),'/dll','/noentry','/nodefaultlib','/out:tmp/wire.dll','tmp/wire0.obj','tmp/wire1.obj'],check=True)
d=ct.CDLL(str(Path('tmp/wire.dll').resolve()));d.value.restype=ct.c_char_p
d.setup(0)
b=io.BytesIO()
with wave.open(b,'wb') as w:
    w.setparams((1,2,16000,0,'NONE','NONE'))
    w.writeframes(b'\1\0'*960)
wav=b.getvalue()
def msg(t,data):return t+struct.pack('>I',len(data))+data
def stream(items,end=b'D',answer=None):
    chunks=[msg(b'M',b'{"search":true}')]
    for i,item in enumerate(items,1):
        val=struct.pack('>II',i,len(wav))+wav if item is None else struct.pack('>IIQ',i,0xffffffff,len(item))+item
        chunks.append(msg(b'F',val))
        if item is None and i==(answer or items.index(None)+1):chunks.append(msg(b'M',b'{"search":false}'))
    return b''.join(chunks)+msg(end,json.dumps({'frames':len(items)}).encode())
results={}
def trial(case,items,mode,ok,want,end=b'D',answer=None):
    g=1+len(results)
    wire=stream(items,end,answer);res=d.feed(g,1,mode,wire,len(wire))
    d.owner(0);d.paint(100+g*20,1,0)
    v=d.value().decode()
    stats=[d.stats(i) for i in range(5)]
    results[case]=[res,*stats]
    assert bool(res)==ok and v==want,(case,res,v,stats)
    if ok and items.count(None):assert stats[0]==256 and stats[1]==3840*items.count(None) and stats[3]==items.count(None)
items=[None,b'BOX3',None,'末句'.encode()]
trial('player_first',items,0,True,'BOX3末句')
trial('network_first',items,1,True,'BOX3末句')
trial('codec_failure',items,2,False,'')
trial('fence_failure',items,3,False,'')
trial('tail_cancel',items,4,True,'')
trial('terminal_error',items,0,False,'',b'X')
trial('caption_before_audio',[b'old',None,b'new'],0,True,'new')
trial('malformed_caption',[None,b'\xff',None,b'ok'],1,True,'ok')
trial('capacity_does_not_abort',[None]+[b'x']*200+[None,b'END'],1,True,'x'*32)
for i in range(8):d.paint(400+i*20,1,0)
assert d.value().decode().endswith('END')
trial('no_pcm',[b'early'],0,True,'')
for mode in (0,1):
    trial('comfort_then_answer_'+str(mode),[None,'好的，我查一下。'.encode(),None,'结果'.encode()],mode,True,'结果',answer=3)
print(results)
Path('wire-results.json').write_text(json.dumps(results,indent=2))
