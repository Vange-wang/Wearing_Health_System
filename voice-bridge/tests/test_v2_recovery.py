"""Exercise BOX-3 v2 through a local ASGI transport with synthetic data only."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import io
import json
import struct
import wave

from fastapi import FastAPI
import httpx
import pytest
from starlette.requests import Request

from app.asr import ASRError
from app.device_auth import install_device_auth
from app.voice_turn import TurnError, TurnStore
from app.voice_v2 import make_router, packet
from app.voice_v2_service import TurnHistory


SESSION = "a" * 32
START = dict(seq=1, kind="play_started", generation=7)
STOP = dict(seq=3, kind="interrupted")


def headers(turn=1, segment=0, prior=None):
    result = {"X-Device-Token": "test", "X-Voice-Session": SESSION,
              "X-Voice-Turn": str(turn), "X-Voice-Revision": str(segment + 1),
              "X-Voice-Segment": str(segment), "X-Voice-Sample-Start": str(segment)}
    if prior is not None:
        result["X-Voice-Prior-Events"] = json.dumps(
            dict(session=SESSION, turn=turn - 1, revision=1, events=prior))
    return result


def upload():
    pcm = b"\1\0"
    end = dict(samples=1, sha256=hashlib.sha256(pcm).hexdigest(), reason="soft_endpoint")
    return packet(b"P", pcm) + packet(b"E", json.dumps(end).encode())


def wave_frame():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(b"\1\0")
    data = buf.getvalue()
    return struct.pack("!I", len(data)) + data


def kinds(response):
    assert response.status_code == 200
    data, order = response.content, b""
    while data:
        assert len(data) >= 5
        size = int.from_bytes(data[1:5], "big")
        assert len(data) >= 5 + size
        order += data[:1]
        data = data[5 + size:]
    return order


class Stub:
    def __init__(self, mode):
        self.mode = mode
        self.store = TurnStore(TurnHistory())
        self.store.reset_session(SESSION, self.store.session_challenge())
        self.inputs = 0
        self.answers = []

    async def recognize(self, pcm):
        self.inputs += 1
        if self.mode == "blank":
            raise ASRError("no_meaningful_speech")
        if self.mode == "asr_error":
            raise ASRError("decoder_failed")
        return "test"

    async def answer(self, text, turn, revision):
        self.answers.append((turn.number, revision))
        if turn.number == 1 and self.mode == "silent":
            raise RuntimeError("no_frames")
        if turn.number == 1 and self.mode == "caption":
            yield struct.pack("!IQ", 0xffffffff, 1) + b"a"
        else:
            yield wave_frame()
        if turn.number == 1 and self.mode != "normal":
            if self.mode == "started":
                self.store.event(SESSION, 1, 1, 1, "play_started", generation=7)
            if self.mode == "explicit":
                raise TurnError("web_search_failed")
            raise RuntimeError("caption_delivery_incomplete")
        turn.draft = (text, "ok")


@asynccontextmanager
async def setup(mode):
    svc = Stub(mode)
    app = FastAPI()
    install_device_auth(app, token="test", mode="required")
    app.include_router(make_router(lambda: svc))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test/api/v2/voice/") as client:
        try:
            yield svc, client, app
        finally:
            await svc.store.close()


@pytest.mark.parametrize("mode,event_path", [
    ("started", "separate"), ("late", "separate"), ("late", "piggyback"),
    ("explicit", "piggyback"), ("normal", "separate")
])
def test_failed_audio_does_not_lose_the_next_question(mode, event_path):
    async def run():
        async with setup(mode) as (svc, client, _):
            response = await client.post("stream", headers=headers(), content=upload())
            assert kinds(response) == (b"MFD" if mode == "normal" else b"MFX")
            old = svc.store.turn
            if event_path == "separate":
                for event in (START, STOP):
                    r = await client.post("events", headers=headers(), json=event)
                    assert r.status_code == 200
                    assert r.json()["status"] in ("accepted", "retired_receipt", "duplicate")
                assert not old.active and not old.delivered
                old.retired_at -= svc.store.limits.ttl + 1
                svc.store.forget(old)
                assert not old.segments[0].text and not old.segments[0].pcm
                assert (await client.post("events", headers=headers(), json=STOP)).status_code == 409
            r = await client.post("stream", headers=headers(2, prior=[START, STOP]), content=upload())
            assert kinds(r) == b"MFD"
            assert not old.active and not old.delivered and not old.draft
            assert svc.inputs == 2 and svc.answers == [(1, 1), (2, 1)]
            assert not any(m["role"] == "assistant" for m in svc.store.history.snapshot())
            assert svc.store.turn.number == 2 and svc.store.session == SESSION
    asyncio.run(run())


@pytest.mark.parametrize("mode", ["silent", "caption", "blank", "asr_error"])
def test_failed_turn_without_audio_cannot_claim_playback(mode):
    async def run():
        async with setup(mode) as (svc, client, _):
            r = await client.post("stream", headers=headers(), content=upload())
            assert kinds(r).endswith(b"X")
            if mode in ("blank", "asr_error"):
                assert (b"no_speech" if mode == "blank" else b"recognition_failed") in r.content
                assert svc.answers == []
            r = await client.post("stream", headers=headers(2, prior=[START, STOP]), content=upload())
            assert r.status_code == 409 and svc.inputs == 1
            assert not svc.store.history.snapshot()
    asyncio.run(run())


def test_failed_audio_still_rejects_wrong_identity_generation_or_delivery_proof():
    async def run():
        async with setup("started") as (svc, client, _):
            assert kinds(await client.post("stream", headers=headers(), content=upload())) == b"MFX"
            for change in ({"X-Device-Token": "wrong"}, {"X-Voice-Session": "b" * 32},
                           {"X-Voice-Turn": "3"}, {"X-Voice-Revision": "2"}):
                r = await client.post("events", headers=headers() | change, json=STOP)
                assert r.status_code in (403, 409)
            for prior in ([START | dict(generation=8), STOP], [START, STOP | dict(seq=4)],
                          [START, STOP | dict(generation=9)], [START, STOP | dict(frames=1)],
                          [START, dict(seq=2, kind="play_finished", frames=1)]):
                r = await client.post("stream", headers=headers(2, prior=prior), content=upload())
                assert r.status_code in (400, 409)
            assert svc.inputs == 1 and not svc.store.turn.delivered
            assert not svc.store.history.snapshot()
    asyncio.run(run())


def test_interruption_needs_start_and_does_not_revive_or_replay_failed_turn():
    async def run():
        async with setup("late") as (svc, client, _):
            assert kinds(await client.post("stream", headers=headers(), content=upload())) == b"MFX"
            assert (await client.post("events", headers=headers(), json=STOP)).status_code == 409
            assert (await client.post("events", headers=headers(), json=START)).status_code == 200
            for expected in ("retired_receipt", "duplicate"):
                r = await client.post("events", headers=headers(), json=STOP)
                assert r.json()["status"] == expected
            r = await client.post("stream", headers=headers(), content=upload())
            assert r.status_code == 409
            assert svc.inputs == 1 and svc.answers == [(1, 1)]
            assert not svc.store.turn.active and not svc.store.turn.delivered
            assert not svc.store.history.snapshot()
    asyncio.run(run())


def test_previous_revision_body_start_cannot_retire_newer_owner():
    async def run():
        async with setup("normal") as (svc, _, app):
            router = make_router(lambda: svc)
            endpoint = next(r.endpoint for r in router.routes if r.path == "/api/v2/voice/stream")

            async def receive():
                return {"type": "http.request", "body": upload(), "more_body": False}

            request = Request(dict(type="http", app=app, headers=[
                (k.lower().encode(), v.encode()) for k, v in headers().items()
            ]), receive)
            response = await endpoint(request)
            await svc.store.turn.segments[0].task
            turn, _, _ = svc.store.reserve(SESSION, 1, 1, 2, 1)
            newer = asyncio.create_task(asyncio.sleep(60))
            other = asyncio.create_task(asyncio.sleep(60))
            turn.candidate = newer
            svc.store.outputs.update((newer, other))
            body = b"".join([b async for b in response.body_iterator])
            assert turn.active and turn.candidate is newer and not newer.cancelling()
            assert b"stale_revision" in body
            assert not svc.answers
    asyncio.run(run())


def test_repeated_prior_header_during_continuation_after_idle_requires_exact_match():
    async def run():
        async with setup("normal") as (svc, client, _):
            assert kinds(await client.post("stream", headers=headers(), content=upload())) == b"MFD"
            for event in (START, STOP):
                assert (await client.post("events", headers=headers(), json=event)).status_code == 200
            old = svc.store.turn
            old.retired_at -= svc.store.limits.ttl + 1
            svc.store.forget(old)
            prior = [START, STOP]
            assert kinds(await client.post("stream", headers=headers(2, 0, prior), content=upload())) == b"MFD"
            bad = headers(2, 1, [START | dict(generation=8), STOP])
            assert (await client.post("stream", headers=bad, content=upload())).status_code == 409
            assert kinds(await client.post("stream", headers=headers(2, 1, prior), content=upload())) == b"MFD"
            wrong_round = headers(3) | {"X-Voice-Prior-Events": headers(2, 1, prior)["X-Voice-Prior-Events"]}
            assert (await client.post("stream", headers=wrong_round, content=upload())).status_code == 400
            assert svc.answers == [(1, 1), (2, 1), (2, 2)]
    asyncio.run(run())


def test_partial_tts_failure_real_pipeline_box_interrupt_and_new_stream(monkeypatch):
    """Drive real service, producer, frame queue and router. No external calls."""
    from types import SimpleNamespace
    from app.asr import SherpaOnnxASR
    from app.mimo_llm import DeepSeekVoiceLLM
    from app.stream_resources import OwnedSyncStream
    from app.voice_v2_service import VoiceV2Service

    def chat(model, text):
        reply = "测试回答。"
        return OwnedSyncStream(iter([reply]), SimpleNamespace(close=lambda: None), {},
                               lambda: model.conversation_history.remember(text, reply))

    monkeypatch.setattr(DeepSeekVoiceLLM, "stream_chat", chat)

    class PartiallyFailingTTS:
        name = "synthetic"
        last_probe_ok = True

        def __init__(self):
            self.playing = asyncio.Event()
            self.calls = 0

        async def stream_synthesize(self, text):
            self.calls += 1
            yield wave_frame()[4:]
            if self.calls == 1:
                await asyncio.wait_for(self.playing.wait(), timeout=2)
                raise RuntimeError("synthetic_stream_reset")

    async def run():
        tts = PartiallyFailingTTS()
        svc = VoiceV2Service(SherpaOnnxASR.__new__(SherpaOnnxASR),
                             DeepSeekVoiceLLM.__new__(DeepSeekVoiceLLM), tts)
        svc.store.reset_session(SESSION, svc.store.session_challenge())

        async def recognize(pcm):
            return "测试问题"

        svc.recognize = recognize
        app = FastAPI()
        install_device_auth(app, token="test", mode="required")
        router = make_router(lambda: svc)
        app.include_router(router)
        endpoint = next(r.endpoint for r in router.routes if r.path == "/api/v2/voice/stream")

        async def receive():
            return {"type": "http.request", "body": upload(), "more_body": False}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test/api/v2/voice/") as client:
            try:
                request = Request(dict(type="http", app=app, headers=[
                    (k.lower().encode(), v.encode()) for k, v in headers().items()
                ]), receive)
                response = await endpoint(request)
                order = b""
                async for frame in response.body_iterator:
                    order += frame[:1]
                    if frame[:1] == b"F" and not tts.playing.is_set():
                        assert svc.store.turn.expected_tx_bytes > 0
                        assert (await client.post("events", headers=headers(), json=START)).status_code == 200
                        tts.playing.set()
                assert order.startswith(b"MF") and order.endswith(b"X")
                assert svc.store.turn.failure == "candidate_failed"
                interrupted = await client.post("events", headers=headers(), json=STOP)
                next_turn = await client.post("stream", headers=headers(2, prior=[START, STOP]), content=upload())
                assert (interrupted.status_code, next_turn.status_code) == (200, 200)
                assert kinds(next_turn).endswith(b"D") and b"F" in kinds(next_turn)
                assert tts.calls == 2 and not svc.store.history.snapshot()
            finally:
                await svc.close()
    asyncio.run(run())
