"""Real lifecycle loops, fake transports; never touches workstation networking."""
import sys
import threading
from types import SimpleNamespace as NS

import pytest

from app.discovery_udp import DiscoveryService
from service_control import discovery


class TickStop:
    def __init__(self, limit=8):
        self.stopped = False
        self.waits = []
        self.limit = limit
    def is_set(self): return self.stopped
    def set(self): self.stopped = True
    def clear(self): self.stopped = False
    def wait(self, delay):
        self.waits.append(delay)
        if len(self.waits) >= self.limit: self.set()
        return self.stopped


@pytest.mark.parametrize("failure", ["construct", "register", "not_running"])
def test_mdns_transient_publication_recovers(monkeypatch, failure):
    calls = []
    stop = TickStop(3)
    class NotRunningException(Exception): pass
    class ZC:
        def __init__(self, **kw):
            calls.append("construct")
            if failure == "construct" and calls.count("construct") == 1: raise OSError()
        def register_service(self, info):
            calls.append("register")
            if calls.count("register") == 1:
                if failure == "register": raise OSError()
                if failure == "not_running": raise NotRunningException()
        def unregister_service(self, info): calls.append("unregister")
        def close(self): calls.append("close")
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=lambda *a, **kw: object(), NotRunningException=NotRunningException))
    monkeypatch.setattr(discovery, "adapters", lambda: [dict(address="192.0.2.10", index=1, physical=True, up=True)])
    discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), stop)
    assert calls.count("construct") == 2
    assert calls.count("close") == (1 if failure == "construct" else 2)
    assert stop.waits == [5, 5, 5]


def test_mdns_failed_close_does_not_create_second_instance(monkeypatch):
    calls = []
    class ZC:
        def __init__(self, **kw): calls.append("construct")
        def register_service(self, info): raise OSError("synthetic register failure")
        def unregister_service(self, info): pass
        def close(self): calls.append("close"); raise OSError("synthetic close failure")
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=lambda *a, **kw: object()))
    monkeypatch.setattr(discovery, "adapters", lambda: [dict(address="192.0.2.10", index=1, physical=True, up=True)])
    with pytest.raises(OSError): discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), TickStop(3))
    assert calls.count("construct") == 1


def test_mdns_stop_during_constructor_does_not_register(monkeypatch):
    calls = []
    stop = TickStop()
    class ZC:
        def __init__(self, **kw): stop.set()
        def register_service(self, info): calls.append("register")
        def unregister_service(self, info): calls.append("unregister")
        def close(self): calls.append("close")
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=lambda *a, **kw: object()))
    monkeypatch.setattr(discovery, "adapters", lambda: [dict(address="192.0.2.10", index=1, physical=True, up=True)])
    discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), stop)
    assert calls == ["close"]


class FakeSocket:
    def __init__(self, *, bind_error=False, recv_error=False, closed=None):
        self.bind_error, self.recv_error = bind_error, recv_error
        self.closed = 0
    def setsockopt(self, *args): pass
    def bind(self, *args):
        if self.bind_error: raise OSError("synthetic bind error")
    def setblocking(self, value): pass
    def recvfrom(self, n):
        if self.recv_error: raise OSError("synthetic network error")
        raise BlockingIOError()
    def close(self): self.closed += 1


def make_service(factory):
    responder = NS(refresh_interface=lambda: None, count=lambda name: None, status=lambda: {})
    return DiscoveryService(responder, socket_factory=factory)


def run_worker(service):
    """Drive the public owner entry, with deterministic fake wait cadence."""
    service.start()
    assert service.thread is not None
    service.thread.join(1)
    assert not service.thread.is_alive()


