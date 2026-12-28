import asyncio
import hashlib
import json
from types import SimpleNamespace
import httpx
import pytest
from fastapi import FastAPI
from app.voice_watch import Window, watch
from app.voice_turn import Turn
from app.voice_v2 import make_router
from app.voice_v2_service import VoiceV2Service
from app.asr import SherpaOnnxASR
from app.mimo_llm import DeepSeekVoiceLLM
from app.llm import ConversationHistory
from app.stream_resources import OwnedSyncStream
from app.tts import wrap_pcm_as_wav


def test_non_observers_and_expiry():
    async def run():
        w=Window()
        t=Turn("private-session",1)
        w.emit(t,1,"asr",text="pre")
        assert not w.queue
        w.poll("a",0,"read")
        w.emit(t,1,"asr",text="synthetic",secret="omitted",pcm=b"sample")
        assert not w.poll("b",0,"read")["events"]
        doc=json.dumps(w.poll("a",0,"read"))
        assert "synthetic" in doc and "omitted" not in doc and "private-session" not in doc
        w.poll("a",0,"close")
        w.emit(t,2,"route")
        assert w.poll("b",0,"read")["events"][0]["rev"]==2
        w.clients["b"]=(0,0)
        w.expire()
        assert not w.queue and not w.clients
    asyncio.run(run())


@pytest.mark.parametrize("addr,host,extra,code",[
 ("10.0.0.4","127.0.0.1:8710",{},403),
 ("127.0.0.1","other.test",{},403),
 ("127.0.0.1","127.0.0.1:8710",{"origin":"http://evil.test"},403),
 ("127.0.0.1","127.0.0.1:8710",{"x-forwarded-for":"127.0.0.1"},403),
 ("127.0.0.1","127.0.0.1:8710",{"x-observer-id":"bad"},400),
 ("127.0.0.1","127.0.0.1:8710",{},200)])
def test_local_gate(monkeypatch,addr,host,extra,code):
    async def run():
        app=FastAPI()
        app.state.device_auth=SimpleNamespace(mode='required')
        calls=[]
        monkeypatch.setattr("app.voice_v2.require_device_token",lambda r:calls.append(True))
        app.include_router(make_router(lambda:object()))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=(addr,9999)),base_url="http://"+host) as c:
            r=await c.post('/api/v2/voice/local-observer',headers={"x-observer-id":"a"*32,"x-observer-cursor":"0","x-observer-mode":"close",**extra})
            assert r.status_code==code
            if code==200: assert calls and r.headers["cache-control"]=="no-store"
    asyncio.run(run())


def test_real_pipeline_and_loop_isolation(monkeypatch):
    class Speech:
        async def synthesize(self,text):return wrap_pcm_as_wav(b"\1\0"*320,16000)
    def respond(self,text):
        return OwnedSyncStream(iter(["收到。"]),SimpleNamespace(close=lambda:None),{},
                lambda:self.conversation_history.remember(text,"收到。"))
    monkeypatch.setattr(DeepSeekVoiceLLM,'stream_chat',respond)
    async def run():
        model=object.__new__(DeepSeekVoiceLLM)
        model.conversation_history=ConversationHistory()
        s=VoiceV2Service(object.__new__(SherpaOnnxASR),model,Speech())
        watch.poll("t",0,"read")
        try:
            store=s.store
            store.session="a"*32
            t,seg,_=store.reserve(store.session,1,0,1,0)
            pcm=b"\1\0"*320
            store.append(t,seg,pcm)
            async def asr(p):return "离线合成测试"
            store.finish(t,seg,"soft_endpoint",320,hashlib.sha256(pcm).hexdigest(),asr)
            msg=await store.merged(t,1,0)
            frames=[f async for f in s.answer(msg,t,1)]
            assert frames
            rows=watch.poll("t",0,"read")["events"]
            stages=[v["stage"] for v in rows]
            assert stages[:4]==["upload","asr_start","asr","route"]
            assert "tts" in stages and "first_text" in stages and "audio" in stages
            assert rows[-1]["stage"]=="generated" and rows[-1]["text"]=="收到。"
            assert not t.delivered and len(set(e["key"] for e in rows))==1
        finally:
            watch.poll("t",0,"close")
            await s.store.close()
    asyncio.run(run())


def test_bounded_batch_tracks_eviction_and_continuation():
    async def run():
        w=Window()
        w.poll("a",0,"read")
        t=Turn("synthetic",1)
        for n in range(551):w.emit(t,1,"tts",sequence=n)
        page=w.poll("a",0,"read")
        assert page["dropped"]==39 and page["cursor"]==51 and len(page["events"])==12
        assert w.poll("b",0,"read")["events"]==[]
        events=[]
        while page["events"]:
            assert len(page["events"])<=12
            events.extend(e["sequence"] for e in page["events"])
            page=w.poll("a",page["cursor"],"read")
            assert not page["dropped"]
        assert events==list(range(39,551))
        w.poll("a",0,"close")
        w.poll("b",0,"close")
    asyncio.run(run())
