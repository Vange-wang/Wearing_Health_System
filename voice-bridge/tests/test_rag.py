"""voice-bridge 长期 RAG 测试（Spec §7，T1~T9）。

T1~T5、T9：mock/单元（无外部依赖）。
T6 使用 scripts/voice_suite.py 运行真实集成。
"""
import io
import json
import math
import struct
import sys
import wave
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(BASE_DIR))
from app.llm import LightweightLLM, LLMBase, load_user_profile  # noqa: E402
from app.rag import BM25Index  # noqa: E402
from app.knowledge import KnowledgeBase  # noqa: E402
from app.router import Router, LIGHTWEIGHT, RAG, HERMES  # noqa: E402
from app.pipeline import StreamingPipeline, decode_frame  # noqa: E402
from app.vad import VADGate  # noqa: E402
from app.asr import ASRBase  # noqa: E402
from app.tts import TTSBase, wrap_pcm_as_wav  # noqa: E402


def make_speech_wav(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(rate * seconds)
        frames = bytearray()
        for i in range(n):
            v = int(20000 * math.sin(2 * math.pi * 440 * i / rate))
            frames += struct.pack("<h", v)
        w.writeframes(bytes(frames))
    return buf.getvalue()


# ---------- T1 · 轻量通道：命中 DeepSeek + 注入 USER.md ----------
def test_t1_lightweight_deepseek_and_user_md(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    profile = tmp_path / "USER.md"
    profile.write_text("最喜欢颜色：蓝色。", encoding="utf-8")
    llm = LightweightLLM("sk-test", "https://api.deepseek.com", "deepseek-chat", profile)
    assert llm.name == "deepseek"
    assert "api.deepseek.com" in str(llm.client.base_url)
    system = llm._system_prompt()
    assert "蓝色" in system  # USER.md 已注入 system prompt
    # load_user_profile 语义
    content, ok = load_user_profile(profile)
    assert ok is True and "蓝色" in content
    assert load_user_profile(tmp_path / "missing.md") == ("", False)


def test_lightweight_health_context_is_injected_only_for_health_questions(tmp_path):
    profile = tmp_path / "USER.md"
    profile.write_text("用户画像", encoding="utf-8")
    llm = LightweightLLM("sk-test", "https://api.deepseek.com", "deepseek-chat", profile)
    calls = []

    def health_context():
        calls.append(True)
        return "当前健康数据（仅可引用以下新鲜实测值）：心率 78（2秒前），血氧 97（3秒前）。"

    try:
        llm.set_health_context_provider(health_context)
        current = llm._system_prompt("帮我看看心率")
        reason = llm._system_prompt("心率为什么突然变快")
        greeting = llm._system_prompt("你好")

        assert "心率 78" in current
        assert "血氧 97" in reason
        assert "心率 78" not in greeting
        assert "血氧 97" not in greeting
        assert "若系统上下文提供“当前健康数据”" not in greeting
        assert "若系统上下文提供“当前健康数据”" in current
        assert len(calls) == 2
    finally:
        llm.close()


def test_lightweight_prompt_for_missing_health_data_forbids_fabrication(tmp_path):
    profile = tmp_path / "USER.md"
    profile.write_text("用户画像", encoding="utf-8")
    llm = LightweightLLM("sk-test", "https://api.deepseek.com", "deepseek-chat", profile)
    try:
        llm.set_health_context_provider(lambda: None)
        prompt = llm._system_prompt("帮我看看心率")

        assert "暂无最新数据" in prompt
        assert "不得猜测或编造数值" in prompt
        assert "正常范围、原因、方法、关系、选购" in prompt
    finally:
        llm.close()


# ---------- T2 · 路由判定：纯闲聊→轻量、技能/工具→慢路径、知识库→RAG ----------
def test_t2_router():
    r = Router(tool_keywords=["查快递", "发邮件", "帮我查"], skill_keywords=["成分分析"])
    assert r.route("你好呀") == LIGHTWEIGHT
    assert r.route("帮我查一下快递") == HERMES
    assert r.route("做个成分分析") == HERMES
    assert r.route("心率正常吗", rag_hit=True) == RAG
    assert r.route("心率正常吗", rag_hit=False) == LIGHTWEIGHT


# ---------- T3 · BM25 检索：查询命中 top-k ----------
def test_t3_bm25_search():
    docs = [
        {"id": "hr", "title": "心率", "text": "正常心率 60 到 100 次每分钟"},
        {"id": "o2", "title": "血氧", "text": "血氧饱和度正常 95% 以上"},
    ]
    idx = BM25Index(docs)
    res = idx.search("心率正常是多少", top_k=1)
    assert res and res[0]["doc"]["id"] == "hr"
    assert res[0]["score"] > 0


# ---------- T4 · RAG 注入：检索结果进 prompt（mock pipeline） ----------
def test_t4_rag_injection(tmp_path):
    import asyncio
    import numpy as np

    captured = {}

    class FakeASR(ASRBase):
        def transcribe(self, wav_path):
            return "心率正常范围是多少？"

    class FakeLLM(LLMBase):
        name = "deepseek"

        def __init__(self):
            self.stats = {"tool_seen": False, "first_chunk_ms": 1, "first_content_ms": 1}

        def chat(self, t):
            return ""

        def stream_chat(self, t):
            captured["text"] = t
            return iter(["六十到一百次。"])

    class FakeTTS(TTSBase):
        name = "piper"

        async def synthesize(self, text):
            return wrap_pcm_as_wav(b"\x00\x00" * 160, 16000)

    kb = KnowledgeBase(tmp_path)
    (tmp_path / "心率.md").write_text("# 心率\n正常心率 60 到 100 次每分钟", encoding="utf-8")
    kb.reload()

    p = StreamingPipeline(
        asr=FakeASR(), llm=FakeLLM(), tts=FakeTTS(),
        vad=VADGate(enabled=False),
        lightweight_llm=FakeLLM(),
        router=Router(tool_keywords=[], skill_keywords=[]),
        rag=kb, rag_top_k=2,
    )
    samples = np.zeros(16000, dtype=np.float32)

    async def run():
        frames = []
        async for f in p.run(samples, Path("dummy.wav")):
            frames.append(f)
        return frames

    frames = asyncio.run(run())
    assert frames
    assert "知识库参考" in captured["text"]       # RAG 结果注入
    assert "60 到 100" in captured["text"]        # 检索内容命中


# ---------- T5 · 轻量通道全链路（mock）→ 帧可解析 + route=lightweight ----------
def test_t5_lightweight_full_chain():
    import asyncio
    import numpy as np

    class FakeASR(ASRBase):
        def transcribe(self, wav_path):
            return "今天天气怎么样？"

    class FakeLLM(LLMBase):
        name = "deepseek"

        def __init__(self):
            self.stats = {"tool_seen": False, "first_chunk_ms": 1, "first_content_ms": 1}

        def chat(self, t):
            return ""

        def stream_chat(self, t):
            return iter(["天气不错。", "适合出门。"])

    class FakeTTS(TTSBase):
        name = "piper"

        async def synthesize(self, text):
            return wrap_pcm_as_wav(b"\x00\x00" * 160, 16000)

    p = StreamingPipeline(
        asr=FakeASR(), llm=FakeLLM(), tts=FakeTTS(),
        vad=VADGate(enabled=False),
        lightweight_llm=FakeLLM(),
        router=Router(tool_keywords=[], skill_keywords=[]),
        rag=None,
    )
    samples = np.zeros(16000, dtype=np.float32)

    async def run():
        frames = []
        async for f in p.run(samples, Path("dummy.wav")):
            frames.append(f)
        return frames

    frames = asyncio.run(run())
    assert p.timing["route"] == LIGHTWEIGHT
    assert p.timing["llm_backend"] == "deepseek"
    assert len(frames) >= 1


# ---------- T9 · 知识库热重载 ----------
def test_t9_knowledge_reload(tmp_path):
    kb = KnowledgeBase(tmp_path)
    assert kb.doc_count() == 0
    (tmp_path / "a.md").write_text("# 心率\n正常 60 到 100", encoding="utf-8")
    assert kb.reload() == 1
    assert kb.search("心率", top_k=1)
    # 热重载：新增文件后无需重启
    (tmp_path / "b.md").write_text("# 血氧\n正常 95 以上", encoding="utf-8")
    assert kb.reload() == 2
    assert kb.search("血氧", top_k=1)[0]["doc"]["id"] == "b"


# ---------- T6 真实集成（资源缺失时 skip） ----------
def test_t6_lightweight_open_ms(voice_turn, request):
    warm = voice_turn.ask("请说一句新年祝福。")
    assert warm.status_code == 200
    assert json.loads(warm.headers["x-timing"])["llm_backend"] == "deepseek"
    voice_turn.clear()
    resp = voice_turn.ask("请说一句新年祝福。")
    assert resp.status_code == 200
    timing = json.loads(resp.headers["x-timing"])
    assert timing["llm_backend"] == "deepseek"
    # v0.4 A5 换 edge：每次新建连接（首句 ~1.3-1.9s）+ 网络波动，延迟线放宽到 6000ms
    request.node.user_properties.append(("open_ms", timing["open_ms"]))
    assert timing["open_ms"] <= 6000
    messages = voice_turn.history.snapshot()
    assert messages and messages[-1]["role"] == "assistant"


def test_t7_shared_memory_is_injected_into_lightweight_prompt(tmp_path):
    profile = tmp_path / "USER.md"
    profile.write_text("用户画像", encoding="utf-8")

    class Memory:
        def load_recent(self):
            return "英文名: Vange"

    llm = LightweightLLM(
        "sk-test", "https://api.deepseek.com", "deepseek-chat", profile,
        memory_store=Memory(),
    )
    try:
        assert "英文名: Vange" in llm._system_prompt()
    finally:
        if hasattr(llm, "close"):
            llm.close()


def test_t8_tool_keyword_routes_to_hermes():
    router = Router(tool_keywords=["查快递"], skill_keywords=[])
    assert router.route("帮我查快递", rag_hit=False) == HERMES


@pytest.mark.parametrize("query,expected", [
    ("请使用记忆工具，永久记住我最喜欢的花是向日葵。", None),
    ("请查一下我的记忆，我最喜欢的花是什么？", None),
    ("，。？！的是", None),
    ("正常心率是多少？", "心率"),
    ("血氧正常范围", "血氧"),
    ("睡眠不足怎么办？", "睡眠"),
])
def test_knowledge_does_not_capture_personal_memory(query, expected):
    kb = KnowledgeBase(BASE_DIR / "knowledge")
    matches = kb.search(query, score_threshold=1.0)
    if expected is None:
        assert not matches
    else:
        assert matches and matches[0]["doc"]["id"] == expected