@pytest.mark.parametrize("failure", ["create", "bind", "recv"])
def test_udp_recovers_in_single_owner(failure):
    sockets = []
    attempts = []
    def factory(*args):
        attempts.append(True)
        if failure == "create" and len(attempts) == 1: raise OSError()
        sock = FakeSocket(bind_error=failure == "bind" and len(attempts) == 1,
                          recv_error=failure == "recv" and len(attempts) == 1)
        sockets.append(sock)
        return sock
    service = make_service(factory)
    service.stop_event = TickStop(6)
    run_worker(service)
    assert len(attempts) == 2
    assert all(sock.closed == 1 for sock in sockets)
    assert 1 in service.stop_event.waits
    assert service.state == "STOPPED"


def test_udp_repeated_recv_failure_backoff_does_not_reset_on_bind():
    sockets = []
    def factory(*args):
        sock = FakeSocket(recv_error=True); sockets.append(sock); return sock
    service = make_service(factory)
    service.stop_event = TickStop(9)
    run_worker(service)
    assert [v for v in service.stop_event.waits if v != .1] == [1, 2, 5, 5]
    assert all(sock.closed == 1 for sock in sockets)


def test_udp_stop_after_socket_creation_closes_late_socket():
    sock = FakeSocket()
    service = None
    def factory(*args): service.stop_event.set(); return sock
    service = make_service(factory)
    run_worker(service)
    assert sock.closed == 1
    assert service.socket is None and service.state == "STOPPED"


def test_udp_programming_error_is_failed_and_not_retried():
    sock = FakeSocket()
    service = make_service(lambda *args: sock)
    def broken(): raise RuntimeError("synthetic programming failure")
    service.responder.refresh_interface = broken
    service.stop_event = TickStop()
    run_worker(service)
    assert service.state == "WORKER_FAILED"
    assert sock.closed == 1
    assert service.stop_event.waits == [.1]


def test_udp_start_is_idempotent_and_can_start_after_close():
    opened = threading.Event()
    sockets = []
    def factory(*args):
        sock = FakeSocket(); sockets.append(sock); opened.set(); return sock
    service = make_service(factory)
    try:
        service.start(); assert opened.wait(1)
        first = service.thread
        service.start()
        assert service.thread is first and len(sockets) == 1
        service.close()
        assert service.state == "STOPPED" and sockets[0].closed == 1
        opened.clear()
        service.start(); assert opened.wait(1)
        assert service.thread is not first and len(sockets) == 2
    finally: service.close()


@pytest.mark.parametrize("winerror", [10040, 10054, 10052])
def test_udp_ignorable_datagrams_do_not_request_rebuild(winerror):
    class Sock(FakeSocket):
        def recvfrom(self, n):
            error = OSError("synthetic datagram error"); error.winerror = winerror; raise error
    sock = Sock()
    service = make_service(lambda *args: sock)
    service.stop_event = TickStop(3)
    run_worker(service)
    assert all(v == .1 for v in service.stop_event.waits)
    assert sock.closed == 1


@pytest.mark.parametrize("valid_packet", [False, True])
def test_udp_only_accepted_request_resets_backoff(valid_packet):
    sockets = []
    class TrafficSocket(FakeSocket):
        def __init__(self):
            super().__init__()
            self.events = [(b"packet", ("192.0.2.11", 8711)), BlockingIOError(), OSError()]
        def recvfrom(self, n):
            event = self.events.pop(0) if self.events else BlockingIOError()
            if isinstance(event, Exception): raise event
            return event
        def sendto(self, response, source): return len(response)
    def factory(*args):
        sock = TrafficSocket() if len(sockets) == 2 else FakeSocket(recv_error=len(sockets) < 2)
        sockets.append(sock)
        return sock
    service = make_service(factory)
    service.responder.reply = lambda packet, source: b"reply" if valid_packet else None
    service.stop_event = TickStop(10)
    run_worker(service)
    assert [v for v in service.stop_event.waits if v != .1] == [1, 2, 1 if valid_packet else 5]
    assert all(sock.closed == 1 for sock in sockets)


