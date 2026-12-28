"""Open the local PWA in its own Edge window. Does not start the voice bridge."""
import http.client,sys,time,os,subprocess,json,webbrowser
from pathlib import Path
here=Path(__file__).resolve().parent
url="http://127.0.0.1:8712/"
def running():
    c=http.client.HTTPConnection("127.0.0.1",8712,timeout=1)
    try:
        c.request("GET","/ping")
        return json.loads(c.getresponse().read(150))=={"app":"voice-observer-v1"}
    except Exception:return False
    finally:c.close()
if not running():
    subprocess.Popen([sys.executable,"-B",str(here/"server.py")],cwd=here,creationflags=subprocess.CREATE_NO_WINDOW)
    for i in range(80):
        if running():break
        time.sleep(.15)
    else:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0,"本机面板未能启动，请检查端口 8712。","声迹",16)
        sys.exit(1)
edge=Path(os.environ['ProgramFiles(x86)'])/'Microsoft/Edge/Application/msedge.exe'
if edge.exists():
    subprocess.Popen([str(edge),"--app="+url,"--window-size=1400,960"])
else:webbrowser.open(url)
