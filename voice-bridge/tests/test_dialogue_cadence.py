from app.splitter import CaptionSentenceBuffer, DialogueCadenceBuffer


def collect(splitter, chunks):
    parts = []
    for chunk in chunks:
        parts.extend(splitter.feed_events(chunk))
    return parts + list(splitter.flush_events())


def test_pairs_short_followups_without_delaying_the_first_phrase():
    text = "先说结论。今天有风。出门带外套。就这样。"
    baseline = collect(CaptionSentenceBuffer(), [text])
    tuned = DialogueCadenceBuffer(CaptionSentenceBuffer())
    first = list(tuned.feed_events("先说结论。"))
    assert first == baseline[:1]
    parts = first + collect(tuned, ["今天有风。出门", "带外套。就这样。"])
    assert [p.tts_text for p in parts] == [
        "先说结论。", "今天有风。出门带外套。", "就这样。"
    ]
    assert "".join(p.raw_text for p in parts) == text
    assert all(p.raw_text == text[p.raw_start:p.raw_end] for p in parts)


def test_keeps_questions_and_paragraph_boundaries_with_exact_caption_text():
    text = "准备开始。先看天气。你要出去吗？\n换个话题。"
    parts = collect(DialogueCadenceBuffer(CaptionSentenceBuffer()), [text])
    assert not any(p.reason == "paired" for p in parts)
    assert "".join(p.raw_text for p in parts) == text


def test_releases_pending_when_next_clause_grows_past_limit():
    tuned = DialogueCadenceBuffer(CaptionSentenceBuffer())
    assert list(tuned.feed_events("先说结论。"))[0].tts_text == "先说结论。"
    assert not list(tuned.feed_events("今天有风。"))
    parts = list(tuned.feed_events("接下来这段还会继续很长很长所以不用等它说完"))
    assert [p.tts_text for p in parts] == ["今天有风。"]


def test_dialogue_pipeline_keeps_the_first_wav_and_caption_then_pairs_only_the_tail():
    import asyncio
    import io
    import wave
    from app.caption_protocol import CAPTION_MARKER
    from app.pipeline import StreamingPipeline, TimingRecord, decode_frame
    from app.tts import wrap_pcm_as_wav

    class Model:
        name = "fixture"

        def stream_chat(self, text):
            return iter(["先说结论。", "今天有风。", "出门带外套。"])

    class Speech:
        def __init__(self):
            self.calls = []

        async def stream_synthesize(self, text):
            self.calls.append(text)
            yield wrap_pcm_as_wav(bytes(320), 16000)

    async def collect_voice(smooth):
        speech = Speech()
        flow = StreamingPipeline(None, Model(), speech, None, tts_workers=1,
                                 sentence_gap_ms=0, smooth_dialogue=smooth)
        clock = TimingRecord()
        clock.captions_enabled = True
        frames = [frame async for frame in flow.run_text("测试对话", clock)]
        captions = [f[12:].decode() for f in frames if f.startswith(CAPTION_MARKER)]
        audio = [decode_frame(f)[0] for f in frames if not f.startswith(CAPTION_MARKER)]
        for frame in audio:
            with wave.open(io.BytesIO(frame)) as wav:
                assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        return speech.calls, captions, audio

    before, after = asyncio.run(collect_voice(False)), asyncio.run(collect_voice(True))
    assert before[0] == ["先说结论。", "今天有风。", "出门带外套。"]
    assert after[0] == ["先说结论。", "今天有风。出门带外套。"]
    assert before[2][0] == after[2][0]
    assert "".join(before[1]) == "".join(after[1])
