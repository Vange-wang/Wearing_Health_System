"""Real V2 framing with generated audio, no hardware or personal data."""
import asyncio
import json
import pytest
from app.health import HealthDataStore
from test_long_response import service, query, SID

GROUPS = {
    1: '打开检测设备 查看检测设备 看看检测设备连上没有 看看检测设备 查看蓝牙设备 看看手环连上没有 查看手环状态 查看设备状态 手环连上了吗 我的手环还有多少电 蓝牙连上了没有 帮我查一下血氧仪的电量 心率多少 我的血氧饱和度是多少 把心率和血氧读给我听 读一下检测数据 现在我的心跳是多少 我的心率和血氧分别是多少 血氧和心率呢',
    2: '打开无线网络 看看无线网络 打开wifi 连接wifi 打开网络设置 我要连网 设置无线网络 打开Wi-Fi 帮我连一下无线网 我要联网 换个无线网络 重新连接无线网 怎么连接wifi',
    3: '查找检测设备 查找设备 搜索手环 查找蓝牙设备 重新查找手环 麻烦你帮我找一下手环 扫描附近的蓝牙设备 再搜一下血氧仪 帮我找找检测设备',
    4: '打开帮助 使用帮助 怎么用这个设备 打开使用帮助 这个设备怎么用 你能做什么 怎么使用这个盒子',
    5: '返回主页 回到主页 返回首页 返回主界面 回到首页 回到主页面 帮我回到主屏幕',
}
@pytest.mark.parametrize("expected,text", [(k,s) for k,v in GROUPS.items() for s in v.split()])
def test_controls(expected,text):
    from app.box_actions import command
    assert command(text+'。').action==expected

@pytest.mark.parametrize("text",[
    '不要打开无线网络','他刚才说打开检测设备','换网络并打开帮助','你能告诉我查找设备是什么意思吗',
    '返回主页并连接WiFi','关闭蓝牙','告诉我密码','查找设备了吗','“打开帮助”','请翻译打开帮助',
    '我不想回到首页','怎么设置路由器','回到首页的快捷键','打开网络设置\n算了','打开wifi密码是123',
    '打开网页','查找设备在哪里下载','退出','再来一次','心率多少算正常','我的血氧很低怎么办',
    '帮我搜索手环价格','搜索手环推荐','打开帮助文档','帮我找手机','打开无线网络，然后转账',
    '给我讲一个故事','我的心率是多少年前发现的','帮我看看爷爷的心率','我喜欢用手环',
    '打开'*100+'帮助','你能做什么菜','返回主页吗','查查正常血氧是多少','不\n要连接wifi',None])
def test_no_control(text):
    from app.box_actions import command
    assert command(text) is None

def add(store,idx=1,age=0,**fields):
    store.update(**dict(dict(hr=72,spo2=98,quality=.94,flags=3),**fields),
                 seq=idx,source_epoch='e'*32+':1',source_index=idx,source_age_ms=age)

@pytest.mark.parametrize("age,fields,expected",[
    (60000,{},(72,98)),(60001,{},(None,None)),(310000,{},(None,None)),
    (0,dict(flags=7),(None,None)),(0,dict(quality=.49),(None,None)),
    (0,dict(flags=2,hr=None),(None,98)),(0,dict(flags=1,spo2=None),(72,None)),
    (0,dict(hr=0),(None,None)),(0,dict(spo2=101),(None,None)),
])
def test_only_current_frame(age,fields,expected):
    store=HealthDataStore(monotonic=lambda:100.)
    add(store)
    assert store.voice_readings()==(72,98)
    add(store,2,age,**fields)
    assert store.voice_readings()==expected

def test_snapshot_source_and_lock():
    now=[1.]
    store=HealthDataStore(monotonic=lambda:now[0],data_stale_seconds=5)
    store.update(75,99,seq=1)
    assert store.voice_readings()==(None,None)
    add(store,2)
    with store._lock:
        assert store.voice_readings()==(None,None)
    now[0]+=6
    assert store.voice_readings()==(None,None)

