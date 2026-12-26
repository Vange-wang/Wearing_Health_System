"""Exercise real response cancellation with synthetic, independently blocked workers."""
import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import struct
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from app.asr import SherpaOnnxASR
from app.device_auth import install_device_auth
from app.llm import ConversationHistory
from app.mimo_llm import DeepSeekVoiceLLM
from app.stream_resources import OwnedSyncStream
from app.tts import wrap_pcm_as_wav
from app.voice_turn import Turn, TurnError, TurnStore
from app.voice_v2 import make_router, packet
from app.voice_v2_service import TurnHistory, VoiceV2Service


class Speech:
    async def synthesize(self, text):
        return wrap_pcm_as_wav(b"\1\0" * 320, 16000)


async def collect(service, turn, revision):
    return [frame async for frame in service.answer("synthetic voice test", turn, revision)]


@asynccontextmanager
async def blocked_workers(monkeypatch):
    model = object.__new__(DeepSeekVoiceLLM)
    model.conversation_history = ConversationHistory()
    service = VoiceV2Service(object.__new__(SherpaOnnxASR), model, Speech())
    turn = Turn("a" * 32, 1)
    service.store.turn = turn
    gates = [threading.Event(), threading.Event()]
    entered = [threading.Event(), threading.Event()]
    calls = []

    def reply(self, text):
        i = len(calls)
        calls.append(i)
        if i < 2:
            entered[i].set()
            assert gates[i].wait(5)
        return OwnedSyncStream(iter(["测试成功。"]), SimpleNamespace(close=lambda: None), {},
                               lambda: self.conversation_history.remember(text, "测试成功。"))

    monkeypatch.setattr(DeepSeekVoiceLLM, "stream_chat", reply)
    try:
        for i in range(2):
            task = asyncio.create_task(collect(service, turn, turn.revision))
            turn.candidate = task
            assert await asyncio.to_thread(entered[i].wait, 2)
            service.store.advance(turn, turn.revision + 1)
            with pytest.raises(asyncio.CancelledError):
                await task
            assert len(service.store.output_leases) == i + 1
        yield service, turn, gates, calls
    finally:
        for gate in gates:
            gate.set()
        await service.close()
        assert not service.store.output_leases


def test_third_revision_waits_for_either_real_worker(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            request = asyncio.create_task(collect(service, turn, 3))
            await asyncio.sleep(.03)
            assert len(calls) == 2 and len(service.store.output_leases) == 2
            gates[1].set()
            frames = await asyncio.wait_for(request, 1)
            assert frames and len(calls) == 3
            assert not gates[0].is_set()
            assert len(service.store.output_leases) == 1
            assert turn.draft and not service.store.history.snapshot()
    asyncio.run(run())


@asynccontextmanager
async def blocked_responses():
    """Hold two real streaming response iterators inside cancellation cleanup."""
    service = SimpleNamespace(store=TurnStore(TurnHistory()))
    session = "b" * 32
    service.store.reset_session(session, service.store.session_challenge())
    started = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]
    calls = []

    async def recognize(pcm):
        return "synthetic input"

    async def answer(text, turn, revision):
        calls.append(revision)
        if revision < 3:
            started[revision - 1].set()
            try:
                await asyncio.Future()
            finally:
                await release[revision - 1].wait()
        data = wrap_pcm_as_wav(b"\1\0" * 320, 16000)
        yield struct.pack("!I", len(data)) + data

    service.recognize = recognize
    service.answer = answer
    app = FastAPI()
    install_device_auth(app, token="test", mode="required")
    router = make_router(lambda: service)
    endpoint = next(r.endpoint for r in router.routes if r.path == "/api/v2/voice/stream")

    async def request(revision):
        pcm = b"\1\0"
        end = dict(samples=1, sha256=hashlib.sha256(pcm).hexdigest(), reason="soft_endpoint")
        body = packet(b"P", pcm) + packet(b"E", json.dumps(end).encode())
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}
        headers = {"X-Device-Token": "test", "X-Voice-Session": session,
                   "X-Voice-Turn": "1", "X-Voice-Revision": str(revision),
                   "X-Voice-Segment": str(revision - 1), "X-Voice-Sample-Start": str(revision - 1)}
        req = Request(dict(type="http", app=app, headers=[
            (k.lower().encode(), v.encode()) for k, v in headers.items()]), receive)
        response = await endpoint(req)
        return [item async for item in response.body_iterator]

    tasks = []
    try:
        for i in range(2):
            tasks.append(asyncio.create_task(request(i + 1)))
            await asyncio.wait_for(started[i].wait(), 1)
        assert len(service.store.outputs) == 2
        yield service, request, release, calls
    finally:
        for event in release:
            event.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await service.store.close()


def test_third_response_waits_for_released_http_slot():
    async def run():
        async with blocked_responses() as (service, request, release, calls):
            next_response = asyncio.create_task(request(3))
            await asyncio.sleep(.03)
            assert calls == [1, 2]
            release[0].set()
            frames = await asyncio.wait_for(next_response, 1)
            assert [frame[:1] for frame in frames] == [b"M", b"F", b"D"]
            assert calls == [1, 2, 3] and service.store.turn.active
            assert len(service.store.outputs) == 1
    asyncio.run(run())


