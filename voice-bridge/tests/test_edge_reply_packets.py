"""Private Edge delivery boundaries, no real network or device."""
import asyncio
import re
from types import SimpleNamespace as NS

import aiohttp
import miniaudio
import numpy as np
import pytest

from app import pipeline
from app.caption_protocol import CAPTION_MARKER
from app.router import LIGHTWEIGHT
from app.tts import EdgeTTS, TTSEngine, TTSError, TTSConfig, _EdgePreconnect, wrap_pcm_as_wav


CONFIG = TTSConfig("zh-CN-XiaoxiaoNeural", "+0%", "+0%", "+0Hz", "SentenceBoundary")
ACTIVE = np.full(1920, 1234, dtype="<i2")
QUIET_WAV = wrap_pcm_as_wav(bytes(3840), 16000)
LOUD_WAV = wrap_pcm_as_wav(ACTIVE.tobytes(), 16000)


class _Socket:
    def __init__(self, mode="complete", close_wait=0):
        self.mode = mode
        self.close_wait = close_wait
        self.closed = False
        self.sent = 0

    async def close(self):
        await asyncio.sleep(self.close_wait)
        self.closed = True

    async def send_str(self, ssml):
        self.rid = re.search(r"X-RequestId:([^\r\n]+)", ssml).group(1)
        self.sent += 1

    def _header(self, path):
        rid = "wrong" if self.mode == "stale_" + path else self.rid
        return f"X-RequestId:{rid}\r\nPath:{path}\r\n"

    def _text(self, path):
        return NS(type=aiohttp.WSMsgType.TEXT, data=self._header(path)+"\r\n")

    async def __aiter__(self):
        if self.mode != "missing_start":
            yield self._text("turn.start")
        yield self._text("response")
        h = (self._header("audio") + "Content-Type:audio/mpeg\r\n").encode()
        n = 65535 if self.mode == "bad_size" else len(h)
        yield NS(type=aiohttp.WSMsgType.BINARY, data=n.to_bytes(2, "big")+h+b"mock")
        if self.mode == "eof":
            return
        if self.mode == "error":
            yield NS(type=aiohttp.WSMsgType.ERROR, data=None)
            return
        yield self._text("audio.metadata")
        h = self._header("audio").encode()
        yield NS(type=aiohttp.WSMsgType.BINARY, data=len(h).to_bytes(2, "big")+h)
        yield self._text("turn.end")


@pytest.fixture
def decoder(monkeypatch):
    monkeypatch.setattr(miniaudio, "decode", lambda *a, **k: NS(samples=ACTIVE))


def _pre(mode, close_wait=0):
    return _EdgePreconnect(_Socket(), _Socket(mode, close_wait), CONFIG)


@pytest.mark.parametrize("mode,emitted", [
    ("eof", 1), ("error", 1), ("stale_turn.end", 1), ("stale_audio.metadata", 1),
    ("bad_size", 0), ("stale_turn.start", 0), ("stale_audio", 0), ("missing_start", 0),
])
def test_strict_frame_rejects_stale_or_incomplete_turn(decoder, mode, emitted):
    async def run():
        pre = _pre(mode)
        seen = []
        try:
            with pytest.raises(TTSError):
                async for frame in pre.stream_reply("测试。", None):
                    seen.append(frame)
            assert len(seen) == emitted
        finally:
            await pre.close()
        assert pre.quiescent
    asyncio.run(run())


async def _collect(voice, text="第一句。", workers=2, private=True):
    router = NS(normalize_asr=lambda t: t, classify_followup=lambda _: None,
                route=lambda *_: LIGHTWEIGHT)
    model = NS(name="synthetic", stream_chat=lambda t: iter([text]))
    pipe = pipeline.StreamingPipeline(None, model, voice, None, router=router,
                                      tts_workers=workers, queue_capacity=4, sentence_gap_ms=0)
    timing = pipeline.TimingRecord()
    timing.private_input = timing.captions_enabled = private
    data = []
    async for frame in pipe.run_text("测试", timing):
        if not frame.startswith(CAPTION_MARKER):
            data.append(frame)
    return data, timing


@pytest.mark.parametrize("first_mode", ["eof", "error", "stale_turn.end", "stale_audio"])
def test_only_an_unheard_sentence_may_retry(monkeypatch, decoder, first_mode):
    async def run():
        sockets = []
        engine = EdgeTTS()
        async def open_preconnect(*args, **kwargs):
            pre = _pre(first_mode if not sockets else "complete")
            sockets.append(pre)
            return pre
        monkeypatch.setattr(engine, "open_preconnect", open_preconnect)
        voice = TTSEngine(engine)
        if first_mode == "stale_audio":
            data, _ = await _collect(voice)
            assert len(data) == 1 and len(sockets) == 2
        else:
            with pytest.raises(RuntimeError, match="caption_delivery_incomplete"):
                await _collect(voice)
            assert len(sockets) == 1
        assert all(pre.quiescent and pre._ws.sent == 1 for pre in sockets)
    asyncio.run(run())


