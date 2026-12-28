import asyncio
from types import SimpleNamespace as NS
import pytest
from app import pipeline
from app.pipeline import StreamingPipeline, TimingRecord
from app.router import LIGHTWEIGHT
from app.caption_protocol import CAPTION_MARKER
from app.tts import TTSError, wrap_pcm_as_wav

FIRST, SECOND = "小猫醒来了。", "它跑到门口。"
def wave(i):
    return wrap_pcm_as_wav(int(i).to_bytes(2,'little')*1920,16000)

class Online:
    active_engine = "edge"
    def __init__(self, plans):
        self.plans = {s:list(p) for s,p in plans.items()}
        self.calls = []
    async def open_preconnect(self):
        return self
    async def close(self):
        pass
    async def stream_synthesize(self, text):
        self.calls.append(text)
        mode = self.plans[text].pop(0)
        if mode=='silent':
            yield wave(0)
            return
        if mode=='cancel':
            raise asyncio.CancelledError
        if mode!='disconnect':
            yield wave(1333 if text==FIRST else 2444)
        if mode!='ok':
            raise TTSError('incomplete Edge turn')

async def run(online, out, private=True):
    router = NS(normalize_asr=lambda t:t, classify_followup=lambda _:None, route=lambda *_:LIGHTWEIGHT)
    model = NS(name='synthetic',stream_chat=lambda t:iter(online.plans))
    pipe = StreamingPipeline(None, model, online, None, router=router,
                             tts_workers=2, queue_capacity=4, sentence_gap_ms=0)
    timing=TimingRecord()
    timing.private_input=timing.captions_enabled=private
    async for frame in pipe.run_text('测试', timing):
        if not frame.startswith(CAPTION_MARKER):
            out.append(int.from_bytes(frame[48:50],'little'))
    return timing

@pytest.mark.parametrize('whole',[True,False])
def test_unheard_recovery(whole):
    first=['disconnect']*2+['ok'] if whole else ['ok']
    voice=Online({FIRST:first,SECOND:['disconnect']*2+['ok']})
    out=[]
    timing=asyncio.run(run(voice,out))
    assert len(out)==2 and 0 < out[0] < out[1]
    assert timing['sentence_count']==2
    assert voice.calls.count(FIRST)==(3 if whole else 1) and voice.calls.count(SECOND)==3
    assert all(not p for p in voice.plans.values())
@pytest.mark.parametrize("modes",[
    ['partial'],['disconnect','partial'],['silent','partial']])
def test_no_repeat_after_any_frame(modes):
    voice=Online({FIRST:modes})
    out=[]
    with pytest.raises(RuntimeError,match='caption_delivery_incomplete'):
        asyncio.run(run(voice,out))
    assert len(out)==1 and len(voice.calls)==len(modes)

@pytest.mark.parametrize('plan',[['ok'],['disconnect','ok'],['silent','ok']])
def test_keep_online_speech(plan):
    voice=Online({FIRST:plan})
    out=[]
    asyncio.run(run(voice,out))
    assert len(out)==1 and len(voice.calls)==len(plan)

def test_cancel_does_not_recover():
    voice=Online({FIRST:['cancel']})
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run(voice,[]))
    assert len(voice.calls)==1
@pytest.mark.parametrize('count',[3,4,5,6])
def test_last_attempt_or_exhausted(count):
    voice=Online({FIRST:['disconnect']*count+['ok']})
    out=[]
    if count==6:
        with pytest.raises(RuntimeError, match='caption_delivery_incomplete'):
            asyncio.run(run(voice,out))
        assert not out
    else:
        asyncio.run(run(voice,out))
        assert len(out)==1
    assert len(voice.calls)==min(count+1,6)

@pytest.mark.parametrize('mode',['stall','tie','partial','cancel','quiet'])
def test_racing_unheard_retries(monkeypatch,mode):
    monkeypatch.setattr(pipeline,'_EDGE_RETRY_STAGGER',0.015)
    async def case():
        joined=asyncio.Event()
        closed=set()
        class Race(Online):
            async def stream_synthesize(self,text):
                self.calls.append(text)
                n=len(self.calls)
                try:
                    if n==1:
                        raise TTSError('incomplete Edge turn')
                    if n==2:
                        if mode=='quiet':
                            yield wave(0)
                        if mode=='tie':
                            await joined.wait()
                        else:
                            await asyncio.Event().wait()
                    if n==3:
                        joined.set()
                        if mode=='cancel':
                            await asyncio.Event().wait()
                    yield wave(1234)
                    if mode=='partial':
                        raise TTSError('incomplete Edge turn')
                    yield wave(2444)
                finally:
                    closed.add(n)
        voice=Race({FIRST:[]})
        out=[]
        task=asyncio.create_task(run(voice,out))
        await asyncio.wait_for(joined.wait(),1)
        if mode=='cancel':
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not out
        elif mode=='partial':
            with pytest.raises(RuntimeError, match='caption_delivery_incomplete'):
                await task
            assert len(out)==1
        else:
            await task
            assert len(out)==2 and out[1]>out[0]>0
        assert len(voice.calls)==3 and closed=={1,2,3}
    asyncio.run(asyncio.wait_for(case(),timeout=2))

