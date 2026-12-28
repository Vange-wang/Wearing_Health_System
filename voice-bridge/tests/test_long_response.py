"""V2 synthetic stream through the real selector, speech queue and frame protocol."""
import asyncio
import hashlib
import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi import FastAPI
from app.asr import SherpaOnnxASR
from app.device_auth import install_device_auth
from app.llm import ConversationHistory
from app.mimo_llm import DeepSeekVoiceLLM, _PinnedClient
from app.tts import wrap_pcm_as_wav
from app.voice_turn import Turn, TurnStore, Limits
from app.voice_v2 import make_router, packet
from app.voice_v2_service import VoiceV2Service

SID='a'*32
STORY='小熊推开了木门。'+'山谷里有一条小河，小熊顺着河水向前走去。'*85+'终于它找到了家，安心地睡着了。'


class Provider:
    def __init__(self,cut=False):
        self.chat=NS(completions=self)
        self.cut=cut
        self.calls=[]
        self.closed=False
        self.done=False

    def create(self,**opts):
        self.calls.append(opts)
        return self

    def close(self):
        self.closed=True

    def __iter__(self):
        cap=511 if self.cut else self.calls[-1]['max_tokens']
        for pos in range(0,min(len(STORY),cap),6):
            yield NS(model='deepseek-chat',choices=[NS(delta=NS(content=STORY[:cap][pos:pos+6]),finish_reason=None)])
        self.done=True
        yield NS(model='deepseek-chat',choices=[NS(delta=NS(content=''),finish_reason='length' if cap<len(STORY) else 'stop')])


def service(tmp_path,check,cut=False):
    model=object.__new__(DeepSeekVoiceLLM)
    model.user_profile_path=tmp_path/'synthetic.md'
    model.user_profile_path.write_text('无',encoding='utf8')
    model.memory=None
    model._health_context_provider=None
    model.conversation_history=ConversationHistory()
    model.model='deepseek-chat'
    model.allowed_response_models={model.model}
    sdk=Provider(cut)
    model.client=_PinnedClient(sdk,model.model)
    class Voice:
        def __init__(self):
            self.pieces=[]
        async def synthesize(self,text):
            if not self.pieces:self.early=not sdk.done
            self.pieces.append(text)
            return wrap_pcm_as_wav(b'\1\0'*1600,16000)
    svc=VoiceV2Service(object.__new__(SherpaOnnxASR),model,Voice(),web_search=check)
    async def recognize(pcm):return '给我讲一个稍微长一点的睡前故事'
    svc.recognize=recognize
    svc.store.reset_session(SID,svc.store.session_challenge())
    return svc,sdk


async def query(svc):
    api=FastAPI()
    install_device_auth(api,token='test',mode='required')
    api.include_router(make_router(lambda:svc))
    pcm=b'\1\0'*160
    body=packet(b'P',pcm)+packet(b'E',json.dumps(dict(samples=160,reason='soft_endpoint',sha256=hashlib.sha256(pcm).hexdigest())).encode())
    hdr={'x-device-token':'test','x-voice-session':SID,'x-voice-turn':'1','x-voice-revision':'1','x-voice-segment':'0','x-voice-sample-start':'0'}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),base_url='http://test') as c:
        r=await c.post('/api/v2/voice/stream',headers=hdr,content=body)
        r.raise_for_status()
    out=[]
    i=0
    while i<len(r.content):
        size=int.from_bytes(r.content[i+1:i+5],'big')
        out.append((r.content[i:i+1],r.content[i+5:i+5+size]))
        i+=5+size
    return out


