"""Authenticated V2, synthetic peer frames. No actual addresses or sensor values."""
import asyncio
import json
import struct
import pytest
from test_long_response import SID,service,query
from app.box_actions import command

# Slot bytes: token, phase + paused/pending/selected, independent age in ms,
# HR, oxygen, battery and already validated measurement field mask.
A=(11,35,1500,71,98,84,3)
B=(22,3,500,83,96,62,3)
OFF=(22,8,0xffffffff,0,0,255,0)
def wire(first=A,second=B,stamp=1234,sid=SID):
    return sid+struct.pack('!QIBIBBBBIBIBBBB',stamp,*first,*second).hex()

@pytest.mark.parametrize("text,slot,op",[
    ("请断开一号设备",1,"disconnect"),("帮我把二号手环断开",2,"disconnect"),
    ("断开设备2的连接",2,"disconnect"),("断开第一个检测件",1,"disconnect"),
    ("连接二号检测设备",2,"connect"),("重新连接设备一",1,"connect"),
    ("给我连上第二台设备",2,"connect"),("把1号手环连接上",1,"connect"),
    ("连接设备二。",2,"connect"),("请帮我连接1号设备",1,"connect"),
    ("查看设备一的心率",1,"hr"),("我的二号设备血氧多少",2,"oxygen"),
    ("一号的血氧饱和度是多少",1,"oxygen"),("两个手环的心率分别是多少",3,"hr"),
    ("两台检测件的血氧",3,"oxygen"),("设备一和设备二的心率",3,"hr"),
    ("设备1的电量",1,"battery"),("两台设备还有多少电",3,"battery"),
    ("读一下两台设备的数据",3,"both"),("看看第2台的心率和血氧",2,"both"),
    ("帮我看看手环，脸上没有。",3,"state"),("我的第二台检测设备连上了吗",2,"state"),
    ("两个手环都连上了吗",3,"state"),("一号设备有没有连接",1,"state"),
    ("查一下设备一的读数",1,"both"),("二号手环连接状态",2,"state"),
    ("请断开二号检测件。",2,"disconnect"),("帮我连一下1号手环",1,"connect"),
])
def test_spoken(text,slot,op):
    q=command(text)
    assert (q.slot,q.operation)==(slot,op)

@pytest.mark.parametrize("text",[
    "不要断开设备一","别连接设备二","他说断开设备一","断开一号再连接二号","连接一号和二号",
    "断开两个手环","请翻译连接设备一","为什么断开设备一","断开设备一会怎样","设备二是不是已经断开了",
    "断开", "连接", "断开设备一吗","连接三号设备","断开12号设备","断开第一台设备，算了",
    "我要查找如何断开设备一","把手环断开","不需要连接设备一","断开一号设备的命令","把设备一和设备二都断开",
    "断开1号设备？怎么回事","他建议断开设备一","不要\n连接设备一","帮我看看二号设备的心率正常吗",
    "测一测血压","打开无线网络","断开网络","把小王的手环断开","“断开设备二”",
])
def test_safety(text):
    q=command(text)
    assert not q or q.operation not in ('connect','disconnect')

@pytest.mark.parametrize('bad',['','F'*100,'a'*99,'z'*100,wire(sid='b'*32),wire(second=(11,3,0,88,95,70,3)),wire(first=(0,3,0,88,95,70,3))])
def test_invalid(bad):
    from app.box_nodes import Nodes
    cache=Nodes()
    assert not cache.accept(SID,bad)
    assert not cache.snapshot(SID)

def test_order_expiry():
    from app.box_nodes import Nodes
    now=[0.]
    cache=Nodes(lambda:now[0])
    assert cache.accept(SID,wire())
    assert not cache.accept(SID,wire(stamp=1233))
    assert not cache.snapshot('b'*32)
    assert cache.snapshot(SID)[0].hr==71
    now[0]=59.
    assert not cache.accept(SID,wire())
    assert not cache.snapshot(SID)[0].hr and cache.snapshot(SID)[1].hr==83
    now[0]=60.1
    assert not cache.snapshot(SID)

