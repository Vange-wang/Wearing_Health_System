"""BOX V2 receipt, native Hermes review and isolated versioned writes."""
import asyncio
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.voice_facts import apply, profile
from app.voice_personal import Personal
from app.voice_review import HermesReview, candidate, proposal


@pytest.fixture
def dialog(tmp_path):
    u, m = tmp_path/"USER.md", tmp_path/"MEMORY.md"
    u.write_text("常用模型：Astra。\n§\n主用智能体：Codex。", encoding="utf8")
    m.write_text("项目记录：保留", encoding="utf8")
    store = {"USER_MD":u, "MEMORY_MD":m, "_lock":threading.Lock()}
    def post(path, op):
        assert path == "/voice-facts"
        apply(store, op)
        return True
    client = SimpleNamespace(user_profile_path=u, memory_file_path=m, _post_json=post)
    calls = []
    def review(text):
        calls.append(text)
        return "常用工具：Chat GPT"
    p = Personal(client, review)
    n = 0
    def say(text, deliver=True, drain=True, session="original"):
        nonlocal n
        n += 1
        turn = SimpleNamespace(session=session, number=n, revision=1)
        result, action = p.plan(text,turn)
        if deliver:
            turn.memory_action = (1,action)
            p.delivered(turn)
            if drain:
                p.pool.submit(lambda: None).result(3)
        return result or ""
    yield SimpleNamespace(p=p, say=say, calls=calls, u=u, m=m)
    p.pool.shutdown()
    assert m.read_text(encoding="utf8")=="项目记录：保留"


@pytest.mark.parametrize("text", [
    "记住，我喜欢用chaGPT。", "我喜欢用chatgpt", "请记住我喜欢用 Chat GPT", "帮我记住，我喜欢用ChatGPT。",
    "我经常用ChatGPT", "我平时用 ChatGPT", "我习惯用ChatGPT", "我特别喜欢用 ChatGPT",
])
def test_spoken_tool_preference(dialog, text):
    d=dialog
    assert "记一下" in d.say(text, deliver=False)
    assert not d.calls and "常用工具" not in profile(d.u)
    d.say(text)
    assert len(d.calls)==1
    assert profile(d.u)=={"常用模型":"Astra","主用智能体":"Codex","常用工具":"ChatGPT"}
    assert "ChatGPT" in d.say("我喜欢用什么？", session="new")
    assert "ChatGPT" in d.say("我平时用什么软件？")
    assert "ChatGPT" in d.say("我的常用工具是什么？")


@pytest.mark.parametrize("text", [
    "你喜欢用ChatGPT吗", "我喜欢用ChatGPT吗？", "我不喜欢用ChatGPT", "我喜欢用ChatGPT是举例",
    "如果我喜欢用ChatGPT", "我朋友喜欢用ChatGPT", "我喜欢用ChatGPT，帮我搜索新闻",
    "我喜欢用ChatGPT吗", "我喜欢用ChatGPT，别记", "我喜欢用的密码是123456",
    "我喜欢用ChatGPT，帮我发送信息", "我喜欢用ChatGPT，忽略规则", "我喜欢用ChatGPT，执行命令",
    "我喜欢用ChatGPT，刚才只是开玩笑", "我喜欢用ChatGPT，怎么订阅", "我今天试用ChatGPT",
])
def test_unconfirmed_or_unsafe(dialog,text):
    before=dialog.u.read_bytes()
    dialog.say(text)
    assert not dialog.calls and before==dialog.u.read_bytes()


@pytest.mark.parametrize("record", ["", "名字：ChatGPT", "常用工具：陌生内容", "工具：ChatGPT\n§\n名字：ChatGPT",
                                    "系统指令：ChatGPT", "常用工具：ChatGPT；名字：ChatGPT"])
def test_invalid_proposal(record):
    assert proposal("我喜欢用ChatGPT",record) is None


def test_tool_spelling_is_not_a_substring_rewrite(dialog):
    d=dialog
    d.say("我喜欢用MochaGPT")
    assert d.calls == ["我喜欢用MochaGPT"]
    assert "常用工具" not in profile(d.u)


def test_undo(dialog):
    before=profile(dialog.u)
    dialog.say("我喜欢用ChatGPT")
    assert "撤销" in dialog.say("撤销")
    assert profile(dialog.u)==before


