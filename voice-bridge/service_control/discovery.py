"""Selected physical-interface advertising with explicit old-ad removal."""
import json
import logging
import socket
import subprocess
from .checks import choose_lan
from .processes import adapters

logger = logging.getLogger("voice-control.mdns")


def advertise(paths, stop):
    import zeroconf
    Zeroconf, ServiceInfo = zeroconf.Zeroconf, zeroconf.ServiceInfo
    recoverable = (OSError,)
    not_running = getattr(zeroconf, 'NotRunningException', None)
    if isinstance(not_running, type) and issubclass(not_running, Exception):
        recoverable += (not_running,)
    zc = info = old_address = None
    def retire():
        nonlocal zc, info, old_address
        old, published = zc, info
        zc = info = old_address = None
        if old is not None:
            try:
                if published is not None:
                    try: old.unregister_service(published)
                    except recoverable:
                        logger.warning('mdns transient failure stage=unregister')
            finally:
                # A failed close escapes: never publish a second live owner.
                old.close()
    try:
        while not stop.is_set():
            try:
                selection=json.loads(paths.settings.read_text(encoding="utf-8")).get("interface_index")
                if type(selection) is not int:selection=None
            except (OSError,ValueError,AttributeError):selection=None
            try:
                selected=choose_lan(adapters(),selection)
                address=selected.get("selected",{}).get("address")
            except subprocess.TimeoutExpired:
                # A transient native query timeout says nothing about whether
                # the previously advertised physical interface disappeared.
                # Keep that advertisement; never convert this into readiness.
                logger.warning("mdns transient failure stage=adapters category=TimeoutExpired")
                stop.wait(5)
                continue
            except (OSError,ValueError):address=None
            if address != old_address:
                retire()
                if address:
                    try:
                        zc=Zeroconf(interfaces=[address])
                        if stop.is_set(): break
                        info=ServiceInfo("_voicebridge._tcp.local.","voicebridge._voicebridge._tcp.local.",
                                         addresses=[socket.inet_aton(address)],port=8710,server="voicebridge.local.",
                                         properties={b"app":b"voice-bridge"})
                        if stop.is_set(): break
                        zc.register_service(info)
                        if not stop.is_set(): old_address=address
                    except recoverable as error:
                        logger.warning('mdns transient failure stage=publish category=%s', type(error).__name__)
                        retire()
            stop.wait(5)  # original mDNS network-change cadence; no voice dependency
    finally:
        retire()
