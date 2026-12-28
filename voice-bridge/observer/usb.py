import os
import collections,re,time,threading,serial
from serial.tools import list_ports
ansi = re.compile(rb'\x1b\[[0-9;]*m')
log = re.compile(r'[IWEVD]\s*\((\d{1,12})\)\s+([A-Za-z0-9_]+):\s+(.*)')
exact = {'STA start':'sta_start','STA connected':'sta_connected','>> TALK START':'talk_start','<< TALK DONE':'talk_end','v2:session_ready':'session_ready','=== voice_agent boot (v0.4) ===':'boot'}
prefixes = {
    'dnsnet:snapshot ':('network','flag ap_rc up ip_rc rssi drops reason'),
    'dnsnet:state ':('link','connected reason'),
    'origin:published ':('origin','epoch'),
    'health:result ':('health','http ready schema_valid transport'),
    'health_v2:result ':('health','http ready schema_valid transport'),
    'v2:health ':('health','http ready schema_valid transport'),
    'health:failed ':('health_error','bytes'),
    'wakediag:state ':('wake_state','valid state mode gen pending registered hits frames detect origin output fault tasks capture'),
    'wakediag:io ':('wake_io','phase ok talk talk_phase origin_reject ack_pcm ack_done turn recovery'),
    'wake:candidate_rejected ':('rejected','generation ts_us sample'), 'wake:session_rearmed ':('rearm','generation elapsed_us'), 'wake:speech_start ':('speech','generation ts_us'), 'wake:triggered ':('triggered','generation ts_us'), 'wake:buffer_overflow ':('overflow','generation'), 'wake:model_hit ':('wake_hit','ts_us'),
    'wake:capture_begin ':('capture_begin','generation ts_us'),
    'wake:ack_first_pcm ':('ack_start','generation ts_us'),
    'wake:ack_complete ':('ack_end','generation ts_us'),
    'wake:speech_capture_confirmed ':('utterance_start','generation ts_us'),
    'wake:speech_end ':('utterance_end','generation ts_us'),
    'play:first_pcm_submitted ':('answer_pcm','generation ts_us'),
    'wake:session_timeout ':('idle_timeout','generation'),
    'bootdiag:reset ':('reset','reason'),
    'v2diag:failure ':('v2_failure','op stage rc errno generation revision turn'),
    'diag auth=':('discovery_tx','auth sock_ok bind_ok sends send_error errno first_target'),
    'diag rx=':('discovery_rx','rx rx82 verify_ok verify_reject reserve_ok reserve_reject cycle_fail cycle_ok')
}
def event(raw):
    m=log.fullmatch(ansi.sub(b'',raw).decode('utf-8','replace').strip())
    if not m:return None
    stamp,tag,msg=m.groups()
    if tag not in ('voice_agent','discovery','display_diag'):return None
    if msg in exact: return exact[msg],int(stamp),{}
    if tag=='voice_agent' and msg.startswith('got IP '):return 'ip_assigned',int(stamp),{}
    for prefix,(kind,keys) in prefixes.items():
        if msg.startswith(prefix):
            if kind.startswith('discovery') and tag!='discovery':return None
            fields={k:int(v) for k,v in re.findall(r'\b(\w+)=(-?\d{1,18})(?=\s|$)',msg) if k in keys.split()}
            if kind=='network':
                field=re.search(r'\bip=(\d{1,12})(?=\s|$)',msg)
                fields['has_ip']=int(bool(field and int(field[1])!=0))
            return kind,int(stamp),fields
    return None


lock=threading.Lock()
users={}
seq=0
events=collections.deque(maxlen=120)
status="off"
def reader():
    global seq,status
    port=None
    try:
        ports=[p for p in list_ports.comports() if p.device=="COM5"]
        expected = os.environ.get("BOX_USB_SERIAL", "").strip()
        if (not expected or len(ports) != 1 or
                (ports[0].vid, ports[0].pid, ports[0].serial_number) != (0x303A, 0x1001, expected)):
            status="mismatch"
            return
        port=serial.Serial(port=None,baudrate=115200,timeout=.25,rtscts=False,dsrdtr=False)
        port.dtr=False
        port.rts=False
        port.port="COM5"
        port.open()
        status="on"
        while True:
            with lock:
                if not any(t>time.monotonic() for t in users.values()):break
            item=event(port.read_until(b'\n',2048))
            if item:
                name,ms,fields=item
                with lock:
                    seq+=1
                    events.append(dict(id=seq,at=int(time.time()*1000),stage=name,device_ms=ms,fields=fields))
    except Exception:status="busy"
    finally:
        if port and port.is_open:port.close()
        with lock:
            if status in ("opening","on"):status="off"
            events.clear()

def snapshot(view,enabled,cursor):
    global status
    with lock:
        now=time.monotonic()
        for v,t in list(users.items()):
            if t<=now or (view==v and not enabled):del users[v]
        if enabled:
            users[view]=now+5
            if status=="off":
                status="opening"
                threading.Thread(target=reader,daemon=True).start()
        if not users and status in ("busy","mismatch"):status="off"
        return {"status":status if enabled else "off","cursor":seq,
                "events":[e for e in events if enabled and type(cursor)==int and e['id']>cursor]}

