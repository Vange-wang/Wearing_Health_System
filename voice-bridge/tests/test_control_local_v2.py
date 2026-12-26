"""Control-plane-only checks. No engine, credentials or service process needed."""
from types import SimpleNamespace as NS
import time
import pytest
from service_control import observations, provider
from service_control.checks import voice_health
from service_control.paths import ControlPaths
from service_control.state import SnapshotReader, atomic_json


def healthy(engine, *, v2=True, stamp=100):
    tts=dict(configured_primary=engine, active_engine=engine, last_probe_ok=True, last_probe_ts=stamp)
    if not v2:
        return dict(status='ok', device_auth='ok', asr='ready', tts=tts)
    return dict(protocol='voice-v2', process_alive=True, ready=True, status='ok',
                providers=dict(asr=dict(initialized=True), llm=dict(initialized=True),
                               tts=dict(initialized=True, **tts)))


def config(local='piper', enabled=True, primary='edge'):
    return NS(voice_v2_enabled=enabled, voice_v2_local_voice=local, tts_primary=primary,
              tts_probe_interval_s=300)


@pytest.mark.parametrize('local,enabled,primary,active,v2,ready', [
    ('piper',True,'edge','piper',True,True), ('melo',True,'edge','melo',True,False),
    ('melo',True,'edge','edge',True,True), ('off',True,'edge','edge',True,True),
    ('melo',True,'edge','piper',True,False), ('off',True,'edge','melo',True,False),
    ('melo',True,'mimo','melo',True,False), ('melo',False,'edge','melo',True,False),
    ('melo',False,'edge','melo',False,False), ('melo',True,'edge','edge',False,False),
    ('melo',True,'edge','mimo',True,False), ('other',True,'edge','other',True,False),
    ('melo',True,'mimo','mimo',True,True), ('off',False,'edge','edge',False,True)])
def test_local_voice_only_in_explicit_v2_config(local,enabled,primary,active,v2,ready):
    cfg=config(local,enabled,primary)
    result=voice_health(healthy(active,v2=v2),primary,300,now=101,cfg=cfg)
    assert (result['state']=='READY') is ready
    if ready:
        assert result['tts']['configured_primary']==result['tts']['active_engine']==active


@pytest.mark.parametrize('field,value', [('last_probe_ok',False),('last_probe_ok',1),
    ('last_probe_ts',-1),('last_probe_ts',200),('last_probe_ts',float('nan')),
    ('initialized',False),('configured_primary','mimo'),('active_engine','melo')])
def test_local_probe_stays_strict(field,value):
    body=healthy('piper')
    assert voice_health(body,'edge',300,now=431,cfg=config())['state']!='READY'
    body['providers']['tts'][field]=value
    assert voice_health(body,'edge',300,now=101,cfg=config())['state']!='READY'


def write_config(tmp_path, local='piper', primary='edge', enabled='true'):
    directory=tmp_path/'voice-bridge'
    directory.mkdir(exist_ok=True)
    path=directory/'config.yaml'
    path.write_text(f'tts:\n  primary: {primary}\nvoice_v2:\n  enabled: {enabled}\n  local_voice: {local}\n',encoding='utf-8')
    return path


def test_manager_refreshes_local_loopback_and_lan_without_reloading_credentials(tmp_path,monkeypatch):
    paths=ControlPaths(tmp_path,tmp_path/'state','test-sid')
    manager=provider.WindowsProvider(paths)
    manager.cfg=config('off', False)
    manager.ledger_loaded=True
    monkeypatch.setattr(manager,'_receipt',lambda:False)
    monkeypatch.setattr(provider,'inventory',lambda:([],[]))
    monkeypatch.setattr(provider,'component_identity',lambda *a,**kw:dict(state='VERIFIED',pid=1))
    request=lambda *a:healthy('piper',stamp=time.time())
    monkeypatch.setattr(provider,'selected_voice_health',request)
    monkeypatch.setattr(observations,'selected_voice_health',request)
    monkeypatch.setattr(observations,'adapters',lambda:[dict(address='192.0.2.8',index=2,physical=True,up=True)])
    monkeypatch.setattr(observations,'mdns_observation',lambda address:dict(state='READY'))
    monkeypatch.setattr(observations,'get_json',lambda *a,**kw:None)
    manager.cfg.llm_api_key=manager.cfg.lightweight_api_key=manager.cfg.device_token=lambda:None
    manager.cfg.user_profile_path=manager.cfg.memory_file_path=tmp_path/'nothing'
    manager.cfg.llm_api_server_url=manager.cfg.memory_api_url=''
    for choice,expected in [('piper','READY'),('off','DEGRADED')]:
        path=write_config(tmp_path,choice)
        assert provider.public_tts_expectation(path)==('edge',300)
        assert manager.begin() is None and manager.cfg.voice_v2_local_voice==choice
        voice=manager._inspect('voice')
        assert voice['state']==expected
        assert observations.observe_dependencies(manager.cfg,paths,voice)['discovery']['state']==expected
    path.write_text('tts:\n  primary: edge\n',encoding='utf-8')
    assert manager.begin() is None and manager.cfg.voice_v2_enabled is False
    assert manager.cfg.voice_v2_local_voice=='off'


def test_snapshot_rechecks_current_matching_local_config(tmp_path):
    path=tmp_path/'state.json'
    proof=voice_health(healthy('piper'),'edge',300,now=100,cfg=config())
    voice=dict(proof,last_check_at=100)
    components=dict(voice=voice,discovery=dict(state='READY',last_check_at=100))
    identity=dict(core_instance_id='a'*32,core_pid=1,core_created_at=50)
    state=dict(schema_version=1,snapshot_seq=1,project_root=str(tmp_path.resolve()),user_sid='sid',
               updated_at=100,overall='READY',components=components,**identity)
    reader=SnapshotReader(tmp_path,'sid')
    reader.verify_identity(identity)
    atomic_json(path,state)
    for local,primary,enabled,expected in [('piper','edge','true','READY'),('melo','edge','true','UNKNOWN'),
        ('off','edge','true','UNKNOWN'),('piper','mimo','true','UNKNOWN'),('piper','edge','false','UNKNOWN')]:
        write_config(tmp_path,local,primary,enabled)
        assert reader.read(path,now=101)['overall']==expected
    write_config(tmp_path)
    voice['tts'].update(configured_primary='edge',active_engine='edge')
    atomic_json(path,state)
    assert reader.read(path,now=101)['overall']=='UNKNOWN'
    voice['tts'].update(configured_primary='piper',active_engine='piper')
    voice.pop('protocol')
    components.update({k:dict(state='READY',last_check_at=100) for k in ('hermes','memory','memory_read')})
    atomic_json(path,state)
    assert reader.read(path,now=101)['overall']=='UNKNOWN'
