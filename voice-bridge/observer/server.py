"""Local control plane. No transcript files or audio. No start on page load."""
from pathlib import Path
import http.client, http.server, json, mimetypes, os, re, secrets, sys, threading, time, socket
from urllib.parse import urlsplit

HERE=Path(__file__).resolve().parent
BRIDGE=HERE.parent
DIST=HERE/"dist"
sys.path[:0]=[str(BRIDGE),str(HERE/"lib")]
from app.config import load_config
from service_control.launch import connect_or_start,control_paths,parser,verified_control
from service_control.observations import selected_voice_health
import usb
from links import Links

HOST="127.0.0.1"
PORT=8712
ORIGIN=f"http://{HOST}:{PORT}"
KEY=secrets.token_urlsafe(32)
options=parser().parse_args([])
paths=control_paths(options)
cfg=load_config()
links=Links(cfg.device_token())
command=threading.Lock()
health={}
manager={}
last_status=0
# Only this standalone panel process waits for read capacity.
# No callback, sleep or lock on the bridge producer.
activity=threading.Condition()
active_until=0.
refreshed=threading.Event()
read_slots=threading.BoundedSemaphore(12)
read_lock=threading.Lock()
next_read=0.

def request_status():
    global active_until
    with activity:
        now=time.monotonic()
        if now>=active_until:refreshed.clear()
        active_until=now+5
        activity.notify_all()

def wait_for_page():
    with activity:
        activity.wait_for(lambda:time.monotonic()<active_until)

def limited_read(view,cursor):
    global next_read
    if not read_slots.acquire(False):return {"error":"capacity"}
    try:
        with read_lock:
            delay=next_read-time.perf_counter()
            if delay>0:time.sleep(delay)
            next_read=time.perf_counter()+.151
        request_status()
        result=observe(view,cursor,"read")
        if not refreshed.is_set():refreshed.wait(.55)
        return result
    finally:
        read_slots.release()

def safe(body,fields):
    if type(body)!=dict:return {}
    return {k:v for k,v in body.items() if k in fields and type(v) in (bool,float,int,str)
            and (not isinstance(v,str) or len(v)<100)}

def refresh():
    global health,manager,last_status
    while True:
        wait_for_page()
        try:
            data=selected_voice_health(cfg,"http://127.0.0.1:8710") or {}
            links.route(data)
            services=data.get("providers") or {}
            report=safe(data,("ready","protocol","reason","web_search_enabled","native_review_enabled","memory_commands"))
            for name in ("asr","llm","tts"):
                report[name]=safe(services.get(name),("initialized","model","provider","last_call_ok","response_model","active_engine","last_probe_ok"))
            report["box"]=safe(data.get("box_link"),("health_ready","state","last_box_health_age","session_registered"))
            report["recent"]={k:safe(v,("status","at","code")) for k,v in (data.get("recent_requests") or {}).items() if k in ("asr","answer")}
            health=report
        except Exception:
            links.route({})
            health={}
        last_status=time.monotonic()
        refreshed.set()
        time.sleep(2)

def manager_loop():
    global manager
    while True:
        wait_for_page()
        try:
            data=verified_control(paths,"status",timeout=3)["snapshot"]
            manager=dict(safe(data,("overall","phase")),processes=[
                safe(p,("name","pid","verified")) for p in data.get("stop_candidates",[])
                if p.get("name") in ("voice","mdns","memory_service")])
        except Exception:manager={}
        time.sleep(6)

def ensure():
    if not command.acquire(False):return "starting"
    try:
        reply=connect_or_start(paths,options)
        return "accepted" if reply.get("accepted") else "refused"
    except Exception:return "failed"
    finally:command.release()

def observe(view,cursor,mode):
    conn=http.client.HTTPConnection(HOST,8710,timeout=1.4)
    try:
        conn.request("POST","/api/v2/voice/local-observer",body=b'',headers={
            "X-Observer-Id":view,"X-Observer-Mode":mode,"X-Observer-Cursor":str(cursor),
            "X-Device-Token":cfg.device_token()})
        resp=conn.getresponse()
        if resp.status!=200:return {}
        return json.loads(resp.read(3000000))
    except Exception:return {}
    finally:conn.close()

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def allowed(self):
        return self.client_address[0]==HOST and self.headers.get_all("Host")==[f"{HOST}:{PORT}"]

    def send(self,data,kind="application/json",code=200):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.allowed():return self.send({},code=403)
        url=urlsplit(self.path).path
        if url=="/api/session":
            if self.headers.get("Sec-Fetch-Site")!="same-origin" or self.headers.get("X-Panel")!="voice":
                return self.send({},code=403)
            return self.send({"csrf":KEY})
        if url=="/ping":return self.send({"app":"voice-observer-v1"})
        if url=="/":url="/index.html"
        if not re.fullmatch(r"/(?:assets/)?[a-zA-Z0-9_.-]+",url):return self.send({},code=404)
        p=DIST/url[1:]
        if DIST not in p.resolve().parents or not p.is_file():return self.send({},code=404)
        mime={".js":"text/javascript",".webmanifest":"application/manifest+json",".css":"text/css"}.get(p.suffix)
        self.send(p.read_bytes(),mime or mimetypes.guess_type(p.name)[0] or "application/octet-stream")

    def do_POST(self):
        if (not self.allowed() or self.headers.get("Origin")!=ORIGIN or
            self.headers.get("Sec-Fetch-Site")!="same-origin" or self.headers.get("Transfer-Encoding") or
            not secrets.compare_digest(self.headers.get("X-Panel","").encode(),KEY.encode())):
            return self.send({},code=403)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=512:raise ValueError()
            args=json.loads(self.rfile.read(size))
            view=args["view"]
            cursor=args.get("cursor",0)
            if not re.fullmatch("[a-f0-9]{32}",view) or type(cursor)!=int or not 0<=cursor<10**15:raise ValueError()
        except (KeyError,ValueError,TypeError):return self.send({},code=400)
        mode=self.path.removeprefix("/api/")
        if mode=="node":
            return self.send({"result":links.command(args.get("slot"),args.get("action"),args.get("ref"))})
        if mode=="start":return self.send({"result":ensure()})
        if mode not in ("read","close","clear"):return self.send({},code=404)
        link=usb.snapshot(view,mode!="close" and args.get("usb") is True,args.get("usbCursor",0))
        stream=limited_read(view,cursor) if mode=="read" else observe(view,cursor,mode)
        self.send({"health":health if time.monotonic()-last_status<7 else {},"manager":manager,
                   "link":link,"devices":links.read() if mode=="read" and args.get("devices") is True else None,"live":stream,"now":int(time.time()*1000)})

class LoopServer(http.server.ThreadingHTTPServer):
    def server_bind(self):
        if os.name=="nt":
            self.allow_reuse_address=False
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
    def handle_error(self,*a):pass

if __name__=="__main__":
    with LoopServer((HOST,PORT),Handler) as httpd:
        for task in refresh,manager_loop,links.run:
            threading.Thread(target=task,daemon=True).start()
        httpd.serve_forever()
