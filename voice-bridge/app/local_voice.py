"""Optional local V2 speech. Voice identity, inference and cache are instance-local."""
import asyncio
import os
from pathlib import Path
import re
import threading

from .quick_speech import fixed_lines
from .speech_prosody import local_speech_frames
from .tts import TTSBase, TTSEngine, wrap_pcm_as_wav

MODEL_NAME = "vits-piper-zh_CN-xiao_ya-medium"
_PUBLIC = frozenset((*fixed_lines(), "正在搜索。"))
_DIGITS = str.maketrans("０１２３４５６７８９．：％－", "0123456789.:%-")
_RANGE = re.compile(r"(?<![\d.])([−-]?\d+(?:\.\d+)?)(%|摄氏度|度)?\s*[-–—~～至]\s*([−-]?\d+(?:\.\d+)?)(%|摄氏度|度)")
_COUNTS = {"、".join("一二三四五六七八九十"[:n]) for n in range(3, 11)}


def speech_text(text):
    """Speak units and signed weather numbers without altering the caption."""
    text = text.translate(_DIGITS).replace("Open-Meteo", "欧朋米提欧")
    text = re.sub(r"(?<!\d)4[-–—]7[-–—]8\s*(?=呼吸法)", "四七八", text)
    text = re.sub(r"(?<!\d)(\d{4})-(0?[1-9]|1[0-2])-(0?[1-9]|[12]\d|3[01])(?!\d)", r"\1年\2月\3日", text)
    text = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", r"\1点\2分", text)
    text = re.sub(r"(?<=\d)\s*(?:℃|°C)", "摄氏度", text)
    def interval(m):
        a, unit, b, end = m.groups()
        return a + (unit or end) + "到" + b + end
    text = _RANGE.sub(interval, text)
    text = text.replace("摄氏度，晴。", "摄氏度，天气晴朗。")
    text = text.replace("摄氏度，阴。", "摄氏度，阴天。")
    text = re.sub(r"(?<![\d.])[-−](\d+(?:\.\d+)?)摄氏度", r"零下\1摄氏度", text)
    text = re.sub(r"(?<![\d.])[-−](?=\d)", "负", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", r"百分之\1", text)
    # The model loses the onset of isolated numerals separated by 、.
    text = re.sub(r"(^|[。！？])([一二三四五六七八九十])、(?![一二三四五六七八九十])", r"\1第\2，", text)
    if text.rstrip("。！") in _COUNTS:
        text = text.replace("、", "")
    return text


def supports_text(text):
    spoken = speech_text(text)
    return not re.search(r"[A-Za-z]|[+×÷=<>≤≥±~～/]|[−–—-]\s*\d", spoken)


def spoken_chunks(text):
    """Start at an actual clause boundary; retain punctuation and short lists."""
    while len(text) > 22:
        match = re.search(r"[，；。！？]", text[8:30])
        if match:
            cut = 9 + match.start()
        elif len(text) > 64:
            cut = max((i for i in range(64, 19, -1) if text[i-1] in " ，；、。！？"), default=64)
        else:
            break
        yield text[:cut]
        text = text[cut:]
    if text:
        yield text


class LocalVoice(TTSBase):
    name = "piper"

    def __init__(self, model, sid, speed):
        self.model, self.sid, self.speed = model, sid, speed
        self.cache = {}
        self.lock = asyncio.Lock()

    def _render(self, text, stopped):
        wave = self.model.generate(text, sid=self.sid, speed=self.speed,
                                   callback=lambda *_: int(not stopped.is_set()))
        if stopped.is_set():
            return ()
        return tuple(local_speech_frames(wave.samples, wave.sample_rate, text))

    async def _frames(self, text):
        if text in self.cache:
            return self.cache[text]
        async with self.lock:
            if text in self.cache:
                return self.cache[text]
            stopped = threading.Event()
            job = asyncio.create_task(asyncio.to_thread(self._render, text, stopped))
            # asyncio cancellation cannot stop native inference. Keep ownership
            # until the callback returns so another turn cannot overlap this model.
            while not job.done():
                try:
                    await asyncio.shield(job)
                except asyncio.CancelledError:
                    stopped.set()
                except Exception:
                    break
            if stopped.is_set():
                if not job.cancelled():
                    job.exception()
                raise asyncio.CancelledError
            frames = job.result()
            if not frames:
                raise ValueError("no local speech")
            if text in _PUBLIC and sum(map(len, frames)) <= 256 * 1024:
                self.cache[text] = frames
            return frames

    async def stream_synthesize(self, text, min_segment_samples=800):
        spoken = speech_text(text)
        if not supports_text(text):
            raise ValueError("non-Chinese text needs a multilingual voice")
        for part in spoken_chunks(spoken):
            for frame in await self._frames(part):
                yield frame

    async def synthesize(self, text):
        segments = [frame[44:] async for frame in self.stream_synthesize(text)]
        return wrap_pcm_as_wav(b"".join(segments), 16000)


def load_local_voice(cfg):
    """Load only the fixed local directory; startup never downloads weights."""
    import sherpa_onnx as sherpa
    from .config import BASE_DIR
    directory = BASE_DIR / "models" / MODEL_NAME
    if not directory.is_dir():
        raise FileNotFoundError(MODEL_NAME)

    def asset(name):
        item = directory / name
        if not item.exists():
            raise FileNotFoundError(name)
        # Keep native Windows frontends off non-ASCII absolute paths when
        # launched by the bridge's local service manager.
        return os.path.relpath(item) if item.drive == Path.cwd().drive else str(item)

    voice = sherpa.OfflineTtsVitsModelConfig(
        model=asset("zh_CN-xiao_ya-medium.onnx"), tokens=asset("tokens.txt"),
        lexicon=asset("lexicon.txt"),
    )
    model = sherpa.OfflineTtsModelConfig(vits=voice, num_threads=3, provider="cpu")
    rules = ",".join(map(asset, ("date.fst", "phone.fst", "number.fst")))
    settings = sherpa.OfflineTtsConfig(model=model, rule_fsts=rules, max_num_sentences=1)
    if not settings.validate():
        raise ValueError("invalid local speech assets")
    engine = sherpa.OfflineTts(settings)
    if cfg.voice_v2_speaker >= engine.num_speakers:
        raise ValueError("speaker unavailable")
    return TTSEngine(LocalVoice(engine, cfg.voice_v2_speaker, cfg.voice_v2_speed))