@pytest.mark.parametrize("text,action,needle,local",[
    ('请帮我看看手环连上没有？',1,'检测设备',False),('请，帮我连接 Wi Fi！',2,'密码',False),
    ('重新查找\n手环。',3,'手环',False),('怎么用这个设备',4,'帮助',False),
    ('回到首页',5,'主页',False),('心率多少',1,'72',True),('血氧多少',1,'98',True),
    ('帮我读一下心率和血氧',1,'98',True),('我的血氧多少',1,'屏幕',False),
])
def test_wire(tmp_path,text,action,needle,local):
    async def run():
        svc,sdk=service(tmp_path,True)
        store=HealthDataStore()
        add(store)
        voice=type(svc.tts)()
        svc.box_data=lambda:(store,voice if local else None)
        async def asr(_):return text
        svc.recognize=asr
        try:
            frames=await query(svc)
            assert frames[0][0]==b'M' and frames[-1][0]==b'D'
            assert json.loads(frames[0][1])==dict(session=SID,turn=1,revision=1,last_segment=0,box_action=action)
            assert sum(k==b'M' for k,_ in frames)==1 and not sdk.calls
            t=svc.store.turn
            reply=t.draft[1]
            assert needle in reply and t.memory_action==(1,None)
            assert reply==''.join(p[16:].decode() for k,p in frames if k==b'F' and p[4:8]==b'\xff'*4)
            assert reply==''.join((voice if local else svc.tts).pieces)
            if local:
                assert not svc.tts.pieces
                assert ('98' in reply)==('血氧' in text) and ('72' in reply)==('心率' in text)
            else:assert '98' not in reply and '72' not in reply
            svc.store.event(SID,1,1,1,'play_started',generation=7)
            q=t.expected_tx_bytes
            tx=dict(epoch=1,accepted_bytes=q,completed_bytes=q,write_count=2,fence_seq=1,complete_seq=7,descriptor_count=6,descriptor_mask=63,unknown_partial=False,events_lost=0,cancelled=False,session=SID,turn=1,revision=1,generation=7)
            svc.store.event(SID,1,1,2,'play_finished',frames=t.frame_count,completion='tx_dma_completed',tx=tx)
            assert t.delivered and not svc.store.history.snapshot()
        finally:await svc.close()
    asyncio.run(run())


@pytest.mark.parametrize('text', ['看看手环，连上没有。','设备状态怎么样？','测量结果怎么样？',
    '帮我读一下，心率和血氧。','请查一一下手环状态','我的心率怎么样','听一下测量结果','看看两台检测件',
    '一号设备的心率是多少','2号手环连上了吗','第二台的血氧是多少','查看设备一的电量','两个手环都连上了吗'])
def test_pauses_and_nodes(text):
    from app.box_actions import command
    op=command(text)
    assert op and op.action==1
    if any(v in text for v in ('一号','2号','两','第二','设备一')):
        assert op.metrics==0

def test_reading_unavailable_partial():
    from app.box_actions import command,guidance
    both=command('我的心率和血氧是多少')
    store=HealthDataStore()
    local=object()
    assert guidance(both,lambda:(store,local))[1] is None
    add(store,flags=1,spo2=None)
    text,voice=guidance(both,lambda:(store,local))
    assert voice is local and '72' in text and '血氧暂无新读数' in text
    text,voice=guidance(command('血氧多少'),lambda:(store,local))
    assert voice is None and '72' not in text and '没有' in text

def test_doubled_syllable():
    from app.router import Router,HERMES
    router=Router(['查一下'],[])
    sentence='请查一一下，附近的公交线路。'
    assert router.route(router.normalize_asr(sentence))==HERMES
    for literal in ('书名叫查一一下','一一对应','我的名字叫一一','他让我查一一下'):
        assert router.normalize_asr(literal)==literal

def test_cancelled_and_corrected():
    from app.box_actions import command
    for text in ('打开帮助，算了','帮我看看设备，不用了','不要打开，网络设置','别，帮我，查找设备',
                 '一号设备和二号设备的心率相差多少算正常','我朋友说，返回主页','连接无线网，密码是某某'):
        assert command(text) is None