@pytest.mark.parametrize('phrase,second,op,yes,no',[
 ('一号设备的心率是多少',B,None,'71','83'),
 ('二号设备的血氧是多少',B,None,'96','98'),
 ('读一下二号手环的心率和血氧',B,None,'83','71'),
 ('二号设备还有多少电',B,None,'62','84'),
 ('两台手环的心率',B,None,'83','96'),
 ('看看两台设备的电量',B,None,'84','71'),
 ('二号设备的心率',OFF,None,'未连接','71'),
 ('二号设备的心率',(22,3,60001,83,96,62,3),None,'新读数','83'),
 ('二号设备的血氧',(22,3,0,83,96,62,1),None,'新读数','96'),
 ('二号设备的血氧',(22,3,0,83,0,62,3),None,'新读数','83'),
 ('连接设备二',OFF,3,'连接','已连接'),
 ('断开设备二',B,4,'断开','已断开'),
 ('断开设备一',B,2,'断开','已断开'),
 ('断开设备二',OFF,None,'未连接','设备一'),
 ('连接设备二',B,None,'已连接','设备一'),
 ('断开设备二',(22,19,500,83,96,62,3),None,'处理中','已断开'),
 ('连接设备二',(0,0,0xffffffff,0,0,255,0),None,'查找','已连接'),
 ('断开手环',B,None,'几号','已断开'),
])
def test_typed(tmp_path,phrase,second,op,yes,no):
    async def run():
        svc,sdk=service(tmp_path,True)
        private=type(svc.tts)()
        svc.box_data=lambda:(None,private)
        async def recognize(_):return phrase
        svc.recognize=recognize
        try:
            svc.nodes.accept(SID,wire(second=second))
            result=await query(svc)
            assert result[-1][0]==b'D' and not sdk.calls
            meta=json.loads(result[0][1])
            assert meta.get('node_op')==op and meta['box_action']==1
            assert meta.get('node_token')==((11 if op<3 else 22) if op else None)
            line=svc.store.turn.draft[1]
            assert yes in line and no not in line
            if yes.isdigit():assert not svc.tts.pieces and private.pieces
            assert svc.store.turn.memory_action==(1,None)
        finally:await svc.close()
    asyncio.run(run())


def test_authenticated_status(tmp_path):
    from fastapi import FastAPI
    from app.voice_v2 import make_router
    from app.device_auth import install_device_auth
    import httpx
    async def run():
        svc,_=service(tmp_path,True)
        svc.health=lambda:dict(ready=True)
        api=FastAPI()
        install_device_auth(api,token='test',mode='required')
        api.include_router(make_router(lambda:svc))
        path='/api/v2/voice/'
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),base_url='http://test') as c:
                assert (await c.get(path+'nodes')).status_code in (401,403)
                assert (await c.get(path+'health',headers={'x-box-nodes':wire()})).status_code in (401,403)
                assert not svc.nodes.snapshot(SID)
                c.headers['x-device-token']='test'
                r=await c.get(path+'health',headers={'x-box-nodes':wire()})
                assert r.status_code==200 and 'nodes' not in r.json()
                data=(await c.get(path+'nodes')).json()['nodes']
                assert data==[dict(slot=i,connected=True,pending=False,hr=True,oxygen=True,battery=True) for i in (1,2)]
                assert (await c.get(path+'health',headers={'x-box-nodes':'bad'})).status_code==200
                assert svc.nodes.snapshot(SID)[0].hr==71
                svc.store.reset_session('e'*32,svc.store.session_challenge())
                assert (await c.get(path+'nodes')).json()=={'nodes':[]}
        finally:await svc.close()
    asyncio.run(run())


def test_stale_or_unselected():
    from app.box_nodes import Nodes,resolve
    now=[0.]
    cache=Nodes(lambda:now[0])
    cache.accept(SID,wire(first=(11,3,0,71,98,81,3)))
    meta={}
    source=lambda:(None,object())
    assert '没有使用中' in resolve(command('心率多少'),cache,SID,source,meta).reply
    now[0]=16.
    assert '还没收到' in resolve(command('断开一号设备'),cache,SID,source,meta).reply
    assert not meta
    cache.accept(SID,wire(stamp=9999))
    assert '71' in resolve(command('心率多少'),cache,SID,source,meta).reply
    assert '71' not in resolve(command('一号设备心率'),cache,SID,lambda:(None,None),meta).reply


