"""Two independently validated read-only slots. Never feed these into the alarm store."""
from dataclasses import dataclass, replace
import re
import struct
import time
from threading import Lock

_WIRE = struct.Struct("!QIBIBBBBIBIBBBB")
_HEX = re.compile("[0-9a-f]{100}")
_NAMES = ("设备一", "设备二")
_STATES = ("未连接", "正在连接", "正在识别", "已连接", "正在断开")


@dataclass(frozen=True)
class Node:
    token: int
    phase: int
    pending: bool
    chosen: bool
    age: int
    hr: int
    oxygen: int
    battery: int | None

    @classmethod
    def decode(cls, token, state, age, hr, spo, battery, mask):
        phase = state & 7
        if (state > 63 or phase > 4 or mask > 3 or (not token and state)
                or (state & 32 and phase != 3) or (state & 8 and phase in (1,2,3))):
            raise ValueError
        if phase != 3 or age > 60000:
            mask, battery = 0, 255
        return cls(token, phase, bool(state & 16), bool(state & 32), age,
                   hr if mask & 1 and 20 <= hr <= 250 else 0,
                   spo if mask & 2 and 50 <= spo <= 100 else 0,
                   battery if battery <= 100 else None)

    def current(self, elapsed):
        if self.age + elapsed * 1000 > 60000:
            return replace(self, hr=0, oxygen=0, battery=None)
        return self


class Nodes:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = Lock()
        self._pair = None

    def accept(self, session, packet):
        if not session or not packet or not _HEX.fullmatch(packet) or packet[:32] != session:
            return False
        values = _WIRE.unpack(bytes.fromhex(packet[32:]))
        tick = values[0]
        try:
            pair = (Node.decode(*values[1:8]), Node.decode(*values[8:]))
        except ValueError:
            return False
        if (not tick or (pair[0].token and pair[0].token == pair[1].token)
                or (pair[0].chosen and pair[1].chosen)):
            return False
        with self._lock:
            if self._pair and self._pair[0] == session and tick <= self._pair[1]:
                return False
            self._pair = (session, tick, self.clock(), pair)
        return True

    def snapshot(self, session, limit=60):
        # One immutable reference. Readers never wait on the background uploader.
        value = self._pair
        if not value or session != value[0]:
            return ()
        elapsed = self.clock()-value[2]
        if not 0 <= elapsed <= limit:
            return ()
        return tuple(n.current(elapsed) for n in value[3])

    def availability(self, session):
        return [dict(slot=i+1, connected=n.phase==3, pending=n.pending, hr=bool(n.hr),
                     oxygen=bool(n.oxygen), battery=n.battery is not None)
                for i,n in enumerate(self.snapshot(session))]


def describe(name, node, op):
    if node.pending:
        return name+"的连接正在处理中"
    if node.phase != 3 or op == "state":
        return name+_STATES[node.phase]
    if op == "battery":
        return name+("没有新电量信息" if node.battery is None else f"电量百分之{node.battery}")
    parts = []
    if op in ("hr","both"):
        parts.append(f"心率每分钟{node.hr}次" if node.hr else "心率暂无新读数")
    if op in ("oxygen","both"):
        parts.append(f"血氧百分之{node.oxygen}" if node.oxygen else "血氧暂无新读数")
    return name+"，"+"，".join(parts)


def resolve(req, nodes, session, source, meta):
    """Prepare a response. Only metadata can request an action, never the answer."""
    op = req.operation
    if op=="end_listening":
        meta["end_listening"]=True
        return replace(req,voice=source()[1] if source else None)
    pair = None
    if not op and req.metrics:
        pair = nodes.snapshot(session)
        if pair:
            primary = next((i+1 for i,n in enumerate(pair) if n.chosen),0)
            if not primary:
                return replace(req,metrics=0,reply="暂时没有使用中的设备，请检查佩戴和连接。")
            op = ("hr","oxygen","both")[req.metrics-1]
            req = replace(req,operation=op,slot=primary)
    if not op:
        return req
    if not req.slot:
        return req
    private = source()[1] if source else None
    pair = pair or nodes.snapshot(session, limit=15 if op in ("connect","disconnect","state") else 60)
    if not pair:
        return replace(req, reply="还没收到设备状态，请看检测设备页。")
    if op in ("connect", "disconnect"):
        i = req.slot-1
        if i not in (0,1):
            return replace(req, reply="请一次说一台设备的编号。")
        node, name = pair[i], _NAMES[i]
        if not node.token:
            line = "还没有找到"+name+"，请先说查找设备。"
        elif node.pending or node.phase != (0 if op=="connect" else 3):
            line = describe(name, node, "state")+"。"
        else:
            meta.update(node_op=i*2+(1 if op=="connect" else 2),node_token=node.token)
            line = ("准备连接" if op=="connect" else "准备断开")+name+"，请看屏幕提示。"
        return replace(req, reply=line, voice=private)
    if private is None and op!="state":
        return replace(req, reply="请看屏幕上对应设备的读数。")
    plan = req.items or tuple((i+1,op) for i in range(len(pair)) if req.slot & (1<<i))
    lines = []
    for number,metric in plan:
        name = _NAMES[number-1] if 1<=number<=len(_NAMES) else f"设备{number}"
        if not 1<=number<=len(pair):
            lines.append(name+"暂无数据。")
        else:
            lines.append(describe(name,pair[number-1],metric)+"。")
    return replace(req, reply="".join(lines), voice=private)
