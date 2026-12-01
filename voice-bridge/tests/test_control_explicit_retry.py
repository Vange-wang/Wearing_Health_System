"""Actual controller worker/provider inspection with inert held-process fakes."""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import sys

import pytest

from service_control.core import ControlCore
from service_control.provider import WindowsProvider
from service_control.paths import ControlPaths
from service_control.checks import result


class ControlledWake:
    def __init__(self, core, now, events, rounds):
        self.core, self.now, self.events, self.rounds = core, now, events, rounds
        self.signal = False
    def set(self): self.signal = True
    def clear(self): self.signal = False
    def wait(self, timeout):
        self.events.append(('wait', self.now[0], timeout, self.signal))
        if self.core.provider.check_count >= self.rounds:
            self.core.exit.set(); return True
        if self.signal: return True
        assert timeout is not None and timeout > 0
        self.now[0] += timeout
        return False


def run_case(tmp_path, mode='dead_handle', *, command='retry', rounds=1,
             setup=None, duplicate=False, history=()):
    now = [200. if mode == 'live_startup_timeout' else 0.]
    events = []

    class Handle:
        def alive(self): return mode != 'dead_handle'
        def verify(self):
            if mode == 'unknown_identity': raise ValueError('synthetic identity failure')
        def close(self): events.append(('close_exact_handle', now[0]))

    class Provider:
        fixture = True
        can_manage = True
        created = WindowsProvider.created
        _inspect = WindowsProvider._inspect
        _attempt_exited = WindowsProvider._attempt_exited
        def __init__(self, paths):
            self.paths = paths; self.voice_dir = tmp_path; self.entry = tmp_path/'control_service.py'
            self.records = []; self.listeners = []; self.observed = {}
            self.check_count = 0; self.starts = {}; self.stop_count = {}; self.launched = False
            self.cfg = NS(tts_primary='edge', tts_probe_interval_s=60)
            self.groups = {'voice': dict(handle=Handle(), pid=900001, created_at=1,
                                         started_at=0, ledger_saved=True)}
            if mode in ('dead_launcher', 'binding_pending'):
                self.groups['voice'] = dict(launcher=NS(poll=lambda: 1 if mode == 'dead_launcher' else None),
                                            attempt_id='synthetic', started_at=0)
            if mode == 'port_conflict':
                self.listeners = [dict(LocalPort=8710, OwningProcess=900002)]
        def _executable(self, role): return Path(sys.executable)
        def _stage(self, text): pass
        def _bind_created(self, role, group): return False
        def _save(self): events.append(('persist_cleanup', now[0]))
        def persist_recovery(self):
            events.append(('persist_recovery', now[0], list(self.recovery_history.get('voice', []))))
        def begin(self): self.check_count += 1
        def inspect(self, name):
            if name == 'voice' and not self.launched:
                value = self._inspect(name)
                events.append(('inspect', now[0], value['state'], value.get('lifecycle')))
                return value
            return result('READY', 'synthetic healthy', lifecycle='HEALTHY_REUSED', owner='reused')
        def stop(self, name):
            events.append(('stop', now[0])); self.stop_count[name] = self.stop_count.get(name, 0)+1
            WindowsProvider.stop(self, name)
        def start(self, name):
            if not self.start_permitted(self.intent_generation()):
                events.append(('start_blocked_by_stop', now[0]))
                return result('STOPPED', 'stopped', lifecycle='ABSENT')
            self.launched = True; events.append(('start', now[0]))
            self.starts[name] = self.starts.get(name, 0)+1
            return result('READY', 'synthetic launched', lifecycle='HEALTHY_CREATED', owner='created')
        def created_summary(self): return []
        def dependencies(self, voice): return {}

    provider = Provider(ControlPaths(tmp_path, tmp_path/'control', 'fixture'))
    core = ControlCore(provider.paths, provider, clock=lambda: now[0], wall=lambda: 1796130900+now[0])
    core.recoveries['voice'] = list(history)
    core.wake = ControlledWake(core, now, events, rounds)
    if setup: setup(core, provider, events, now)
    if command:
        request = dict(request_id='synthetic-'+mode, command=command)
        assert core.dispatch(request)['accepted']
        if duplicate:
            assert core.dispatch(request)['accepted']
            alias = core.dispatch(dict(request_id='synthetic-alias', command='retry'))
            assert alias['accepted'] and alias['coalesced']
    with patch('service_control.provider.inventory', return_value=([], [])), \
         patch('service_control.provider.selected_voice_health', return_value=None):
        core.worker()
    return core, provider, events, now


