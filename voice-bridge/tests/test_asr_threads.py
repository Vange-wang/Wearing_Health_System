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

def test_paraformer_only_on_v2(monkeypatch,tmp_path):
    from app import config,turn_asr
    from pathlib import Path
    home=tmp_path/'models'/'box-paraformer-v1'
    home.mkdir(parents=True)
    monkeypatch.setattr(config,'BASE_DIR',tmp_path)
    fake=object()
    for mode in ['configured','sensevoice']:
        old=object.__new__(asr.SherpaOnnxASR)
        assert turn_asr.select_turn_asr(SimpleNamespace(voice_v2_asr_engine=mode),old) is old
    cfg=SimpleNamespace(voice_v2_asr_engine='paraformer')
    with pytest.raises(asr.ASRModelLoadError):
        turn_asr.select_turn_asr(cfg,fake)
    for name in ('tokens.txt','model.int8.onnx'):
        (home/name).touch()
    options={}
    def create(**kw):
        options.update(kw)
        return fake
    monkeypatch.setattr(asr,'_available_cpus',lambda:12)
    monkeypatch.setitem(sys.modules,'sherpa_onnx',SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_paraformer=create)))
    engine=turn_asr.select_turn_asr(cfg,old)
    assert type(engine) is asr.ParaformerASR and engine.recognizer is fake
    assert options==dict(paraformer=str(home/'model.int8.onnx'),tokens=str(home/'tokens.txt'),num_threads=4,debug=False)
    assert turn_asr.TurnASR(engine).provider is engine
    assert turn_asr.select_turn_asr(cfg,engine) is engine
    assert asr.ParaformerASR.model=='box-paraformer-v1'
    monkeypatch.setattr(asr,'_available_cpus',lambda:16)
    assert asr.ParaformerASR().recognizer is fake
    assert options['num_threads']==6

def test_paraformer_single_decode_preserves_raw_hypothesis():
    import asyncio
    import numpy as np
    from app.turn_asr import TurnASR
    provider=object.__new__(asr.ParaformerASR)
    calls=[]
    class Speech:
        def create_stream(self):return self
        def accept_waveform(self,sample_rate,x):
            assert sample_rate==16000 and np.all(x==0.25)
            calls.append(x)
        def decode_stream(self,s):
            assert s is self
            calls.append('decode')
        result=SimpleNamespace(text='单开一号设备')
    provider.recognizer=Speech()
    recognizer=TurnASR(provider)
    assert asyncio.run(recognizer.recognize(b'\x00\x20'*16000))=='单开一号设备'
    for audio in [b'',b'\0'*1000,b'\1\0'*100,b'\1\0'*240001]:
        with pytest.raises(asr.ASRError):asyncio.run(recognizer.recognize(audio))
    assert len(calls)==2 and calls[-1]=='decode' and not calls[0].any()

def test_real_paraformer_selection():
    from app import config,turn_asr
    from pathlib import Path
    cfg=config.load_config()
    if cfg.voice_v2_asr_engine!='paraformer':
        # Respect legacy installations that do not install the optional V2 model.
        assert cfg.voice_v2_asr_engine in ('mimo','configured','sensevoice')
        return
    engine=turn_asr.select_turn_asr(cfg,None)
    assert engine.model=='box-paraformer-v1'
    assert engine.recognizer is not None

def test_paraformer_rejects_unknown_engine():
    from app.turn_asr import select_turn_asr
    with pytest.raises(ValueError):
        select_turn_asr(SimpleNamespace(voice_v2_asr_engine='invalid'),None)
