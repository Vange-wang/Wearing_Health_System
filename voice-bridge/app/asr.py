"""ASR 抽象接口 + sherpa-onnx (SenseVoice) 实现（Spec §3/§4/§8）。

可插拔：换引擎只改 config + 新增一个 ASRBase 实现，业务代码不动。
"""
import logging
import os
import wave
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

logger = logging.getLogger("voice-bridge.asr")


class ASRError(Exception):
    """ASR 阶段错误基类。"""


class ASRModelLoadError(ASRError):
    """模型加载失败 → 503 service_unavailable。"""


class ASRBase(ABC):
    @abstractmethod
    def transcribe(self, wav_path: Path) -> str:
        """WAV (16kHz/16bit/mono) → 中文文本。"""


def read_wav_16k_mono(wav_path: Path, sample_rate: int = 16000) -> np.ndarray:
    """读取并校验 WAV 为 float32 [-1,1]；格式不符/损坏抛 ValueError（由上层映射错误码）。"""
    try:
        if hasattr(wav_path, "read"):
            wav_path.seek(0)
        with wave.open(wav_path if hasattr(wav_path, "read") else str(wav_path), "rb") as w:
            nch = w.getnchannels()
            sw = w.getsampwidth()
            fr = w.getframerate()
            nframes = w.getnframes()
            if nch != 1 or sw != 2 or fr != sample_rate:
                raise ValueError(
                    f"bad_audio_format: channels={nch} sampwidth={sw} rate={fr} "
                    f"(expect mono/16bit/{sample_rate})"
                )
            duration = nframes / fr
            if duration > 15:
                raise ValueError(f"audio_too_long: {duration:.1f}s > 15s")
            pcm = w.readframes(nframes)
    except ValueError:
        raise
    except Exception as e:
        # 损坏/非法 WAV（wave.Error、EOFError 等）→ 统一 bad_audio_format（Spec C1）
        raise ValueError(f"bad_audio_format: 无法解析 WAV（{e}）") from e
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    return samples


def _available_cpus() -> int:
    """Read process affinity once at model load. Never change the CPU mask."""
    try:
        if os.name == "nt":
            import ctypes
            process, system = ctypes.c_size_t(), ctypes.c_size_t()
            ok = ctypes.windll.kernel32.GetProcessAffinityMask(
                ctypes.c_void_p(-1), ctypes.byref(process), ctypes.byref(system)
            )
            if ok and process.value:
                return process.value.bit_count()
        elif hasattr(os, "sched_getaffinity"):
            return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, ImportError, OSError):
        pass
    return min(os.cpu_count() or 2, 2)


class SherpaOnnxASR(ASRBase):
    def __init__(self, model_dir: Path, sample_rate: int = 16000):
        self.sample_rate = sample_rate
        try:
            import sherpa_onnx
        except ImportError as e:
            raise ASRModelLoadError(f"sherpa-onnx 未安装: {e}") from e

        model_dir = Path(model_dir)
        model = model_dir / "model.int8.onnx"
        tokens = model_dir / "tokens.txt"
        if not model.exists() or not tokens.exists():
            raise ASRModelLoadError(f"模型文件缺失: {model_dir}（需 model.int8.onnx + tokens.txt）")

        try:
            cpus = _available_cpus()
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model),
                tokens=str(tokens),
                use_itn=True,
                num_threads=4 if cpus >= 8 else min(cpus, 2),
                debug=False,
            )
        except Exception as e:
            raise ASRModelLoadError(f"SenseVoice 加载失败: {e}") from e
        logger.info("ASR model loaded: %s", model_dir)

    def transcribe(self, wav_path: Path) -> str:
        samples = read_wav_16k_mono(wav_path, self.sample_rate)
        stream = self.recognizer.create_stream()
        stream.accept_waveform(self.sample_rate, samples)
        self.recognizer.decode_stream(stream)
        text = stream.result.text.strip()
        logger.info("ASR text (%d chars): %s", len(text), text[:80])
        return text


class ParaformerASR(ASRBase):
    """Offline BOX V2 provider. No model download or persistent audio."""
    name = "paraformer"
    model = "box-paraformer-v1"
    sample_rate = 16000

    def __init__(self):
        from .config import BASE_DIR
        folder = BASE_DIR / "models" / self.model
        graph, tokens = folder / "model.int8.onnx", folder / "tokens.txt"
        if not graph.is_file() or not tokens.is_file():
            raise ASRModelLoadError("Missing local Paraformer assets")
        try:
            import sherpa_onnx
            cpus = _available_cpus()
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=str(graph), tokens=str(tokens),
                num_threads=6 if cpus >= 16 else 4 if cpus >= 8 else min(cpus, 2), debug=False,
            )
        except Exception as exc:
            raise ASRModelLoadError("Paraformer initialization failed") from exc

    def transcribe(self, wav_path: Path) -> str:
        samples = read_wav_16k_mono(wav_path, self.sample_rate)
        try:
            if len(samples) < 400:
                raise ASRError("no_signal")
            stream = self.recognizer.create_stream()
            stream.accept_waveform(self.sample_rate, samples)
            self.recognizer.decode_stream(stream)
            return stream.result.text.strip()
        finally:
            samples.fill(0)