@pytest.mark.parametrize('mode',['recover','partial','exhaust'])
def test_owned_strict_edge_sockets(monkeypatch,mode):
    import miniaudio
    from app.tts import EdgeTTS, TTSEngine
    from test_edge_reply_packets import _Socket, _pre, ACTIVE, _collect

    monkeypatch.setattr(miniaudio,'decode',lambda *a,**k:NS(samples=ACTIVE))
    original=_Socket.__aiter__
    async def packets(self):
        if self.mode=='drop':
            yield self._text('turn.start')
            return
        async for message in original(self):
            yield message
    monkeypatch.setattr(_Socket,'__aiter__',packets)
    sockets=[]
    voice=EdgeTTS("zh-CN-XiaoxiaoNeural","+0%","+0Hz")
    async def fresh(*a,**k):
        state='drop'
        if len(sockets)==2 and mode!='exhaust':
            state='complete' if mode=='recover' else 'eof'
        sock=_pre(state)
        sockets.append(sock)
        return sock
    monkeypatch.setattr(voice,'open_preconnect',fresh)
    async def exercise():
        if mode=='recover':
            frames, timing=await _collect(TTSEngine(voice))
            assert len(frames)==1 and timing['sentence_count']==1
        else:
            with pytest.raises(RuntimeError,match='caption_delivery_incomplete'):
                await _collect(TTSEngine(voice))
    asyncio.run(exercise())
    assert len(sockets)==(6 if mode=='exhaust' else 3)
    assert all(s.quiescent and s._ws.sent==1 for s in sockets)
    assert len({s._ws.rid for s in sockets})==len(sockets)

@pytest.mark.parametrize('sep', ['','\n','\r\n'])
def test_list_headers_and_numbered_contents(sep):
    from app.splitter import CaptionSentenceBuffer
    text=sep.join(['先准备画纸。','材料：纸和彩笔。','做法：','1. 画一个圆。','2.画几片花瓣。','3. 涂上颜色。'])
    for chunks in ([text],list(text)):
        buf=CaptionSentenceBuffer()
        parts=[p for chunk in chunks for p in buf.feed_events(chunk)]+list(buf.flush_events())
        spoken=[p.tts_text for p in parts if p.tts_text]
        assert ''.join(p.raw_text for p in parts)==text
        assert all(p.raw_text==text[p.raw_start:p.raw_end] for p in parts)
        assert ''.join(spoken).count('做法')==1
        for n,body in enumerate(['画一个圆','画几片花瓣','涂上颜色'],1):
            assert sum(str(n) in s and body in s for s in spoken)==1
        assert spoken[0]=='先准备画纸。'
        assert any('做法' in t and '画一个圆' in t for t in spoken)

def test_numbered_opening_and_decimal():
    from app.splitter import CaptionSentenceBuffer
    b=CaptionSentenceBuffer()
    text="1.画线。2.\n量出1.5厘米。温度是18.5度。"
    parts=[*b.feed_events(text),*b.flush_events()]
    assert [p.tts_text for p in parts if p.tts_text]==['1、画线。','2、量出1.5厘米。','温度是18.5度。']
    assert ''.join(p.raw_text for p in parts)==text

@pytest.mark.parametrize('first_ok',[True,False])
def test_stop_in_order_if_step_fails(first_ok):
    plan={FIRST:['ok'] if first_ok else ['disconnect']*6,SECOND:['disconnect']*6,'第三句。':['ok']}
    out=[]
    with pytest.raises(RuntimeError,match='caption_delivery_incomplete'):
        asyncio.run(asyncio.wait_for(run(Online(plan),out),timeout=3))
    assert len(out)==int(first_ok)

def test_retry_time_cap(monkeypatch):
    monkeypatch.setattr(pipeline,'_EDGE_RETRY_WINDOW',0.0)
    voice=Online({FIRST:['disconnect']*6})
    out=[]
    with pytest.raises(RuntimeError,match='caption_delivery_incomplete'):
        asyncio.run(run(voice,out))
    assert not out and len(voice.calls)==1