@pytest.mark.parametrize("text",["单开设备一","但开二号手环","展开二号设备","断开设备E",
 "断开2台设备","连接2个手环","断开两台设备","情断开一号设备","当我断开2号设备","断开一号手环和二号手环"])
def test_repeat_safely(text):
    q=command(text)
    assert q and not q.operation and not q.slot and q.action==1

@pytest.mark.parametrize('text,op,slot',[
    ('一号手环和二号手环的数据','both',3),('一号和二号的电量','battery',3),
    ('二号设备新域多少','hr',2),('一号设备血养多少','oxygen',1),
    ('把一号设备断开','disconnect',1),('把二号设备断开','disconnect',2),
    ('把二号设备连上','connect',2),('1号设备断开连接','disconnect',1),
])
def test_more_queries(text,op,slot):
    q=command(text)
    assert (q.operation,q.slot)==(op,slot)


def test_spoken_panel_phrases():
    from app.box_actions import command
    for slot,op,line in [
        (2,'connect','帮我把第二个手环重新连一下'),
        (2,'connect','二号设备再连上'),
        (1,'connect','请帮我重连一号手环'),
        (1,'disconnect','把一号设备的蓝牙断开'),
        (2,'disconnect','断开二号手环的蓝牙'),
        (3,'battery','看看一号和二号还剩多少电'),
        (3,'battery','两个手环分别还有多少电'),
        (3,'state','两只手环都在线吗'),
        (1,'oxygen','一号的手环血氧读给我听'),
        (2,'hr','请看看二号手环现在的脉搏'),
        (3,'both','两个手环各自的数据'),
        (1,'state','一号手环还连接着吗')]:
        req=command(line)
        assert req and (req.slot,req.operation)==(slot,op),line
    for line in ('先别重连一号手环','为什么二号设备断开了','把两台手环都断开','帮我把第二个手环重新连一下再断开','别把一号设备的蓝牙断开','重连2台手环','她说断开二号手环的蓝牙','是否断开一号设备','能教我怎么断开一号设备吗'):
        req=command(line)
        assert not req or req.operation not in ('disconnect','connect'),line

@pytest.mark.parametrize("phrase",[
 "同时读取两个设备的数据", "分别播报两台设备的数据","两个设备的数据分开读取",
 "一号和二号的心率和血氧分别是多少","分别读出一号和二号的心率和血氧",
 "把两台设备的数据分开播报","同时查看两台检测设备的数据","逐台播报所有设备的读数",
 "依次播报每个设备的数据","分别督出一号和2号的心率和血氧"])
def test_all_at_once(phrase):
    from app.box_nodes import Nodes, resolve
    cache=Nodes()
    assert cache.accept(SID,wire())
    meta={}
    req=resolve(command(phrase),cache,SID,lambda:(None,object()),meta)
    assert not meta
    assert req.reply=="设备一，心率每分钟71次，血氧百分之98。设备二，心率每分钟83次，血氧百分之96。"

@pytest.mark.parametrize("phrase,want",[
 ("一号的心率，二号的血氧","设备一，心率每分钟71次。设备二，血氧百分之96。"),
 ("二号手环的电量和一号设备心率","设备二电量百分之62。设备一，心率每分钟71次。"),
 ("二号和一号的血氧","设备二，血氧百分之96。设备一，血氧百分之98。"),
 ("一号和一号的心率","设备一，心率每分钟71次。"),
 ("分别报一下两个手环的心率","设备一，心率每分钟71次。设备二，心率每分钟83次。"),
 ("心率多少","设备一，心率每分钟71次。"),
 ("播报检测数据","设备一，心率每分钟71次，血氧百分之98。"),
 ("一号设备的心域和2号设备的血氧","设备一，心率每分钟71次。设备二，血氧百分之96。")])
def test_ordered_metrics(phrase,want):
    from app.box_nodes import Nodes,resolve
    class Once(Nodes):
        calls=0
        def snapshot(self,*a,**k):
            self.calls+=1
            return super().snapshot(*a,**k)
    cache=Once()
    cache.accept(SID,wire())
    meta={}
    assert resolve(command(phrase),cache,SID,lambda:(None,object()),meta).reply==want
    assert not meta and cache.calls==1

