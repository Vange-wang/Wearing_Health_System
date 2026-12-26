"""V2 Edge post-processing contract. No external voices, speakers or hardware."""
import io
import wave

import numpy as np
import pytest

from app.speech_prosody import SentenceProsody
from app.tts import wrap_pcm_as_wav
from app.tx_audio_quantity import stereo_output_bytes


def _wav(raw):
    return wrap_pcm_as_wav(np.asarray(raw, dtype="<i2").tobytes(), 16000)


def _read(wav):
    assert wav
    frame = len(wav).to_bytes(4, "big") + wav
    assert stereo_output_bytes(frame) == 2 * (len(wav) - 44)
    with wave.open(io.BytesIO(wav)) as reader:
        assert (reader.getframerate(), reader.getsampwidth(), reader.getnchannels()) == (16000, 2, 1)
        return np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")


def test_codec_padding_is_not_an_emitted_first_segment():
    trim = SentenceProsody("你好。")
    assert trim.process(b"") is None
    assert trim.process(_wav([])) is None
    for _ in range(3):
        assert trim.process(_wav(np.zeros(1920))) is None
    # Same call returns the first voiced packet, including the quiet onset.
    samples = np.r_[np.zeros(1200), [11, -11], np.ones(300) * 6000]
    payload = _read(trim.process(_wav(samples)))
    assert np.count_nonzero(payload[:480]) == 0
    assert payload[480] >= 11 and payload[481] <= -11
    assert len(payload) == 480 + 302


def test_level_is_continuous_within_and_across_frames_and_never_wraps():
    ramp = np.arange(-32768, 32768, dtype=np.int32)
    trim = SentenceProsody("电平。")
    out = np.concatenate([_read(trim.process(_wav(part))) for part in np.array_split(ramp, 7)])
    assert np.array_equal(out, _read(SentenceProsody("电平。").process(_wav(ramp))))
    assert np.all(np.diff(out.astype(np.int32)) >= 0)
    assert -29205 <= out[0] < -28000 and 28000 < out[-1] <= 29205
    assert out[32768] == 0
    for sample in [100, 800, 3000, 12000, 20000]:
        assert abs(20 * np.log10(out[32768 + sample] / sample) - 1.5) < 0.05


@pytest.mark.parametrize(("text", "keep_ms"), [
    ("喵喵，", 85), ("你好。", 170), ("你好吗？”", 210), ("现在", 55),
])
def test_tail_is_capped_once_across_packets_but_never_cut_into_weak_speech(text, keep_ms):
    trim = SentenceProsody(text)
    parts = [_wav(np.r_[np.ones(100) * 8000, -11, np.zeros(100)])] + [_wav(np.zeros(1300))]*8
    got = np.concatenate([_read(out) for wav in parts if (out := trim.process(wav)) is not None])
    assert got[100] <= -11
    assert len(got) == 101 + keep_ms * 16


def test_restore_native_pause_if_more_speech_arrives_and_respect_frame_limits():
    trim = SentenceProsody("先等等，再说。")
    parts = [np.full(1000, 1500), np.zeros(5760), np.zeros(3500), np.full(1000, -1500)]
    rendered = [_read(out) for part in parts if (out := trim.process(_wav(part))) is not None]
    assert np.array_equal(np.concatenate(rendered), _read(SentenceProsody("先等等，再说。").process(_wav(np.concatenate(parts)))))
    size = len(_wav(np.zeros(5760)))
    bounded = SentenceProsody("先等等，再说。", size)
    for part in [*parts[:2], np.full(5760, -1500)]:
        wav = bounded.process(_wav(part))
        assert wav and len(wav) <= size
    assert np.all(_read(wav) < 0)


def test_unknown_layout_cannot_be_silently_rewritten_or_validated():
    for value in [b"bad", wrap_pcm_as_wav(bytes(800), 22050), _wav([0]*900)[:-2]]:
        assert SentenceProsody("你好。").process(value) is value


def test_two_simultaneous_sentences_do_not_share_state():
    one = SentenceProsody("第一句。")
    two = SentenceProsody("第二句。")
    assert one.process(_wav([8500]*500)) is not None
    quiet = _wav([0]*1920)
    assert two.process(quiet) is None
    assert one.process(quiet) is not None
    assert two.process(_wav([-4500]*500)) is not None



@pytest.mark.parametrize("rate", [8000, 16000, 22050, 24000, 44100, 48000])
def test_complete_local_waveform_keeps_weak_consonants_and_inner_pause(rate):
    from app.speech_prosody import local_speech_frames

    def tone(ms, hz, amplitude):
        return amplitude * np.sin(np.arange(round(ms * rate / 1000)) * (2 * np.pi * hz / rate))

    wave_in = np.concatenate([
        tone(200, 0, 0), tone(50, 1570, 0.001), tone(180, 571, 0.24),
        tone(540, 0, 0), tone(180, 689, 0.24), tone(60, 920, 0.001), tone(600, 0, 0)
    ])
    packets = list(local_speech_frames(wave_in, rate, "三点五分。"))
    assert all(44 < len(packet) <= 12844 for packet in packets)
    rendered = np.concatenate([_read(packet) for packet in packets]).astype("i4")
    assert abs(len(rendered) / 16 - (40+50+180+540+180+60+170)) < 2
    assert 3 < np.max(np.abs(rendered[50*16:80*16])) < 100
    assert np.max(np.abs(rendered[300*16:780*16])) == 0
    assert 3 < np.max(np.abs(rendered[1000*16:1040*16])) < 100
    assert abs(np.max(rendered[120*16:240*16]) / np.max(rendered[840*16:960*16]) - 1) < .02


@pytest.mark.parametrize("samples, rate", [
    ([], 16000), (np.zeros(500), 16000), (np.ones((500,2)), 16000), ([1,2], 16000),
    ([0.5]*1000, 0), ([float("nan")]*1000, 24000), ([float("inf")]*1000, 24000),
    ([0.1]*1000, 16000), ([0.5]*1000, None),
])
def test_invalid_local_input_fails_before_delivery(samples, rate):
    from app.speech_prosody import local_speech_frames
    with pytest.raises(ValueError):
        next(local_speech_frames(samples, rate, "测试"))


def test_complete_local_waveform_limits_peaks_without_flattening_the_phrase():
    from app.speech_prosody import local_speech_frames
    for amplitude in (0.08, 0.7):
        x = amplitude * np.sin(np.arange(16000) * (2 * np.pi * 505 / 16000))
        x[9000] = 1.1
        x[9001] = -1.1
        raw = np.concatenate([_read(w) for w in local_speech_frames(x, 16000, "你好。")])
        assert np.max(np.abs(raw.astype("i4"))) <= 29205
        assert raw[9000] > 0 and raw[9001] < 0
        rms = np.sqrt(np.mean((raw[:8000] / 32768.)**2))
        assert abs(20 * np.log10(rms) + 17.5) < 0.25

