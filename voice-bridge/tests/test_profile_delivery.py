import asyncio
import json
import threading
from types import SimpleNamespace
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import pytest
from app.asr import SherpaOnnxASR
from app.voice_turn import Turn, TurnError
from app.voice_personal import Personal, parse
from app.voice_facts import profile, digest, handler, apply, cleanup
from app.voice_v2_service import VoiceV2Service
from app.mimo_llm import DeepSeekVoiceLLM
from app.memory import MemoryClient
from app.tts import wrap_pcm_as_wav


@pytest.fixture
def store(tmp_path):
    d = tmp_path / "memories"
    d.mkdir()
    u, m = d / "USER.md", d / "MEMORY.md"
    u.write_bytes("最喜欢颜色：蓝色。\r\n§\r\n身高: 175; 爱好: 骑车\r\n§\r\n项目颜色不要改。".encode())
    m.write_text("项目进度：已构建\n§\n项目记录：用户的个人要求\n§\n" + "其他" * 3000, encoding="utf8")
    return {"USER_MD":u, "MEMORY_MD":m, "_lock":threading.Lock()}


@pytest.mark.parametrize("example",["不要记住我的名字是小红", "记住密码是123456", "我喜欢什么颜色",
    "我喜欢的颜色是粉色吗", "我叫你帮我查一下新闻", "假设我叫小红", "比如我的生日是今天",
    "我的名字是什么", "我叫一辆出租车", "不要修改我的模型为苹果", "把文件改成测试", "我不喜欢蓝色"])
def test_not_a_write(example):
    assert not parse(example)


def test_revise_multiple_and_cleanup(store):
    u, m = store["USER_MD"], store["MEMORY_MD"]
    saved = u.read_bytes()
    changes = parse("修改我喜欢的颜色是粉色")
    assert changes == {"喜欢的颜色":"粉色"}
    changes.update(parse("新增主用 agent 为 codex 和 hermes，模型为 astra、deepseek 等"))
    assert changes["主用智能体"] == "Codex、Hermes" and changes["常用模型"] == "Astra、DeepSeek"
    changes.update(parse("我的身高是178厘米"))
    op = dict(version=digest(saved),updates=changes)
    apply(store, op)
    updated = u.read_bytes()
    assert "蓝色" not in updated.decode() and "项目颜色不要改。" in updated.decode()
    assert profile(u) == dict(changes, 爱好="骑车")
    apply(store, op)
    assert u.read_bytes() == updated
    assert next((u.parent.parent / "voice-memory-rollback").glob("USER*.bak")).read_bytes() == saved
    with pytest.raises(ValueError):
        apply(store, dict(version=digest(saved), updates={"身高":"120"}))
    apply(store, dict(version=digest(updated), updates={"身高":None}))
    assert "身高" not in profile(u) and profile(u)["爱好"] == "骑车"
    client = MemoryClient("http://127.0.0.1:1/api/v1/memory",u,m)
    personal = Personal(client)
    def plan(n, text, session="local"):
        turn = Turn(session, n)
        answer, action = personal.plan(text, turn)
        return turn, answer, action
    assert "粉色" in plan(1, "我喜欢什么颜色？")[1]
    assert "Codex、Hermes" in plan(1, "我的主用智能体有哪些")[1]
    assert "Astra、DeepSeek" in plan(1, "我的常用模型是什么")[1]
    t, a, op = plan(1,"删除个人信息外的记忆内容")
    assert "1条" in a and not plan(2,"确认清理")[2]
    t.memory_action = (1,op)
    personal.delivered(t)
    assert not plan(2,"确认清理","other")[2] and not plan(3,"确认清理")[2]
    action = plan(2,"确认清理")[2]
    m.write_bytes(m.read_bytes() + b"!")
    with pytest.raises(ValueError):
        apply(store,action)
    apply(store, {"cleanup":digest(m.read_bytes())})
    assert "项目进度" not in m.read_text(encoding="utf8")
    assert "用户" in m.read_text(encoding="utf8") and m.stat().st_size > 8000


def test_bad_value_capacity(store):
    u = store["USER_MD"]
    for val in ["密码是123", "a\n§\nb", "a；b", "a|b", ""]:
        with pytest.raises(ValueError):
            apply(store, dict(version=digest(u.read_bytes()), updates={"名字":val}))
    u.write_bytes(b"x"*65530)
    with pytest.raises(ValueError):
        apply(store, dict(version=digest(u.read_bytes()), updates={"名字":"小红"}))
    assert u.read_bytes() == b"x"*65530


