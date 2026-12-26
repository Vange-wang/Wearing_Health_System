import asyncio
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from app.local_voice import LocalVoice, spoken_chunks, speech_text, supports_text
from app.quick_speech import fixed_lines
from app.tts import TTSEngine
from app.voice_v2_health import snapshot
from app.voice_v2_service import VoiceV2Service


def test_pronunciation_and_mixed_language_routing():
    assert speech_text("约-8.1摄氏度，晴。") == "约零下8.1摄氏度，天气晴朗。"
    assert speech_text("湿度40%-70%。") == "湿度百分之40到百分之70。"
    assert speech_text("2026-12-26，22:05，湿度１２％。") == "2026年12月26日，22点05分，湿度百分之12。"
    assert speech_text("变化率-2.5%。") == "变化率负百分之2.5。"
    assert speech_text("气温-5~-1℃") == "气温零下5摄氏度到零下1摄氏度"
    assert speech_text("十一、十二") == "十一、十二"
    assert speech_text("气温－３．５℃") == "气温零下3.5摄氏度"
    assert speech_text("气温3–8℃") == "气温3摄氏度到8摄氏度"
    assert speech_text("试试4-7-8 呼吸法。") == "试试四七八呼吸法。"
    assert not supports_text("最低- 5℃")
    assert speech_text("一、二、三。") == "一二三。"
    assert speech_text("温度−5°C，湿度65%。") == "温度零下5摄氏度，湿度百分之65。"
    assert speech_text("一、二、三、四、五。") == "一二三四五。"
    assert speech_text("这是第一、第二项。") == "这是第一、第二项。"
    assert supports_text("来源Open-Meteo。")
    assert all(not supports_text(t) for t in ("AI帮忙", "连接Wi-Fi", "USB", "运行DeepSeek", "3+4=7"))


class Model:
    def __init__(self):
        self.calls = []

    def generate(self, text, sid, speed, callback):
        self.calls.append(text)
        samples = np.sin(np.arange(16000) * 0.125) * 0.1
        return SimpleNamespace(samples=samples, sample_rate=16000)


def test_local_cache_scoped_to_fixed_speech_and_engine_instance():
    async def play():
        model = Model()
        voice = LocalVoice(model, 1, 1.0)
        fixed = fixed_lines()[0]
        for text in (fixed, fixed, "临时回答。", "临时回答。"):
            frames = [f async for f in voice.stream_synthesize(text)]
            assert len(frames) == 3 and all(f.startswith(b"RIFF") for f in frames)
        assert model.calls == [fixed, "临时回答。", "临时回答。"]
        assert (await voice.synthesize(fixed)).startswith(b"RIFF")
        assert (await LocalVoice(model, 2, 1.0).synthesize(fixed)).startswith(b"RIFF")
        assert model.calls.count(fixed) == 2
        assert not any("临时" in k for k in voice.cache)
    asyncio.run(play())


def test_partition_does_not_lose_or_duplicate_text():
    assert list(spoken_chunks("你好呀，我在听。")) == ["你好呀，我在听。"]
    s = "大气层里的微小分子，会把蓝光散射到各个方向，所以我们看到的天空是蓝色的。"
    assert "".join(spoken_chunks(s)) == s
    assert list(spoken_chunks(s))[0].endswith("，")
    for t in ["体温为36.5度，湿度50%。", "这是一串123,456,789.01的数字。", "从一数到五。"]:
        assert list(spoken_chunks(t)) == [t]
    assert "".join(spoken_chunks("很长的文字" * 60)) == "很长的文字" * 60


def test_cancelled_native_work_retains_single_flight_lock():
    async def run():
        started, resume = threading.Event(), threading.Event()
        class Blocking(Model):
            def generate(self, *args, **kwargs):
                started.set()
                assert resume.wait(2)
                return super().generate(*args, **kwargs)
        voice = LocalVoice(Blocking(), 1, 1.0)
        job = asyncio.create_task(voice.synthesize("你好。"))
        assert await asyncio.to_thread(started.wait, 1)
        job.cancel()
        await asyncio.sleep(0)
        assert voice.lock.locked()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await job
        await asyncio.wait_for(voice.synthesize("再试一次。"), 2)
    asyncio.run(run())


def test_cloud_setup_owned_by_same_turn_or_released_on_expiry():
    async def run():
        class Edge:
            active_engine = "edge"
            last_probe_ok = True
            opens = closes = 0
            async def open_preconnect(self):
                self.opens += 1
                return self
            async def close(self):
                self.closes += 1
        svc = VoiceV2Service.__new__(VoiceV2Service)
        svc._closing_upload = svc._upload = svc.local_tts = svc.dialogue_tts = None
        owner, svc.tts = object(), Edge()
        svc.prepare_upload(owner, 1)
        svc.prepare_upload(owner, 1)
        assert not hasattr(svc._claim_upload(object(), 1, svc.tts), "early_edge")
        taken = svc._claim_upload(owner, 1, svc.tts)
        assert await taken.early_edge is svc.tts
        await taken.resources.aclose()
        assert svc.tts.opens == svc.tts.closes == 1
        svc.prepare_upload(owner, 2)
        await asyncio.sleep(0)
        svc._expire_upload()
        await svc._closing_upload
        assert svc.tts.opens == svc.tts.closes == 2
        svc.local_tts = SimpleNamespace(last_probe_ok=True, active_engine="piper")
        svc.prepare_upload(owner, 3)
        assert not svc._upload
    asyncio.run(run())


def test_v2_follows_real_probe_and_all_routes():
    async def run():
        local = TTSEngine(LocalVoice(Model(), 1, 1.0))
        base = TTSEngine(SimpleNamespace(name="edge"))
        svc = VoiceV2Service.__new__(VoiceV2Service)
        svc.local_tts, svc.tts, svc.dialogue_tts = local, base, None
        svc.asr = svc.model = object()
        svc.initialized = True
        svc.last_model_report = svc.recent_requests = {}
        assert not snapshot(svc)["ready"]
        assert await local.probe()
        assert snapshot(svc)["ready"]
        assert snapshot(svc)["providers"]["tts"]["active_engine"] == "piper"
        assert all(svc._pick_dialogue_tts(route) is local for route in (False, True))
        local.last_probe_ok = False
        assert not snapshot(svc)["ready"]
        base.last_probe_ok = True
        assert snapshot(svc)["ready"]
        assert svc._pick_dialogue_tts(True) is base
    asyncio.run(run())


def test_ready_dialogue_instance_used_from_upload_through_all_v2_routes():
    async def run():
        class Edge:
            active_engine = 'edge'
            last_probe_ok = True
            async def open_preconnect(self):
                return self
            async def close(self):
                pass
        svc = VoiceV2Service.__new__(VoiceV2Service)
        svc._closing_upload = svc._upload = svc.local_tts = None
        svc.tts, svc.dialogue_tts = Edge(), Edge()
        for ordinary in (True, False):
            owner = object()
            svc.prepare_upload(owner, 1)
            selected = svc._pick_dialogue_tts(ordinary)
            taken = svc._claim_upload(owner, 1, selected)
            assert selected is svc.dialogue_tts
            assert hasattr(taken, "early_edge")
            assert await taken.early_edge is selected
            await taken.resources.aclose()
        svc.dialogue_tts.last_probe_ok = False
        assert svc._pick_dialogue_tts(True) is svc.tts
    asyncio.run(run())
