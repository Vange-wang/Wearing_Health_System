"""Check constructor arguments without downloading or loading an ASR model."""
import sys
from types import SimpleNamespace

import pytest

from app import asr


@pytest.mark.parametrize("available,expected", [(1, 1), (2, 2), (4, 2), (7, 2), (8, 4), (16, 4), (32, 4)])
def test_sensevoice_cpu_budget_preserves_other_recognizer_settings(monkeypatch, tmp_path, available, expected):
    for name in ("model.int8.onnx", "tokens.txt"):
        (tmp_path / name).touch()
    monkeypatch.setattr(asr, "_available_cpus", lambda: available, raising=False)
    options = {}
    fake = SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_sense_voice=lambda **kwargs: options.update(kwargs)))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake)
    asr.SherpaOnnxASR(tmp_path)
    assert options == dict(model=str(tmp_path / "model.int8.onnx"),
                           tokens=str(tmp_path / "tokens.txt"),
                           use_itn=True, num_threads=expected, debug=False)