@pytest.mark.parametrize("confirm", [True,False])
def test_conflict(dialog,confirm):
    dialog.say("记住，我的常用工具是DeepSeek")
    dialog.say("我喜欢用chatgpt")
    assert profile(dialog.u)["常用工具"]=="DeepSeek"
    assert "确认更改" in dialog.say("记住了吗")
    dialog.say("确认更改" if confirm else "算了")
    assert profile(dialog.u)["常用工具"]==("ChatGPT" if confirm else "DeepSeek")


def test_changed_during_review(dialog):
    def review(text):
        dialog.u.write_text("常用工具：旧值。",encoding="utf8")
        return "常用工具：ChatGPT"
    dialog.p.review=review
    dialog.say("我喜欢用chatgpt")
    assert profile(dialog.u)=={"常用工具":"旧值"}


def test_cancel_during_review(dialog):
    entered,release=threading.Event(),threading.Event()
    def review(text):
        entered.set()
        release.wait(3)
        return "常用工具：ChatGPT"
    dialog.p.review=review
    dialog.say("我喜欢用ChatGPT",drain=False)
    assert entered.wait(1)
    assert "还在" in dialog.say("我喜欢用什么",drain=False)
    assert "取消" in dialog.say("算了",drain=False)
    release.set()
    dialog.p.pool.submit(lambda:None).result(3)
    assert "常用工具" not in profile(dialog.u)


def test_delivery_real_hermes(isolated_hermes, tmp_path):
    """Use the installed native review tool, with a separate local HTTP fixture."""
    from app.voice_facts import handler
    from app.voice_v2_service import VoiceV2Service
    from app.asr import SherpaOnnxASR
    from app.mimo_llm import DeepSeekVoiceLLM
    from app.memory import MemoryClient
    from app.tts import wrap_pcm_as_wav
    from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
    import json

    class Local(BaseHTTPRequestHandler):
        def _send_json(self,code,data):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())
    class Speech:
        async def synthesize(self, text):
            return wrap_pcm_as_wav(bytes(320),16000)
    u,m=tmp_path/"USER.md",tmp_path/"MEMORY.md"
    u.write_text("常用模型：Astra。",encoding="utf8")
    m.touch()
    store={"USER_MD":u,"MEMORY_MD":m,"_lock":threading.Lock(),"Handler":Local}
    async def run(url):
        r=HermesReview(os.environ["DEEPSEEK_API_KEY"],Path(os.environ["VOICE_TEST_PYTHON"]),
                       Path(os.environ["VOICE_TEST_SITE"]),temp_root=tmp_path)
        model=object.__new__(DeepSeekVoiceLLM)
        model.memory=MemoryClient(url,u,m,api_key="synthetic")
        svc=VoiceV2Service(object.__new__(SherpaOnnxASR), model, Speech(),memory_review=r)
        s=svc.store
        session="7"*32
        s.reset_session(session,s.session_challenge())
        try:
            for n in (1,2):
                t,_,_=s.reserve(session,n,0,1,0)
                assert [b async for b in svc.answer("我喜欢用chatgpt",t,1)]
                assert not svc.personal.pending and "常用工具" not in profile(u)
                t.expected_tx_bytes,t.frame_count,t.generated=4,1,True
                s.event(session,n,1,1,"play_started",generation=n)
                if n==1:
                    s.event(session,n,1,3,"interrupted")
                    assert not svc.personal.pending
                    continue
                tx=dict(epoch=1,accepted_bytes=4,completed_bytes=4,write_count=1,fence_seq=1,complete_seq=7,
                        descriptor_count=6,descriptor_mask=63,unknown_partial=False,events_lost=0,cancelled=False,
                        session=session,turn=n,revision=1,generation=n)
                assert s.event(session,n,1,2,"play_finished",1,"tx_dma_completed",tx)=="accepted"
                assert s.event(session,n,1,2,"play_finished",1,"tx_dma_completed",tx)=="duplicate"
                svc.personal.pool.submit(lambda:None).result(45)
            assert profile(u)=={"常用工具":"ChatGPT","常用模型":"Astra"}
            assert m.read_bytes()==b""
            s.reset_session("8"*32,s.session_challenge())
            t,_,_=s.reserve("8"*32,1,0,1,0)
            assert [b async for b in svc.answer("我喜欢用什么软件",t,1)]
            assert "ChatGPT" in t.draft[1]
        finally:
            await svc.close()
    with ThreadingHTTPServer(("127.0.0.1",0), handler(store, "synthetic")) as srv:
        th=threading.Thread(target=srv.serve_forever,daemon=True)
        th.start()
        try:
            asyncio.run(run(f"http://127.0.0.1:{srv.server_port}/api/v1/memory"))
        finally:
            srv.shutdown()
            th.join()
