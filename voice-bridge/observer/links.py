"""Local panel only. One exchange for all visible clients. No voice worker calls."""
import ipaddress
import secrets
import socket
import struct
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from app.box_nodes import Nodes

REQUEST = struct.Struct("!32sQIB")
READ, REPLY = b"BXREAD01", b"BXNODE01"


def endpoint(body):
    try:
        if not body["ready"] or body["box_link"]["state"] != "READY":
            return None
        d = body["discovery_udp"]
        if d["authenticated_peer_age_s"] > 100:
            return None
        net = ipaddress.IPv4Network(d["selected_subnet"]["network"])
        peer = ipaddress.IPv4Address(d["authenticated_peer_ipv4"])
        local = ipaddress.IPv4Address(d["selected_subnet"]["address"])
        if peer != local and peer in net and local in net and peer.is_private and not peer.is_loopback:
            return str(local), str(peer), body["pc_instance"]
    except (KeyError, TypeError, ValueError):
        pass
    return None


class Links:
    def __init__(self, token, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Condition()
        self.target = self.sample = self.queued = None
        self.expire = self.visible = 0
        self.notice = ("",0)
        self.awaiting = None
        self.cipher = None
        if token:
            key = HKDF(hashes.SHA256(),32,b"box-panel-v1",b"status-control").derive(token.encode())
            self.cipher = AESGCM(key)

    def route(self, body):
        target = endpoint(body)
        with self.lock:
            if target != self.target:
                self.sample = self.queued = self.awaiting = None
                self.notice = ("",0)
            self.target = target
            self.expire = self.clock()+5
            self.lock.notify()

    def fresh(self, now):
        return self.target and self.sample and now < self.expire and now-self.sample[0] < 4

    def read(self):
        with self.lock:
            now = self.clock()
            self.visible = now+2
            self.lock.notify()
            if not self.fresh(now):
                return {"state":"waiting" if self.target and now < self.expire else "offline"}
            stamp,sid,tick,pair,refs = self.sample
            rows = []
            for slot, node in enumerate(pair,1):
                n = node.current(now-stamp)
                age = int((now-stamp)*1000)+n.age
                rows.append(dict(slot=slot,phase=n.phase,chosen=n.chosen,pending=n.pending,
                    ref=refs[slot-1] if n.token else "",hr=n.hr or None,oxygen=n.oxygen or None,
                    battery=n.battery,age=age if age<=60000 else None))
            return dict(state="live",rows=rows,busy=bool(self.awaiting or self.queued),
                        notice=self.notice[0] if now < self.notice[1] else "")

    def command(self, slot, action, ref):
        with self.lock:
            now = self.clock()
            if (type(slot)!=int or slot not in (1,2) or action not in ("connect","disconnect")
                    or not ref or not self.fresh(now) or self.visible<=now):
                return "expired"
            stamp,sid,tick,pair,refs = self.sample
            i = slot-1
            n = pair[i]
            connect = action=="connect"
            if self.queued or self.awaiting or n.pending:
                return "busy"
            if not n.token or ref!=refs[i] or n.phase!=(0 if connect else 3):
                return "expired"
            self.queued = (stamp,REQUEST.pack(sid.encode(),tick,n.token,i*2+(1 if connect else 2)))
            self.awaiting = (slot,connect,now+16)
            self.notice = ("等待 BOX 确认",now+16)
            self.lock.notify()
            return "queued"

    def exchange(self, target, body):
        nonce = secrets.token_bytes(12)
        packet = READ+nonce+self.cipher.encrypt(nonce,body,READ)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.25)
            sock.bind((target[0],0))
            sock.connect((target[1],8714))
            sock.send(packet)
            buf = sock.recv(150)
        if len(buf)!=149 or buf[:8]!=REPLY:
            raise ValueError()
        data = self.cipher.decrypt(buf[8:20],buf[20:],REPLY)
        if data[:12]!=nonce:
            raise ValueError()
        packet = data[13:].decode("ascii")
        sid = packet[:32]
        nodes = Nodes()
        if not nodes.accept(sid,packet):
            raise ValueError()
        return data[12],sid,int(packet[32:48],16),nodes.snapshot(sid)

    def update(self, stamp, reply, sent):
        code,sid,tick,pair = reply
        old = self.sample
        same = old and old[1]==sid
        if same and tick <= old[2]:
            return
        refs = [old[4][i] if same and old[3][i].token==n.token and old[3][i].phase==n.phase
                and stamp-old[0]<4 else secrets.token_hex(12) for i,n in enumerate(pair)]
        self.sample = stamp,sid,tick,pair,refs
        if self.awaiting:
            slot,connect,deadline = self.awaiting
            now = self.clock()
            n = pair[slot-1]
            if not same or (sent and code!=1):
                msg = "BOX 未接受操作，请核对设备后重试"
            elif not n.pending and n.phase==(3 if connect else 0):
                msg = f"设备{slot}"+("已连接" if connect else "已断开")
            elif deadline<=now:
                msg = "未确认完成，请查看设备状态"
            else:
                self.notice = (f"设备{slot}"+(" 正在连接" if connect else " 正在断开"),deadline)
                return
            self.awaiting = None
            self.notice = (msg,now+6)

    def run(self):
        next_poll = 0
        while True:
            with self.lock:
                now = self.clock()
                if now >= self.visible and not self.awaiting:
                    self.sample = self.queued = None
                    self.lock.wait()
                    continue
                if self.awaiting and self.awaiting[2]<=now:
                    self.awaiting = self.queued = None
                    self.notice = ("操作超时，请核对实际状态",now+6)
                if not self.target or now>=self.expire or not self.cipher or now<next_poll:
                    self.lock.wait(min(1,max(.1,next_poll-now)) if now<next_poll else 1)
                    continue
                target = self.target
                pending,self.queued = self.queued,None
                if pending and (now-pending[0]>=4 or not self.fresh(now)):
                    pending = self.awaiting = None
                    self.notice = ("状态已过期，请重新选择",now+5)
                next_poll = now+1.05
            try:
                reply = self.exchange(target,pending[1] if pending else bytes(45))
            except Exception:
                reply = None
            with self.lock:
                if target!=self.target:
                    continue
                if reply:
                    self.update(now,reply,bool(pending))
                elif pending:
                    self.notice = ("未收到回执，正在核对实际状态",now+6)