@pytest.mark.parametrize("text",[
    "我现在连了什么 wifi","我现在连的是什么Wi-Fi？","我连的是哪个无线网","当前连接的无线网络叫什么名字",
    "你现在连接的是哪个网络","现在连的wifi叫什么","连的是哪一个wifi","我们现在用的什么网络",
    "我用的是哪个无线网络","盒子现在连了哪个WiFi","喵喵同学你连接了什么网络","帮我看看现在连的是哪个无线网",
    "现在的 wifi 名称是什么","当前网络名称","我现在连接的 WiFi 名字是什么","无线网叫什么名字",
    "你用的是什么无线网络","我连了哪个网","现在连接的 WiFi 是什么","当前连的是什么网",
    "我现在连的是啥wifi","现在用的哪个无线网络","当前连接的是哪个Wi-Fi","现在连接的网络名字叫什么",
])
def test_current_wifi_name(text):
    from app.box_actions import command
    req=command(text)
    assert req and req.action==2 and '已连接' in req.reply and '屏幕' in req.reply
    assert not req.metrics and not req.operation and not req.slot

@pytest.mark.parametrize("text",[
    "我的手机连的是哪个无线网","电脑现在用的什么wifi","我现在连的是什么wifi密码","帮我查一下无线网的密码",
    "什么是wifi","什么是无线网络","什么网络好","哪个wifi好用","附近有什么wifi","怎么知道别人连了什么wifi",
    "她说我现在连了什么wifi","我以前连的什么wifi","我以后应该连哪个wifi","我现在连了什么wifi然后切换网络",
    "不要打开无线网络","取消连接wifi","断开现在连接的网络","你能把一号断开吗然后连接二号",
    "你能把二号断开了吗","你能把设备一断开吗是什么意思","你能把二号和一号都断开吗",
    "你能把一号不要连上吗","你能把一号的蓝牙打开吗","你能连接一号设备吗","你能把手机断开吗"
])
def test_network_and_polite_boundary(text):
    from app.box_actions import command
    r=command(text)
    assert not r or (r.action!=2 and r.operation not in ("connect","disconnect"))

@pytest.mark.parametrize("text,slot,op",[
    ("你能把二号断开吗",2,"disconnect"),("你可以把第一台手环连上吗？",1,"connect"),
    ("你能把1号的蓝牙断开吗",1,"disconnect"),("你能把第二台手环重新连上吗",2,"connect")
])
def test_addressed_request(text,slot,op):
    from app.box_actions import command
    r=command(text)
    assert r and (r.slot,r.operation)==(slot,op)

def test_wifi_uses_first_metadata(tmp_path):
    test_wire(tmp_path,"我现在连了什么 wifi",2,"已连接",False)

@pytest.mark.parametrize("text,op",[
    ("读一一下一号的心率","hr"),("一号的心率现在是多少","hr"),
    ("请先连一一下一号手环","connect"),("一号手环现在帮我连一一下","connect"),
])
def test_short_hesitation(text,op):
    from app.box_actions import command
    r=command(text)
    assert r and r.slot==1 and r.operation==op

@pytest.mark.parametrize("text",[
    "以后那台帮我断掉","以后给我连上吧","以后给我再读一遍","以后那台麻烦你再连上吧",
    "别帮我连一一下一号","一号手环现在不要连一一下","请先连一一一下一号手环",
    "先连一下一号然后断开二号","你能把一号断开了吗","他说你能把二号断开吗"
])
def test_hesitation_and_time_no_action(text):
    from app.box_actions import command
    r=command(text)
    if text=="你能把一号断开了吗":
        assert r and r.operation=="state" and r.slot==1
    else:
        assert not r or not r.operation

@pytest.mark.parametrize("text,op",[
    ("现在请把一号设备连接上","connect"),("先请你帮我断开二号","disconnect"),
    ("马上麻烦你连一下二号手环","connect"),("这会儿请断开一号那台","disconnect"),
    ("现在请不要断开二号",None),("现在请你别连接一号",None),
    ("以后请断开一号",None),("刚才他说现在请断开一号",None),
    ("现在请把一号和二号都连接上",None),("现在请把第一台设备断开然后重新连接",None),
])
def test_time_before_politeness(text,op):
    from app.box_actions import command
    r=command(text)
    if op:
        assert r and r.operation==op
    else:
        assert not r or r.operation not in ('connect','disconnect','end_listening')
