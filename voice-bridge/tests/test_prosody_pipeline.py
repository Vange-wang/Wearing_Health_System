"""Integration contract for speech shaping in the private V2 sentence path."""
import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from app.caption_protocol import CAPTION_MARKER
from app.pipeline import StreamingPipeline, TimingRecord, decode_frame
from app.router import LIGHTWEIGHT
from app.tts import wrap_pcm_as_wav


QUIET = wrap_pcm_as_wav(bytes(1920 * 2), 16000)
WORD = wrap_pcm_as_wav(np.r_[np.zeros(1000), np.full(2000, 1000), np.zeros(4600)].astype("<i2").tobytes(), 16000)


class _Text:
    name = "fixture"

    def stream_chat(self, text):
        return iter(["你好呀。"])


class _Pre:
    def __init__(self, silent):
        self.closed = False
        self.silent = silent

    async def stream_synthesize(self, text):
        yield QUIET
        if not self.silent:
            yield WORD
        yield QUIET

    async def close(self):
        self.closed = True


class _Voice:
    def __init__(self, silent=False, name="edge", pre=None):
        self.active_engine = name
        self.pre = pre
        self.calls = 0
        self.silent = silent

    async def open_preconnect(self):
        return self.pre

    async def stream_synthesize(self, text):
        self.calls += 1
        yield QUIET
        if not self.silent:
            yield WORD
        yield QUIET


async def _run(voice, *, private=True, captions=True):
    router = SimpleNamespace(normalize_asr=lambda t: t, classify_followup=lambda t: None,
                             route=lambda *_: LIGHTWEIGHT)
    flow = StreamingPipeline(None, _Text(), voice, None, tts_workers=2, queue_capacity=4,
                             router=router, sentence_gap_ms=0, smooth_dialogue=True)
    clock = TimingRecord()
    clock.captions_enabled = captions
    clock.private_input = private
    frames = [frame async for frame in flow.run_text("在吗", clock)]
    if captions:
        assert not frames[0].startswith(CAPTION_MARKER)
        assert "".join(f[12:].decode() for f in frames if f.startswith(CAPTION_MARKER)) == "你好呀。"
    return [decode_frame(f)[0] for f in frames if not f.startswith(CAPTION_MARKER)]


@pytest.mark.parametrize("pre_mode", [None, "normal", "silent"])
def test_private_edge_preconnection_and_cold_stream_keep_caption_and_one_voiced_packet(pre_mode):
    pre = _Pre(pre_mode=="silent") if pre_mode else None
    voice = _Voice(pre=pre)
    packets = asyncio.run(_run(voice))
    assert voice.calls == (0 if pre_mode == "normal" else 1)
    if pre:
        assert pre.closed
    assert len(packets) == 1
    samples = np.frombuffer(packets[0], "<i2", offset=44)
    assert np.argmax(samples>0) == 480
    assert np.count_nonzero(samples) == 2000


@pytest.mark.parametrize("private,captions,engine", [
    (False,True,"edge"), (True,False,"edge"), (True,True,"local_voice"),
])
def test_out_of_scope_audio_is_not_reshaped(private,captions,engine):
    voice = _Voice(name=engine)
    assert asyncio.run(_run(voice, private=private, captions=captions)) == [QUIET, WORD, QUIET]


def test_silent_preconnection_and_silent_retry_do_not_succeed_or_emit_a_caption():
    voice = _Voice(pre=_Pre(True),silent=True)
    with pytest.raises(RuntimeError, match="caption_delivery_incomplete"):
        asyncio.run(_run(voice))
    assert voice.pre.closed and voice.calls == 1


@pytest.mark.parametrize("partial", [True, False])
def test_retry_only_before_first_voice_in_a_sentence(partial):
    class Interrupted(_Voice):
        async def stream_synthesize(self, text):
            self.calls += 1
            if self.calls == 1:
                yield WORD if partial else QUIET
                raise RuntimeError("synthetic connection failure")
            yield WORD
    voice = Interrupted()
    if partial:
        with pytest.raises(RuntimeError, match="caption_delivery_incomplete"):
            asyncio.run(_run(voice))
        assert voice.calls == 1
    else:
        assert len(asyncio.run(_run(voice))) == 1
        assert voice.calls == 2



def test_private_weather_route_can_claim_existing_preconnection():
    async def run():
        pre = _Pre(False)
        voice = _Voice()
        flow = StreamingPipeline(None, _Text(), voice, None, tts_workers=1,
                                 queue_capacity=4, router=None, sentence_gap_ms=0)
        clock = TimingRecord()
        clock.private_input = clock.captions_enabled = True
        clock.early_edge = clock.resources.task(asyncio.sleep(0, result=pre), resource_result=True)
        try:
            data = [frame async for frame in flow.run_text("天气", clock)]
            assert data and pre.closed and voice.calls == 0
        finally:
            await clock.resources.aclose()
    asyncio.run(run())