@pytest.mark.parametrize('check',[False,True])
def test_story_end_to_end(tmp_path,check):
    async def run():
        svc,sdk=service(tmp_path,check)
        try:
            frames=await asyncio.wait_for(query(svc),10)
            assert len(sdk.calls)==1
            opts=sdk.calls[0]
            assert frames[-1][0]==b'D',(frames[-1],opts['max_tokens'])
            assert svc.tts.early and sdk.closed
            assert '故事' in opts['messages'][0]['content'] and '回答以 1~2 句为主' not in opts['messages'][0]['content']
            assert '安心地睡着了' in ''.join(svc.tts.pieces)
            captions=''.join(p[16:].decode() for k,p in frames if k==b'F' and p[4:8]==b'\xff'*4)
            assert captions==STORY
            t=svc.store.turn
            assert t.generated and t.draft[1]==STORY and not svc.store.history.snapshot()
            svc.store.event(SID,1,1,1,'play_started',generation=7)
            q=t.expected_tx_bytes
            tx=dict(epoch=1,accepted_bytes=q,completed_bytes=q,write_count=2,fence_seq=1,complete_seq=7,descriptor_count=6,descriptor_mask=63,unknown_partial=False,events_lost=0,cancelled=False,session=SID,turn=1,revision=1,generation=7)
            svc.store.event(SID,1,1,2,'play_finished',frames=t.frame_count,completion='tx_dma_completed',tx=tx)
            assert svc.store.history.snapshot()[-1]['content']==STORY
        finally:await svc.close()
    asyncio.run(run())


def test_incomplete_is_not_delivery(tmp_path):
    async def run():
        svc,sdk=service(tmp_path,True,True)
        try:
            frames=await query(svc)
            assert frames[-1][0]==b'X' and not svc.store.history.snapshot()
            assert not svc.store.turn.generated and sdk.closed
        finally:await svc.close()
    asyncio.run(run())


def test_output_progress_keeps_turn_alive(tmp_path):
    async def run():
        svc,_=service(tmp_path,False)
        svc.store.limits=Limits(ttl=1)
        async def slow(text,turn,revision):
            for i in range(4):
                await asyncio.sleep(.34)
                frame=wrap_pcm_as_wav(b'\1\0'*1600,16000)
                yield len(frame).to_bytes(4,'big')+frame
            turn.draft=(text,'结束')
        svc.answer=slow
        try:
            result=await asyncio.wait_for(query(svc),3)
            assert result[-1][0]==b'D' and svc.store.turn.active
            await asyncio.sleep(1.1)
            assert svc.store.turn.failure=='expired'
        finally:await svc.close()
    asyncio.run(run())


def test_playback_budget_is_bounded_and_revision_safe():
    async def run():
        s=TurnStore(ConversationHistory())
        t=Turn(SID,1)
        s.turn=t
        now=asyncio.get_running_loop().time()
        t.first_pcm_at=now-130
        t.last_pcm_at=now-125
        t.expected_tx_bytes=64000*210
        t.generated=True
        s._expire_idle(t,1)
        assert t.active and 198<t.timer.when()-now<202
        t.timer.cancel()
        t.expected_tx_bytes=64000*2500
        s._expire_idle(t,1)
        assert t.timer.when()<=now+1670.1
        s.advance(t,2)
        assert t.first_pcm_at is None and t.last_pcm_at is None
        s._expire_idle(t,1)
        assert t.active
        t.timer.cancel()
        s._expire_idle(t,2)
        assert not t.active and t.failure=='expired'
        await s.close()
    asyncio.run(run())


def test_tool_and_legacy_budgets_are_separate(tmp_path):
    svc,sdk=service(tmp_path,True)
    model=svc.model
    prompt=model._get_messages('你好')
    assert '回答以 1~2 句为主' in prompt[0]['content']
    model._stream_messages('你好',prompt).close()
    assert sdk.calls[-1]['max_tokens']==512
    model.spoken_answer=True
    model._stream_messages('抽词',prompt,search_tool={'function':{'name':'test'}},require_search=True).close()
    assert sdk.calls[-1]['max_tokens']==512
    model._stream_messages('资料',[{'content':'GROUND_V2 test'}]).close()
    assert sdk.calls[-1]['max_tokens']==1280
    model._stream_messages('继续讲',prompt).close()
    assert sdk.calls[-1]['max_tokens']==4096
    asyncio.run(svc.close())


