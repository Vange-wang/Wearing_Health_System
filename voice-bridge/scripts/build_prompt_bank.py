"""Synthesize the closed public BOX3 prompt set, with no private text or audio.

Run from voice-bridge with the project's pinned environment. Deliberately
requires a fresh output directory; check the samples before deploying them.
"""
import argparse
import asyncio
from contextlib import aclosing
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import wave

import edge_tts
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "app" / "quick_speech.py").exists():
    ROOT = Path.cwd().resolve()
if not (ROOT / "app" / "quick_speech.py").is_file():
    raise SystemExit("Run from the voice-bridge directory")
sys.path.insert(0, str(ROOT))
from app.quick_speech import fixed_lines
from app.speech_prosody import SentenceProsody
from app.tts import EdgeTTS, wrap_pcm_as_wav


def _db(x):
    return round(float(20 * np.log10(max(1e-9, float(x)))), 2)


def inspect_wav(data):
    with wave.open(io.BytesIO(data), "rb") as w:
        if (w.getnchannels(), w.getframerate(), w.getsampwidth()) != (1, 16000, 2):
            raise ValueError("incompatible WAV")
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768
    if not 3200 <= x.size <= 120000 or len(data) != x.size*2 + 44:
        raise ValueError("unexpected duration or header")
    frames = np.pad(x, (0, -x.size % 160)).reshape(-1, 160)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    voiced = np.flatnonzero(rms >= 200 / 32768)
    if len(voiced) < 12:
        raise ValueError("silent prompt")
    active = _db(np.sqrt(np.mean(rms[voiced]**2)))
    peak = float(np.max(np.abs(x)))
    if peak >= 32767/32768 or not -23 <= active <= -13:
        raise ValueError("check level or clipping")
    return dict(bytes=len(data), sha256=sha256(data).hexdigest(),
                duration_ms=round(x.size/16, 2), active_dbfs=active, peak_dbfs=_db(peak),
                onset_ms=int(voiced[0]*10), tail_ms=round(float(x.size/16-(voiced[-1]+1)*10), 2))


async def synthesize(engine, text):
    # Stream exactly as in the bridge. No joins between different prompts,
    # dictionary substitutions or untrimmed whole-file synthesis.
    shaping = SentenceProsody(text)
    parts = []
    async with aclosing(engine.stream_synthesize(text)) as stream:
        async for chunk in stream:
            wav = shaping.process(chunk)
            if wav is not None:
                parts.append(wav[44:])
    data = wrap_pcm_as_wav(b"".join(parts), 16000)
    return data, inspect_wav(data)


async def build(output, report):
    output.mkdir(parents=True, exist_ok=False)
    if report.exists():
        raise FileExistsError(report)
    engine = EdgeTTS("zh-CN-XiaoxiaoNeural", "+0%", "+0Hz", proxy="")
    rows = []
    for text in dict.fromkeys((*fixed_lines(), "正在搜索。")):
        name = sha256(text.encode("utf-8")).hexdigest() + ".wav"
        for attempt in range(3):
            try:
                data, metrics = await asyncio.wait_for(synthesize(engine, text), timeout=18)
                break
            except Exception as exc:
                if attempt == 2:
                    raise
                print(f"Retry {name[:8]} after {type(exc).__name__}", flush=True)
                await asyncio.sleep(0.5 * (attempt+1))
        with (output/name).open("xb") as wav:
            wav.write(data)
        row = dict(text=text, file=name, **metrics)
        rows.append(row)
        print(text, metrics["duration_ms"], metrics["active_dbfs"], metrics["peak_dbfs"], flush=True)
    content = dict(edge_tts=edge_tts.__version__, voice=engine.voice,
                   rate=engine.rate, pitch=engine.pitch, prompts=rows)
    with report.open("x", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False, indent=2)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(build(args.output, args.report))