@pytest.mark.parametrize("other,missing",[
    (OFF,"未连接"),((22,3,60001,83,96,62,3),"暂无新读数"),((22,3,500,83,96,62,0),"暂无新读数")])
def test_pair_missing_independent(other,missing):
    from app.box_nodes import Nodes,resolve
    cache=Nodes()
    cache.accept(SID,wire(second=other))
    req=command("分别播报两台设备的数据")
    answer=resolve(req,cache,SID,lambda:(None,object()),{}).reply
    assert answer.startswith("设备一，心率每分钟71次，血氧百分之98。设备二")
    assert missing in answer and "83" not in answer and "96" not in answer
    assert "71" not in resolve(req,cache,SID,lambda:(None,None),{}).reply

@pytest.mark.parametrize("phrase",["退下","退下。","退下！"])
def test_only_close(phrase):
    from app.box_actions import session_command
    assert session_command(phrase,9000,True).operation=="end_listening"
    assert session_command(phrase,9000,False) is None

@pytest.mark.parametrize("phrase",["退出","关闭","退出登录","关闭蓝牙","不要退出","请退下","不聊了","再见","休息吧","结束","停止聆听",
 "关闭聆听","别听了","退出一下","他们说退出","喵喵同学，关闭","关闭一号设备","你有没有同学在北京","退出后怎么唤醒","退下吧"])
def test_reject_close(phrase):
    from app.box_actions import session_command
    assert session_command(phrase,14560,True) is None

def test_short_wake_no_global_replacement():
    from app.box_actions import session_command
    for text in ("你有没有同学？","喵喵同学。","妙妙同学"):
        assert session_command(text,14560,True).reply=="我在，你说。"
    assert session_command("你有没有同学？",24000,True) is None
    assert session_command("你有没有同学？",14560,False) is None
    assert session_command("你有没有同学？",0,True) is None

@pytest.mark.parametrize("phrase",["打1号设备断开","断开一号设备的蓝牙","断开一号设备蓝牙","把一号设备的蓝牙给断开",
 "帮我断开一号设备的蓝牙连接","喵喵同学，断开一号设备的蓝牙","断开1号设备蓝牙连接"])
def test_explicit_radio(phrase):
    r=command(phrase)
    assert r.operation=="disconnect" and r.slot==1

@pytest.mark.parametrize("phrase",["单开一号设备的蓝牙","打开一号设备的蓝牙","但开1号设备",
 "不要断开一号设备的蓝牙","他说断开一号设备的蓝牙","断开一号和二号的蓝牙","一号设备心率然后断开二号设备",
 "一号设备的心率和二号设备断开","断开二号设备蓝牙吗","你有没有同学断开一号设备"])
def test_ambiguous_no_action(phrase):
    r=command(phrase)
    assert not r or r.operation not in ("connect","disconnect","end_listening")


# A single intent can be expressed with the subject first or the action first.
@pytest.mark.parametrize("slot,name",[(1,"一号那台"),(2,"2号手环"),(1,"第一台设备"),
    (2,"设备二"),(1,"1号"),(2,"第二个检测件"),(2,"二号那个设备"),(1,"一号手环")])
@pytest.mark.parametrize("op,pattern",[
    ("disconnect","{n}，先帮我断一下吧"),("connect","{n}，麻烦你给我连上"),
    ("disconnect","麻烦你把{n}的蓝牙给断掉"),("connect","我想让{n}重新连一下"),
    ("disconnect","现在帮我断开{n}的蓝牙连接"),("connect","再帮我连一下{n}"),
    ("disconnect","能不能先把{n}断开啊"),("connect","可以帮忙把{n}连上吗"),
    ("disconnect","喵喵同学，{n}的连接帮我断开一下"),("connect","帮我把{n}的蓝牙连一连"),
    ("disconnect","把{n}的蓝牙断了吧"),("connect","{n}帮我重新连接一下好吗"),
    ("disconnect","先断一下{n}"),("connect","给我把{n}再连回去"),
    ("connect","麻烦连接上{n}吧"),("disconnect","请帮我把{n}给断开"),
])
def test_speech_orders(slot,name,op,pattern):
    r=command(pattern.format(n=name))
    assert r and (r.slot,r.operation)==(slot,op)