@pytest.mark.parametrize('mode', ['dead_handle', 'dead_launcher'])
def test_retry_of_confirmed_dead_owned_process_starts_in_same_operation(tmp_path, mode):
    core, provider, events, now = run_case(tmp_path, mode, rounds=2)
    assert [e for e in events if e[0] == 'start'] == [('start', 0.)]
    assert core.recoveries['voice'] == []
    assert core.completed_seq == 1 and core.active_operation is None
    assert [e[0] for e in events].index('persist_recovery') < [e[0] for e in events].index('stop')


@pytest.mark.parametrize('command', [None, 'ensure'])
def test_automatic_and_ensure_keep_existing_two_observation_policy(tmp_path, command):
    core, provider, events, now = run_case(tmp_path, command=command, rounds=2)
    assert [e for e in events if e[0] == 'start'] == [('start', 60.)]
    assert core.recoveries['voice'] == [60.]


@pytest.mark.parametrize('mode', ['unknown_identity', 'port_conflict', 'binding_pending', 'live_startup_timeout'])
def test_retry_does_not_restart_unproven_or_live_starting_process(tmp_path, mode):
    core, provider, events, now = run_case(tmp_path, mode)
    assert not [e for e in events if e[0] in ('stop', 'start')]
    assert core.recoveries['voice'] == []


@pytest.mark.parametrize('owner', ['reused', 'external', 'unknown', 'absent'])
def test_retry_fast_path_requires_created_owner_evidence(tmp_path, owner):
    def setup(core, provider, events, now):
        original = provider.inspect
        def inspect(name):
            if name == 'voice': return result('FAILED', 'synthetic unsupported ownership', lifecycle='ABSENT', owner=owner)
            return original(name)
        provider.inspect = inspect
    core, provider, events, now = run_case(tmp_path, setup=setup)
    assert not [e for e in events if e[0] in ('stop', 'start')]


def test_explicit_retry_keeps_automatic_history_and_one_attempt(tmp_path):
    core, provider, events, now = run_case(tmp_path, duplicate=True, history=(-20., -10.))
    assert [e for e in events if e[0] == 'start'] == [('start', 0.)]
    assert core.recoveries['voice'] == [-20., -10.]
    assert core.request_seq == 1 and provider.starts['voice'] == 1


def test_failed_recovery_persistence_prevents_stop_and_start(tmp_path):
    def setup(core, provider, events, now):
        def fail(): events.append(('persist_failed', now[0])); raise OSError('synthetic write failure')
        provider.persist_recovery = fail
    core, provider, events, now = run_case(tmp_path, setup=setup)
    assert ('persist_failed', 0.) in events
    assert not [e for e in events if e[0] in ('stop', 'start')]


def test_failed_safe_cleanup_prevents_start(tmp_path):
    def setup(core, provider, events, now):
        def fail(name): events.append(('safe_stop_failed', now[0])); raise ValueError('synthetic revalidation failure')
        provider.stop = fail
    core, provider, events, now = run_case(tmp_path, setup=setup)
    assert ('safe_stop_failed', 0.) in events
    assert not [e for e in events if e[0] == 'start']


def test_stop_during_persistence_blocks_old_operation_launch(tmp_path):
    def setup(core, provider, events, now):
        original = provider.persist_recovery
        def persist():
            original()
            core.dispatch(dict(request_id='stop-race', command='status'))
            assert core.dispatch(dict(request_id='stop-race', command='stop'))['accepted']
        provider.persist_recovery = persist
    core, provider, events, now = run_case(tmp_path, setup=setup)
    assert ('start_blocked_by_stop', 0.) in events
    assert not [e for e in events if e[0] == 'start']


def test_manual_cooldown_remains_persisted(tmp_path):
    core, provider, events, now = run_case(tmp_path)
    assert provider.starts.get('voice') == 1
    now[0] = 4.99
    assert not core.dispatch(dict(request_id='too-soon', command='retry'))['accepted']
    now[0] = 5.
    assert core.dispatch(dict(request_id='after-cooldown', command='retry'))['accepted']


def test_stopped_mode_rejects_retry(tmp_path):
    core, provider, events, now = run_case(tmp_path)
    core.dispatch(dict(request_id='stop', command='status'))
    assert core.dispatch(dict(request_id='stop', command='stop'))['accepted']
    assert not core.dispatch(dict(request_id='retry-stopped', command='retry'))['accepted']