def test_followups_do_not_count_websocket_close_as_missing_audio(monkeypatch, decoder):
    async def run():
        sockets = []
        async def open_preconnect(*args, **kwargs):
            pre = _pre("complete", close_wait=0.16)
            sockets.append(pre)
            return pre
        engine = EdgeTTS()
        monkeypatch.setattr(engine, "open_preconnect", open_preconnect)
        monkeypatch.setattr(pipeline, "_EDGE_AUDIO_TIMEOUT", 0.08)
        voice = TTSEngine(engine)
        data, clock = await _collect(voice, "第一句。第二句。第三句。", workers=1)
        assert len(data) == len(sockets) == clock["sentence_count"] == 3
        assert len({pre._ws.rid for pre in sockets}) == 3
        assert all(pre._ws.sent == 1 and pre.quiescent for pre in sockets)
    asyncio.run(run())


def test_clock_belongs_to_first_queued_sentence():
    async def run():
        second_sent = asyncio.Event()
        class Voice:
            active_engine = "edge"
            async def stream_synthesize(self, text):
                if text == "第一句。":
                    await asyncio.wait_for(second_sent.wait(), timeout=2)
                    await asyncio.sleep(.08)
                else:
                    second_sent.set()
                yield LOUD_WAV
        data, clock = await _collect(Voice(), "第一句。第二句。")
        assert len(data) == 2
        assert clock["tts_first_ms"] >= 70
    asyncio.run(run())


def test_quiet_packets_cannot_refresh_time_to_first_speech(monkeypatch):
    class Voice:
        active_engine = "edge"
        calls = 0
        async def stream_synthesize(self, text):
            self.calls += 1
            if self.calls == 1:
                for _ in range(5):
                    await asyncio.sleep(.025)
                    yield QUIET_WAV
            yield LOUD_WAV
    monkeypatch.setattr(pipeline, "_EDGE_AUDIO_TIMEOUT", .08)
    voice = Voice()
    data, _ = asyncio.run(_collect(voice))
    assert len(data) == 1 and voice.calls == 2


def test_v1_uses_the_original_stream():
    class Voice:
        active_engine = "edge"
        def stream_reply(self, text, resources):
            raise AssertionError("private V2 only")
        async def stream_synthesize(self, text):
            yield QUIET_WAV
            yield LOUD_WAV
    data, _ = asyncio.run(_collect(Voice(), private=False))
    assert [pipeline.decode_frame(frame)[0] for frame in data] == [QUIET_WAV, LOUD_WAV]


def test_legacy_followup_waits_for_websocket_close_even_after_end(monkeypatch, decoder):
    """Exercise installed edge-tts 7.3.1 with a simulated stuck close."""
    class LegacySocket(_Socket):
        ended = closing = False

        async def send_str(self, data):
            if "Path:ssml" in data:
                await super().send_str(data)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            self.closing = True
            await asyncio.Event().wait()

        async def __aiter__(self):
            async for packet in super().__aiter__():
                if packet.type == aiohttp.WSMsgType.TEXT:
                    if "Path:audio.metadata" in packet.data:
                        continue
                    if "Path:turn.end" in packet.data:
                        self.ended = True
                yield packet

    async def run():
        socket = LegacySocket()
        monkeypatch.setattr(aiohttp.ClientSession, "ws_connect", lambda *a, **kw: socket)
        stream = EdgeTTS().stream_synthesize("测试。")
        assert await anext(stream)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(stream), timeout=.08)
        assert socket.ended and socket.closing
    asyncio.run(run())


def test_cancelled_private_reply_closes_the_owning_socket(monkeypatch, decoder):
    async def run():
        pre = _pre("complete")
        async def open_preconnect(*a, **kw):
            return pre
        engine = EdgeTTS()
        monkeypatch.setattr(engine, "open_preconnect", open_preconnect)
        resources = pipeline.TimingRecord().resources
        stream = engine.stream_reply("测试。", resources)
        await anext(stream)
        await stream.aclose()
        await resources.aclose()
        assert pre.quiescent and pre._ws.sent == 1
    asyncio.run(run())


def test_only_private_cold_reply_applies_clock_correction(monkeypatch):
    from app.tts import DRM
    async def run():
        errors = []
        async def fail(*args, **kwargs):
            raise aiohttp.ClientResponseError(None, (), status=403)
        monkeypatch.setattr(aiohttp.ClientSession, "ws_connect", fail)
        monkeypatch.setattr(DRM, "handle_client_response_error", errors.append)
        engine = EdgeTTS()
        assert await engine.open_preconnect() is None
        assert not errors
        resources = pipeline.TimingRecord().resources
        with pytest.raises(TTSError):
            await anext(engine.stream_reply("测试。", resources))
        assert len(errors) == 1
        await resources.aclose()
    asyncio.run(run())


def test_never_emit_only_the_first_piece_of_an_oversized_private_sentence():
    async def run():
        pre = _pre("complete")
        with pytest.raises(TTSError):
            await anext(pre.stream_reply("很长的内容" * 550, None))
        assert pre._ws.sent == 0
        await pre.close()
    asyncio.run(run())


def test_short_kept_padding_after_speech_does_not_renew_deadline(monkeypatch):
    class Voice:
        active_engine = "edge"
        calls = 0
        async def stream_synthesize(self, text):
            self.calls += 1
            yield LOUD_WAV
            for _ in range(5):
                await asyncio.sleep(.025)
                yield wrap_pcm_as_wav(bytes(320), 16000)
            yield LOUD_WAV
    monkeypatch.setattr(pipeline, "_EDGE_AUDIO_TIMEOUT", .08)
    voice = Voice()
    with pytest.raises(RuntimeError, match="caption_delivery_incomplete"):
        asyncio.run(_collect(voice))
    assert voice.calls == 1

