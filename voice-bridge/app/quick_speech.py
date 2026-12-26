"""Closed, public answers. No transcript or previous response is cached."""
import hashlib
import io
import json
import re
import wave
from types import SimpleNamespace

from .stream_resources import OwnedSyncStream
from .tts import wrap_pcm_as_wav

_PHRASES = {
    "你好": "你好呀，我在听。",
    "你好呀": "你好呀，我在听。",
    "你好啊": "你好呀，我在听。",
    "在吗": "我在，你说。",
    "你在吗": "我在，你说。",
    "你是谁": "我是喵喵同学。",
    "你叫什么": "我叫喵喵同学。",
    "你叫什么名字": "我叫喵喵同学。",
    "你的名字是什么": "我叫喵喵同学。",
    "谢谢": "不客气。",
    "谢谢你": "不客气。",
}
_COUNT = re.compile(
    r"(?:请你?|帮我|给我)?从(?:[一1易][，,]?数到(?P<end>五|武|5|十|10)|艺术到[武五5])"
)
_FIVE = "一、二、三、四、五。"
_TEN = "一、二、三、四、五、六、七、八、九、十。"


def fixed_answer(text: str) -> str | None:
    key = re.sub(r"[ \t]", "", text.strip().rstrip("。！？!?"))
    if match := _COUNT.fullmatch(key):
        return _TEN if match["end"] in ("十", "10") else _FIVE
    return _PHRASES.get(key)


def fixed_lines():
    return tuple(dict.fromkeys((*_PHRASES.values(), _FIVE, _TEN)))


class PromptBank:
    """Read only preapproved non-personal lines, before the first request."""
    active_engine = "prompt"

    def __init__(self, folder):
        self.clips = {}
        try:
            report = json.loads((folder / "prompt_report.json").read_text(encoding="utf-8"))
            if (report["voice"], report["rate"], report["pitch"]) != ("zh-CN-XiaoxiaoNeural", "+0%", "+0Hz"):
                return
            allowed = set(fixed_lines()) | {"正在搜索。"}
            for row in report["prompts"]:
                text = row["text"]
                if text not in allowed:
                    continue
                path = folder / (hashlib.sha256(text.encode()).hexdigest() + ".wav")
                if not path.is_file() or not 6400 <= path.stat().st_size <= 256 * 1024:
                    continue
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    continue
                with wave.open(io.BytesIO(data), "rb") as wav:
                    if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (16000, 2, 1):
                        continue
                    pcm = wav.readframes(wav.getnframes())
                    if len(pcm) != wav.getnframes()*2 or len(pcm) < 6400 or not any(pcm):
                        continue
                    self.clips[text] = data
        except (OSError, ValueError, KeyError, TypeError, EOFError, wave.Error):
            # A missing or damaged public pack must not block live speech.
            return

    async def stream_synthesize(self, text):
        with wave.open(io.BytesIO(self.clips[text]), "rb") as wav:
            while part := wav.readframes(4800):
                yield wrap_pcm_as_wav(part, 16000)


class FixedAnswer:
    """Use the normal staged history, caption and playback-receipt protocol."""
    name = "fixed"

    def __init__(self, history, reply):
        self.history, self.reply = history, reply

    def stream_chat(self, text):
        return OwnedSyncStream(
            iter([self.reply]), SimpleNamespace(close=lambda: None), {},
            lambda: self.history.remember(text, self.reply),
        )