def test_udp_close_failure_stops_recovery_and_explicit_restart():
    class BadClose(FakeSocket):
        def close(self): self.closed += 1; raise OSError("synthetic close failure")
    sockets = []
    def factory(*args):
        sock = BadClose(recv_error=True); sockets.append(sock); return sock
    service = make_service(factory)
    service.stop_event = TickStop()
    run_worker(service)
    assert service.state == "CLOSE_FAILED"
    assert len(sockets) == 1 and service.socket is sockets[0]
    service.start()
    assert len(sockets) == 1 and service.state == "CLOSE_FAILED"


def test_udp_stop_while_factory_blocked_never_reports_stopped_early():
    entered, release = threading.Event(), threading.Event()
    sock = FakeSocket()
    calls = []
    def factory(*args):
        calls.append(True); entered.set()
        assert release.wait(3)
        return sock
    service = make_service(factory)
    try:
        service.start(); assert entered.wait(1)
        worker = service.thread
        service.close()
        assert service.state == "STOP_PENDING"
        assert service.status()["listener"] == "STOP_PENDING"
        service.start()
        assert service.thread is worker and len(calls) == 1
        release.set(); worker.join(1)
        assert not worker.is_alive()
        assert service.state == "STOPPED" and sock.closed == 1
    finally:
        release.set(); service.close()


def test_udp_stop_during_bind_closes_without_polling():
    sock = FakeSocket()
    service = make_service(lambda *args: sock)
    sock.bind = lambda *args: service.stop_event.set()
    def unexpected(): raise AssertionError("must not poll after stop")
    service.responder.refresh_interface = unexpected
    run_worker(service)
    assert sock.closed == 1 and service.state == "STOPPED"


def test_mdns_network_late_and_changed_closes_old_before_new(monkeypatch):
    calls = []
    addresses = iter([None, "192.0.2.10", None, "192.0.2.20"])
    class ZC:
        def __init__(self, **kw): self.address = kw["interfaces"][0]; calls.append(("construct", self.address))
        def register_service(self, info): calls.append(("register", self.address))
        def unregister_service(self, info): calls.append(("unregister", self.address))
        def close(self): calls.append(("close", self.address))
    def adapters():
        address = next(addresses)
        return [] if address is None else [dict(address=address, index=1, physical=True, up=True)]
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=lambda *a, **kw: object()))
    monkeypatch.setattr(discovery, "adapters", adapters)
    stop = TickStop(4)
    discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), stop)
    assert calls == [(action, address) for address in ("192.0.2.10", "192.0.2.20")
                     for action in ("construct", "register", "unregister", "close")]
    assert stop.waits == [5] * 4


@pytest.mark.parametrize("stage", ["info", "register"])
def test_mdns_stop_before_or_during_publish_retires(monkeypatch, stage):
    calls = []
    stop = TickStop()
    class ZC:
        def __init__(self, **kw): calls.append("construct")
        def register_service(self, info): calls.append("register"); stop.set()
        def unregister_service(self, info): calls.append("unregister")
        def close(self): calls.append("close")
    def info(*args, **kwargs):
        if stage == "info": stop.set()
        return object()
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=info))
    monkeypatch.setattr(discovery, "adapters", lambda: [dict(address="192.0.2.10", index=1, physical=True, up=True)])
    discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), stop)
    assert calls == ["construct"] + (["register"] if stage == "register" else []) + ["unregister", "close"]


def test_mdns_unknown_error_is_not_retried(monkeypatch):
    calls = []
    class ZC:
        def __init__(self, **kw): calls.append("construct")
        def register_service(self, info): raise RuntimeError("synthetic programming error")
        def unregister_service(self, info): calls.append("unregister")
        def close(self): calls.append("close")
    monkeypatch.setitem(sys.modules, "zeroconf", NS(Zeroconf=ZC, ServiceInfo=lambda *a, **kw: object()))
    monkeypatch.setattr(discovery, "adapters", lambda: [dict(address="192.0.2.10", index=1, physical=True, up=True)])
    with pytest.raises(RuntimeError):
        discovery.advertise(NS(settings=NS(read_text=lambda **kw: "{}")), TickStop())
    assert calls == ["construct", "unregister", "close"]