class Server(BaseHTTPRequestHandler):
    def _auth_ok(self):
        return self.headers.get("Authorization") == "Bearer synthetic"

    def _send_json(self, status, data):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())


def test_confirmed_http_delivery(tmp_path, store):
    async def run(url):
        u, m = store["USER_MD"], store["MEMORY_MD"]
        old = u.read_bytes()
        bad = MemoryClient(url,u,m,api_key="wrong")
        assert not bad._post_json("/voice-facts",{"updates":{"名字":"test"},"version":digest(old)})
        assert u.read_bytes() == old
        class Speech:
            async def synthesize(self, text):
                return wrap_pcm_as_wav(bytes(320),16000)
        model = object.__new__(DeepSeekVoiceLLM)
        model.memory = MemoryClient(url,u,m,api_key="synthetic")
        svc = VoiceV2Service(object.__new__(SherpaOnnxASR),model,Speech(),weather=True,web_search=True)
        s = svc.store
        session = "2"*32
        s.reset_session(session,s.session_challenge())
        for n in (1,2):
            t,_,_ = s.reserve(session,n,0,1,0)
            frames = [b async for b in svc.answer("把我喜欢的颜色从蓝色改成粉色",t,1)]
            assert frames and "我会更新" in t.draft[1] and u.read_bytes() == old
            t.expected_tx_bytes, t.frame_count, t.generated = 4,1,True
            s.event(session,n,1,1,"play_started",generation=1)
            if n == 1:
                s.event(session,n,1,3,"interrupted")
                assert not svc.personal.previous
                continue
            tx = dict(epoch=1,accepted_bytes=4,completed_bytes=4,write_count=1,
                      fence_seq=1,complete_seq=7,descriptor_count=6,descriptor_mask=63,
                      unknown_partial=False,events_lost=0,cancelled=False,
                      session=session,turn=n,revision=1,generation=1)
            def finish(data):
                return s.event(session,n,1,2,"play_finished",1,"tx_dma_completed",data)
            with pytest.raises(TurnError):
                finish(dict(tx,generation=9))
            assert not svc.personal.previous
            assert finish(tx) == "accepted" and finish(tx) == "duplicate"
        await svc.close()
        assert profile(u)["喜欢的颜色"] == "粉色"
        assert "核实" in svc.personal.status
    store.update(Handler=Server,_get_token=lambda:"synthetic")
    with ThreadingHTTPServer(("127.0.0.1",0),handler(store)) as server:
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            asyncio.run(run(f"http://127.0.0.1:{server.server_port}/api/v1/memory"))
        finally:
            server.shutdown()
            thread.join()


def test_archive_preview_and_backup(store):
    u, m = store["USER_MD"], store["MEMORY_MD"]
    original = u.read_bytes(), m.read_bytes()
    personal = Personal(MemoryClient("http://127.0.0.1:1/api/v1/memory",u,m))
    turn = Turn("local", 5)
    assert personal.plan("确认归档全部普通笔记",turn)[1] is None
    reply, op = personal.plan("预览归档全部普通笔记",turn)
    assert "3条" in reply
    turn.memory_action = (1,op)
    personal.delivered(turn)
    assert personal.plan("确认清理",Turn("local",6))[1] is None
    action = personal.plan("确认归档全部普通笔记",Turn("local",6))[1]
    apply(store,action)
    assert not m.read_bytes() and u.read_bytes() == original[0]
    assert next((m.parent.parent / "voice-memory-rollback").glob("MEMORY*.bak")).read_bytes()==original[1]


def test_agent_append_and_status(store):
    u,m = store["USER_MD"],store["MEMORY_MD"]
    p = Personal(MemoryClient("http://127.0.0.1:1/api/v1/memory",u,m))
    t = Turn("local",1)
    _, op = p.plan("新增主用agent为codex和hermes，模型为astra、deepseek等", t)
    apply(store,op)
    _, op2 = p.plan("新增主用agent为测试",t)
    assert op2["updates"]["主用智能体"] == "Codex、Hermes、测试"
    t.memory_action=(1,op2)
    p.delivered(t)
    p.pool.shutdown(wait=True)
    assert "没能" in p.plan("刚才记住了吗",Turn("local",2))[0]
    assert "粉色" == parse("刚才说错了，改成粉色","喜欢的颜色")["喜欢的颜色"]

