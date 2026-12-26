"""Sentence-level shaping for streaming Edge and completed local TTS phrases.

Only canonical 16 kHz mono signed PCM WAV frames are supported. An instance
belongs to one synthesis attempt, never to a worker, request or global cache.
"""
from __future__ import annotations

import struct

import numpy as np


_HEADER = struct.Struct("<4sI8sIHHIIHH4sI")
_FORMAT = (b"WAVEfmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data")
_QUIET = 10  # PCM16, -70.3 dBFS peak. Detect codec padding, not speech/VAD.
_LEAD = 30 * 16
_RESTORE_LIMIT = 700 * 32  # bytes, bounded even if a provider stalls on silence
_KNEE = 0.78
_HEADROOM = 10**(-1 / 20) - _KNEE


def _soft_limit(magnitude: np.ndarray) -> None:
    """Smooth knee approaching -1 dBFS, leaving ordinary speech linear."""
    high = magnitude > _KNEE
    magnitude[high] = _KNEE + _HEADROOM * np.tanh((magnitude[high] - _KNEE) / _HEADROOM)


def _gain_curve() -> np.ndarray:
    """A fixed transfer curve avoids gain changes at arbitrary packet cuts.

    +1.5 dB on ordinary speech, then a smooth knee above -3.7 dBFS input.
    The peak approaches -1 dBFS without integer wrap or hard clipping.
    """
    x = np.arange(-32768, 32768, dtype=np.float64) / 32768
    linear = np.abs(x) * 10**(1.5 / 20)
    _soft_limit(linear)
    table = np.rint(np.sign(x) * linear * 32768).astype("<i2")
    table.flags.writeable = False
    return table


_LEVEL = _gain_curve()


def _tail_samples(text: str) -> int:
    # Edge adds its full end padding even at a mid-sentence TTS boundary.
    end = text.rstrip().rstrip('”’"」』）)]').rstrip()
    if end.endswith(("？", "！", "?", "!", "…")):
        return 210 * 16
    if end.endswith(("。", ".", "；", ";")):
        return 170 * 16
    if end.endswith(("，", ",", "：", ":", "、")):
        return 85 * 16
    return 55 * 16


class SentenceProsody:
    """Drop only edge padding. Never wait for more PCM to release a voiced frame."""

    def __init__(self, text: str, max_frame_bytes: int = 256 * 1024):
        self._tail = _tail_samples(text)
        self._max_frame = max_frame_bytes
        self._started = False
        self._remaining = 0
        self._held = b""

    def process(self, wav: bytes) -> bytes | None:
        """Return a ready WAV, or None for excess silent padding only.

        Reject unsupported layouts by passing them unchanged to the normal
        validation path. A completely silent attempt emits no synthetic audio,
        so the pipeline can retry a preconnection or report delivery failure.
        """
        if not wav:
            return None
        if len(wav) < _HEADER.size or len(wav) % 2 or len(wav) > self._max_frame:
            return wav
        h = _HEADER.unpack_from(wav)
        if (h[0] != b"RIFF" or h[1] != len(wav) - 8 or h[2:-1] != _FORMAT
                or h[-1] != len(wav) - _HEADER.size):
            return wav
        pcm = memoryview(wav)[_HEADER.size:]
        if not pcm:
            return None
        x = np.frombuffer(pcm, dtype="<i2")
        active = (x > _QUIET) | (x < -_QUIET)  # abs(-32768) overflows int16
        start = 0
        prefix = b""
        if active.any():
            if not self._started:
                start = max(0, int(active.argmax()) - _LEAD)
                self._started = True
            elif self._held:
                # More speech means the deferred padding was an internal
                # pause. Put it back in front of this packet, within its cap.
                room = max(0, self._max_frame - len(wav)) // 2 * 2
                prefix = self._held[:room]
                self._held = b""
            last = len(x) - int(active[::-1].argmax())
            self._remaining = self._tail
        elif self._started:
            last = 0
        else:
            return None

        keep = min(self._remaining, len(x) - last)
        self._remaining -= keep
        stop = last + keep
        if stop < len(x) and len(self._held) < _RESTORE_LIMIT:
            room = _RESTORE_LIMIT - len(self._held)
            self._held += bytes(pcm[stop * 2:stop * 2 + room])
        if stop <= start:
            return None
        voiced = _LEVEL[x[start:stop].astype(np.int32) + 32768].tobytes()
        count = len(prefix) + len(voiced)
        return _HEADER.pack(b"RIFF", 36 + count, *_FORMAT, count) + prefix + voiced



def local_speech_frames(samples, sample_rate: int, text: str):
    """Yield <=400 ms WAV packets for one *already generated* mono float phrase.

    Unlike streaming Edge, a local TTS supplies all samples at once. Measure
    active level once, not per packet. Do not run SentenceProsody a second time.
    ValueError before the first yield lets the caller try another provider.
    """
    import miniaudio

    if not isinstance(sample_rate, (int, np.integer)) or not 8000 <= sample_rate <= 96000:
        raise ValueError("invalid local TTS sample rate")
    rate = int(sample_rate)
    x = np.asarray(samples, dtype=np.float32)
    if (x.ndim != 1 or not x.size or not np.isfinite(x).all()
            or np.max(np.abs(x)) > 4 or np.ptp(x) < 0.001):
        raise ValueError("invalid local TTS waveform")
    if rate != 16000:
        fmt = miniaudio.SampleFormat.FLOAT32
        pcm = miniaudio.convert_frames(fmt, 1, rate, x.tobytes(), fmt, 1, 16000)
        x = np.frombuffer(pcm, dtype=np.float32)
    if x.size < 160:
        raise ValueError("short local TTS waveform")

    # Conservative peak threshold protects low consonants that can be far
    # below the level used to estimate loudness. No internal gap detection.
    absolute = np.abs(x)
    peak = float(absolute.max())
    if not np.isfinite(peak) or peak < 0.001:
        raise ValueError("silent local TTS waveform")
    spoken = absolute > min(0.0006, peak * 0.002)
    start = max(0, int(spoken.argmax()) - 40 * 16)
    end = len(x) - int(spoken[::-1].argmax()) + _tail_samples(text)
    signal = x[start:end]

    windows = np.pad(signal, (0, -len(signal) % 160)).reshape(-1, 160)
    power = np.mean(windows * windows, axis=1)
    active = power[power > max(1e-8, power.max() * 1e-4)]
    if not len(active):
        raise ValueError("no active local TTS signal")
    # Match typical shaped Edge speech. Limit gain on weak material and keep
    # the knee for rare transients, not entire syllables.
    target = 10**(-17.5 / 20)
    scale = min(target / float(np.sqrt(active.mean())), 10**(10 / 20))
    magnitude = np.abs(signal)
    index = int(0.999 * (len(signal) - 1))
    robust_peak = float(np.partition(magnitude, index)[index])
    scale = min(scale, _KNEE / max(robust_peak, 1e-6))
    magnitude *= scale
    _soft_limit(magnitude)
    pcm = np.rint(np.copysign(magnitude, signal) * 32768).astype("<i2").tobytes()
    if end > len(x):
        pcm += bytes(2 * (end - len(x)))
    for offset in range(0, len(pcm), 400 * 32):
        part = pcm[offset:offset + 400 * 32]
        yield _HEADER.pack(b"RIFF", 36 + len(part), *_FORMAT, len(part)) + part