def create_asr(cfg) -> ASRBase:
    """工厂：按 config 创建 ASR 实例（当前仅 sherpa-onnx，换引擎改这里）。"""
    if getattr(cfg, "asr_engine", "sherpa") == "mimo":
        if cfg.asr_sample_rate != 16000:
            raise ASRModelLoadError("MiMo ASR requires 16000 Hz")
        from .mimo_asr import MiMoBufferedASR
        return MiMoBufferedASR(min(cfg.pipeline_max_input_bytes, int(cfg.asr_sample_rate * 2 * cfg.pipeline_max_input_seconds), 480000), cfg.asr_mimo_timeout)
    return SherpaOnnxASR(cfg.asr_model_dir, cfg.asr_sample_rate)


class StreamingASR:
    """流式 ASR（sherpa-onnx OnlineRecognizer，zipformer streaming，v0.4 A2）。

    边录边识别：accept() 喂 20ms PCM 分块，partial() 取实时结果；
    流结束（按键松开）调用 final() 拿最终结果。
    端点检测 = 按键松开（A3），故禁用内置静音端点检测。
    """

    def __init__(self, model_dir: Path, sample_rate: int = 16000):
        self.sample_rate = sample_rate
        try:
            import sherpa_onnx
        except ImportError as e:
            raise ASRModelLoadError(f"sherpa-onnx 未安装: {e}") from e

        model_dir = Path(model_dir)
        files = {
            "encoder": model_dir / "encoder-epoch-99-avg-1.onnx",
            "decoder": model_dir / "decoder-epoch-99-avg-1.onnx",
            "joiner": model_dir / "joiner-epoch-99-avg-1.onnx",
            "tokens": model_dir / "tokens.txt",
            "bpe_vocab": model_dir / "bpe.vocab",
        }
        missing = [k for k, p in files.items() if not p.exists()]
        if missing:
            raise ASRModelLoadError(
                f"流式模型文件缺失: {model_dir}（缺 {', '.join(missing)}）"
            )
        try:
            self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(files["tokens"]),
                encoder=str(files["encoder"]),
                decoder=str(files["decoder"]),
                joiner=str(files["joiner"]),
                num_threads=2,
                sample_rate=sample_rate,
                feature_dim=80,
                decoding_method="greedy_search",
                modeling_unit="bpe",
                bpe_vocab=str(files["bpe_vocab"]),
                enable_endpoint_detection=False,  # 端点检测 = 按键松开（A3）
            )
        except Exception as e:
            raise ASRModelLoadError(f"流式 zipformer 加载失败: {e}") from e
        logger.info("Streaming ASR loaded: %s", model_dir)

    def create_stream(self):
        return self.recognizer.create_stream()

    def accept(self, stream, samples: np.ndarray):
        """喂一段 PCM float32 [-1,1]，并解码就绪帧。"""
        stream.accept_waveform(self.sample_rate, samples)
        while self.recognizer.is_ready(stream):
            self.recognizer.decode_stream(stream)

    def partial(self, stream) -> str:
        return self.recognizer.get_result(stream).strip()

    def final(self, stream) -> str:
        """流结束（按键松开）：补尾静音 flush → input_finished → 排空解码 → 最终文本。

        流式 transducer（zipformer）需要尾部静音才能 flush 出最后几个字，
        否则「头晕」会被截成「头」（最后一个字说完立刻松开时必然复现）。
        补 500ms 静音实测可完整识别尾部字词。
        """
        self.accept(stream, np.zeros(int(self.sample_rate * 0.5), dtype=np.float32))
        stream.input_finished()
        while self.recognizer.is_ready(stream):
            self.recognizer.decode_stream(stream)
        return self.recognizer.get_result(stream).strip()


def create_streaming_asr(cfg) -> StreamingASR:
    if getattr(cfg, "asr_engine", "sherpa") == "mimo":
        if cfg.asr_sample_rate != 16000:
            raise ASRModelLoadError("MiMo ASR requires 16000 Hz")
        from .mimo_asr import MiMoBufferedASR
        return MiMoBufferedASR(min(cfg.pipeline_max_input_bytes, int(cfg.asr_sample_rate * 2 * cfg.pipeline_max_input_seconds), 480000), cfg.asr_mimo_timeout)
    return StreamingASR(cfg.asr_streaming_model_dir, cfg.asr_sample_rate)
