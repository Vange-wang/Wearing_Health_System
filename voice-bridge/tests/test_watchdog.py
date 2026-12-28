"""The legacy entry now delegates all ownership decisions to service_control."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from service_control import launch, processes, provider, windows
from service_control.core import ControlCore
from service_control.identity import component_identity
from service_control.paths import ControlPaths


WATCHDOG_PATH = Path(__file__).resolve().parent.parent / "voice-bridge-watchdog.pyw"


def _process_fixture(tmp_path):
    base = tmp_path / "project with spaces"
    script = base / "mdns_advertise.py"
    python = base / "venv" / "Scripts" / "python.exe"
    record = {
        "ProcessId": 321, "CreatedAt": 12345, "UserSid": "fixture",
        "ExecutablePath": str(python),
        "CommandLine": f'"{python}" "{script}"',
    }
    return script, python, record


def test_mdns_match_requires_verified_command_line_and_executable(tmp_path):
    script, python, record = _process_fixture(tmp_path)

    def inspect(row):
        return component_identity([row], set(), script, python, sid="fixture")

    assert inspect({"ProcessId": 10, "Name": "python.exe", "CommandLine": None})["state"] == "UNKNOWN"
    good = inspect(record)
    assert good["state"] == "VERIFIED" and good["pid"] == 321
    assert inspect(dict(record, CommandLine=f'"{python}" "{script}.bak"'))["state"] == "ABSENT"
    assert inspect(dict(record, ExecutablePath=str(tmp_path / "other.exe")))["state"] == "ABSENT"
    assert inspect(dict(record, CreatedAt=None))["state"] == "UNKNOWN"
    assert inspect(dict(record, UserSid="other"))["state"] == "UNKNOWN"


def test_verified_pid_must_match_record_pid_command_and_executable(tmp_path, monkeypatch):
    script, python, record = _process_fixture(tmp_path)
    paths = ControlPaths(tmp_path, tmp_path, "fixture")
    monkeypatch.setattr(processes, "peer_record", lambda pid: [record])
    assert processes.verify_peer(321, paths, script, python) == record
    for pid, expected_script, exe in (
        (999, script, python), (321, script.with_suffix(".bak"), python),
        (321, script, tmp_path / "other.exe"),
    ):
        with pytest.raises(ValueError, match="identity unverified"):
            processes.verify_peer(pid, paths, expected_script, exe)
    with pytest.raises(ValueError, match="arguments differ"):
        processes.verify_peer(321, paths, script, python, required_args=["--check-once"])


def test_rotating_logger_has_fixed_limits(tmp_path, monkeypatch):
    # Enter the real logger setup. Never launch a manager or alter desktop ACLs.
    paths = ControlPaths(tmp_path, tmp_path / "logs", "fixture")
    monkeypatch.setattr(launch, "control_paths", lambda args: paths)
    monkeypatch.setattr(windows, "Security", Mock())
    monkeypatch.setattr(provider, "WindowsProvider", lambda paths: object())
    local = logging.Logger("isolated-control")
    original = logging.getLogger
    monkeypatch.setattr(logging, "getLogger", lambda name=None:
                        local if name == "voice-control" else original(name))

    def build_core(paths, unused):
        def run(**kwargs):
            handlers = [h for h in local.handlers if isinstance(h, RotatingFileHandler)]
            assert len(handlers) == 1
            handler = handlers[0]
            assert handler.maxBytes == 1024 * 1024
            assert handler.backupCount == 3
            assert handler.encoding.lower() == "utf-8"
            for _ in range(6):
                local.info("x" * (handler.maxBytes // 2 + 1))
            return 0
        return SimpleNamespace(run=run)

    monkeypatch.setattr("service_control.core.ControlCore", build_core)
    assert launch.main(["--core"]) == 0
    assert sorted(p.name for p in paths.state_dir.iterdir()) == [
        "control.log", "control.log.1", "control.log.2", "control.log.3"]
    assert all(p.stat().st_size <= 1024 * 1024 for p in paths.state_dir.iterdir())
    assert local.handlers[0].stream is None


def test_repeated_checks_do_not_launch_duplicate_mdns(tmp_path):
    class FakeProvider:
        def __init__(self):
            self.start = Mock(return_value={"state": "READY", "lifecycle": "HEALTHY_CREATED"})
            self.running = True

        def inspect(self, name):
            assert name == "mdns"
            if self.running or self.start.called:
                return {"state": "READY", "lifecycle": "HEALTHY_REUSED"}
            return {"state": "FAILED", "lifecycle": "ABSENT"}

        def created(self, name):
            return False

    fake = FakeProvider()
    core = ControlCore(ControlPaths(tmp_path, tmp_path, "fixture"), fake)
    core.enabled = True
    for _ in range(2):
        assert core.check_component("mdns")["state"] == "READY"
    fake.start.assert_not_called()
    fake.running = False
    for _ in range(2):
        assert core.check_component("mdns")["state"] == "READY"
    fake.start.assert_called_once_with("mdns")


@pytest.mark.parametrize("args,expected", [([], []), (["--check-once"], ["--check-once"])])
def test_legacy_watchdog_forwards_to_single_controller(monkeypatch, args, expected):
    main = Mock(return_value=7)
    monkeypatch.setattr(launch, "main", main)
    monkeypatch.setattr(sys, "argv", [str(WATCHDOG_PATH), *args])
    with pytest.raises(SystemExit) as exit_status:
        runpy.run_path(str(WATCHDOG_PATH), run_name="__main__")
    assert exit_status.value.code == 7
    main.assert_called_once_with(expected)