@pytest.mark.parametrize("line",[
    "断开一号设备吗","一号手环断了","一号手环断开了吧","一号手环断了吧","二号连上了吗","能连接一号吗",
    "你可以教我怎么断开一号吗","断开一号是否安全","一号手环连不上","不要帮我连一号","先不连一号",
    "先把一号断开再连上","不要把一号断了吧","请把两个手环断开","第一台和第二台都连上","帮我连一号或二号",
    "先帮我断开一号再把二号连上","把二号连一下试试会怎样","我说的是把一号断开","请翻译把一号连上",
    "他让我把一号连上","提醒我断开一号","假如把一号断开","请问能不能断开一号","先连接设备十二",
    "断开一号台灯","把二号房间的蓝牙断掉","连一下二号线","一号，别连","不要，帮我断开二号",
    "先帮忙断开2台设备","断开1号2号","断开一号三号","帮我断开第十二台","连一下两台","连一下2只手环",
    "一号设备的蓝牙打开","先帮我单开一号","但开设备二","给我展开二号","联系下一号手环","把一号设备打开",
    "麻烦你别把二号连上好吗","能不能不要断开一号","喵喵同学把一号连上了吗","断开设备一吗",
    "把1号设备连上，再断开","请给我读读断开一号这句话","把一号设备的蓝牙断开了没有",
    "一号已经断开","一号手环断开了","把二号给我断开了吗","我想知道一号怎么连接","二号蓝牙已连接",
    "我想让二号设备连接一号","帮我查下断开二号设备的办法","能不能把一号单开","一号手环跟二号手环连一下",
    "断开一号设备？","麻烦连一下设备二？","连接一号设备?","把一号的蓝牙关掉", "帮我断开一台设备",
])
def test_no_implicit_mutation(line):
    r=command(line)
    assert not r or r.operation not in {"connect","disconnect","end_listening"}


@pytest.mark.parametrize("phrase,slot,op",[
    ("现在一号手环连着没",1,"state"),("二号手环断开了吗",2,"state"),("一号现在连上了没有",1,"state"),
    ("帮我看看二号的蓝牙还连着吗",2,"state"),("看一下两台是不是都连上了",3,"state"),
    ("一号手环电量还剩多少",1,"battery"),("帮忙看下二号还剩多少电",2,"battery"),
    ("二号的心率帮我读一下",2,"hr"),("告诉我血氧是多少，第一台的",1,"oxygen"),
    ("我想听听两台设备的数据",3,"both"),("两台手环的血氧分别是多少",3,"oxygen"),
    ("帮我看下1号的心律",1,"hr"),("二号测的血养是多少",2,"oxygen"),
    ("2号手环现在的心跳有多少",2,"hr"),("把一号的心率报给我听一下",1,"hr"),
    ("心率呢，二号的",2,"hr"),("查下二号的血氧饱和度吧",2,"oxygen"),
    ("两台都在线吗",3,"state"),("一号和二号现在电量各是多少",3,"battery"),
    ("二号报血氧，一号报心跳",3,"items"),("一号看心率，二号看血氧",3,"items"),
    ("先给我报一下两台设备的心率",3,"hr"),("麻烦看下二号手环的数据",2,"both"),
])
def test_speech_query_order(phrase,slot,op):
    r=command(phrase)
    assert r and (r.slot,r.operation)==(slot,op)
    if op=="items":
        assert r.items==(((2,"oxygen"),(1,"hr")) if phrase.startswith("二") else ((1,"hr"),(2,"oxygen")))


@pytest.mark.parametrize("phrase,action",[
    ("网络设置帮我打开一下",2),("麻烦帮我把无线网设置打开",2),("麻烦你帮我搜下附近的手环",3),
    ("帮我找找周围的设备",3),("帮助页面帮我打开",4),("把主页打开吧",5),("现在帮我回到首页吧",5),
    ("心率帮我读一下",1),("我的血氧现在有多少啊",1),("可不可以帮我看一下心跳",1),
])
def test_speech_page_order(phrase,action):
    r=command(phrase)
    assert r and r.action==action and not r.operation