def test_worker_timeout_does_not_free_or_start_native_calls(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            begin = time.monotonic()
            with pytest.raises(TurnError, match="output_capacity"):
                await asyncio.wait_for(collect(service, turn, 3), 1)
            elapsed = time.monotonic() - begin
            assert .225 <= elapsed < .46
            assert len(calls) == len(service.store.output_leases) == 2
            assert not turn.draft and not any(gate.is_set() for gate in gates)
    asyncio.run(run())


def test_worker_cancel_does_not_consume_a_slot(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            pending = asyncio.create_task(collect(service, turn, 3))
            await asyncio.sleep(.02)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert not turn.draft and len(service.store.output_leases) == 2
            service.store.advance(turn, 4)
            gates[0].set()
            assert await collect(service, turn, 4)
            assert len(calls) == 3 and turn.revision == 4
    asyncio.run(run())


def test_worker_waiter_loses_to_later_revision_even_before_real_cleanup(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            stale = asyncio.create_task(collect(service, turn, 3))
            await asyncio.sleep(.02)
            service.store.advance(turn, 4)
            with pytest.raises(TurnError, match="stale_revision"):
                await asyncio.wait_for(stale, .15)
            assert len(calls) == 2 and not turn.draft
            pending = asyncio.create_task(collect(service, turn, 4))
            await asyncio.sleep(.02)
            gates[1].set()
            assert await pending
            assert len(calls) == 3 and turn.revision == 4 and turn.active
    asyncio.run(run())


def test_worker_waiter_retired_by_session_reset(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            stale = asyncio.create_task(collect(service, turn, 3))
            await asyncio.sleep(.02)
            service.store.reset_session("c" * 32, service.store.session_challenge())
            with pytest.raises(TurnError, match="stale_revision"):
                await asyncio.wait_for(stale, .15)
            assert not turn.active and len(calls) == 2 and not turn.draft
            assert len(service.store.output_leases) == 2
    asyncio.run(run())


def test_http_waiter_cannot_retire_a_later_revision():
    async def run():
        async with blocked_responses() as (service, request, release, calls):
            stale = asyncio.create_task(request(3))
            await asyncio.sleep(.02)
            current = asyncio.create_task(request(4))
            await asyncio.sleep(.02)
            release[1].set()
            old = await stale
            latest = await current
            assert len(old) == 1 and b"stale_revision" in old[0]
            assert [frame[:1] for frame in latest] == [b"M", b"F", b"D"]
            assert calls == [1, 2, 4]
            assert service.store.turn.active and service.store.turn.revision == 4
    asyncio.run(run())


def test_http_cancel_does_not_cancel_its_blockers_or_the_next_request():
    async def run():
        async with blocked_responses() as (service, request, release, calls):
            stale = asyncio.create_task(request(3))
            await asyncio.sleep(.02)
            stale.cancel()
            with pytest.raises(asyncio.CancelledError):
                await stale
            assert len(service.store.outputs) == 2
            release[0].set()
            frames = await request(4)
            assert [frame[:1] for frame in frames] == [b"M", b"F", b"D"]
            assert calls == [1, 2, 4]
    asyncio.run(run())


def test_http_timeout_returns_explicit_failure_and_preserves_cleanup_owners():
    async def run():
        async with blocked_responses() as (service, request, release, calls):
            begin = time.monotonic()
            frames = await asyncio.wait_for(request(3), 1)
            assert .225 <= time.monotonic() - begin < .46
            assert len(frames) == 1 and b"output_capacity" in frames[0]
            assert len(service.store.outputs) == 2 and calls == [1, 2]
            assert not service.store.turn.active and not service.store.turn.draft
    asyncio.run(run())


@pytest.mark.parametrize("occupied", [0, 1])
def test_unsaturated_path_reaches_first_event_without_yielding(occupied):
    async def run():
        model = object.__new__(DeepSeekVoiceLLM)
        model.conversation_history = ConversationHistory()
        service = VoiceV2Service(object.__new__(SherpaOnnxASR), model, Speech(), weather=True)
        turn = Turn("d" * 32, 1, search_ui_revision=1)
        service.store.turn = turn
        if occupied:
            service.store.output_leases[object()] = asyncio.Event()
        service.weather_search.search = lambda *_: pytest.fail("unexpected network lookup")
        async def tick():
            seen.append(True)
        seen = []
        other = asyncio.create_task(tick())
        stream = service.answer("广州今天的天气怎么样", turn, 1)
        try:
            from app.pipeline import SEARCH_STARTED
            assert await anext(stream) is SEARCH_STARTED
            assert not seen
        finally:
            await stream.aclose()
            await other
        assert len(service.store.output_leases) == occupied
    asyncio.run(run())


def test_http_and_worker_contention_share_a_single_deadline():
    async def run():
        async with blocked_responses() as (service, request, release, calls):
            engine = VoiceV2Service(object.__new__(SherpaOnnxASR),
                                    object.__new__(DeepSeekVoiceLLM), Speech())
            engine.store = service.store
            # Two real HTTP iterators own their slots. Their native jobs stay
            # leased even after the first HTTP iterator has finished closing.
            engine.store.output_leases = {object(): asyncio.Event(), object(): asyncio.Event()}
            service.answer = engine.answer
            asyncio.get_running_loop().call_later(.15, release[1].set)
            begin = time.monotonic()
            frames = await asyncio.wait_for(request(3), 1)
            elapsed = time.monotonic() - begin
            assert [frame[:1] for frame in frames] == [b"M", b"X"]
            assert b"output_capacity" in frames[-1] and len(engine.store.output_leases) == 2
            assert .225 <= elapsed < .355
            assert len(engine.store.outputs) == 1 and not engine.store.turn.active
    asyncio.run(run())


def test_late_release_does_not_admit_after_deadline(monkeypatch):
    async def run():
        async with blocked_workers(monkeypatch) as (service, turn, gates, calls):
            pending = asyncio.create_task(collect(service, turn, 3))
            await asyncio.sleep(.015)
            # Simulate a scheduler stall so cleanup and deadline are both due.
            gates[1].set()
            time.sleep(.26)
            with pytest.raises(TurnError, match="output_capacity"):
                await pending
            assert len(calls) == 2 and not turn.draft
    asyncio.run(run())