@pytest.mark.parametrize("line,operation,slot",[
    ("能帮我把1号设备连上吗？","connect",1),("你可以帮我断开二号的蓝牙吗？","disconnect",2),
    ("麻烦联一下第二台手环。","connect",2),("1号。先给我断一下吧","disconnect",1),
    ("猫喵同学，帮我连上2号","connect",2),("二号的新绿帮我读一下","hr",2),
    ("读一下一号的心绿","hr",1),("给我报一下二号手环的血阳","oxygen",2),
])
def test_numbered_asr_variants(line,operation,slot):
    r=command(line)
    assert r and (r.operation,r.slot)==(operation,slot)

@pytest.mark.parametrize("text",["先帮我断开设备尔","把设备尔的连接断开","单开设北尔","3开一号设备的蓝牙","麻烦联系下二号手环","一号手环帮忙联系下"])
def test_unclear_no_gap(text):
    req=command(text)
    assert req and not req.operation and not req.slot and "听清" in req.reply

@pytest.mark.parametrize("text",["新绿是什么意思","春天的新绿","我想读一下心律失常的资料","帮我查一下新绿","一号线周围的新绿","请告诉我二号的心律是否正常","读一下血氧的正常范围","麻烦提醒我把手环断开"])
def test_no_unscoped_normalization(text):
    assert command(text) is None


@pytest.mark.parametrize("phrase",["先报一号的心率再报二号的血氧","查一号心跳在查二号血氧","报一号的心率，然后读二号的血氧"])
def test_sequential_metrics(phrase):
    assert command(phrase).items==((1,"hr"),(2,"oxygen"))

@pytest.mark.parametrize("phrase",["二号手环的薛氧是多少","二号穴氧饱和度有多少","2号的血养帮我读一下"])
def test_spoken_oxygen_confusions(phrase):
    r=command(phrase)
    assert (r.slot,r.operation)==(2,"oxygen")

@pytest.mark.parametrize("phrase",["以后那台帮我断掉","二号帮我联系一下","一号帮我联系下","我想把二号设备端掉","以后设备帮我断开"])
def test_incomplete_spoken_action(phrase):
    r=command(phrase)
    assert r and not r.slot and not r.operation and "听清" in r.reply

@pytest.mark.parametrize("text,operation,slot",[
    ("一号那台麻烦再给我连一下","connect",1),("设备二请你先帮我断开","disconnect",2),
    ("连接到二号设备","connect",2),("断开跟一号设备的蓝牙连接","disconnect",1),
    ("把与第二台手环的连接断开","disconnect",2),("帮我断开和设备一的连接","disconnect",1),
])
def test_radio_relation(text,operation,slot):
    r=command(text)
    assert (r.operation,r.slot)==(operation,slot)

@pytest.mark.parametrize("text",["连接一号和二号","把与二号连上","连接到两个设备","断开到一号","跟二号设备断开","断开跟一号的联系"])
def test_radio_relation_ambiguous(text):
    r=command(text)
    assert not r or r.operation not in ("connect","disconnect")

def test_action_has_no_session_data():
    from app.box_nodes import Nodes,resolve
    from dataclasses import FrozenInstanceError
    raw=command("把一号先断开吧")
    with pytest.raises(FrozenInstanceError):
        raw.voice=object()
    for token in (81,482):
        cache=Nodes()
        assert cache.accept(SID,wire(first=(token,*A[1:])))
        voice=object()
        meta={}
        result=resolve(raw,cache,SID,lambda:(None,voice),meta)
        assert result is not raw and result.voice is voice
        assert meta=={"node_op":2,"node_token":token}
        assert command("断开一号").voice is None

@pytest.mark.parametrize("line",["讲一个精彩的故事","我有一只小狗","我需要一台电脑","给我推荐一个应用"])
def test_counter_is_not_device_hint(line,monkeypatch):
    from app import box_actions
    def no_probe(*args):
        pytest.fail("ordinary counter reached device grammar")
    monkeypatch.setattr(box_actions,"_specific",no_probe)
    assert command(line) is None
