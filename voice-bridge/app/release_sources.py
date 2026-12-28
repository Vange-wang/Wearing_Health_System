"""Read a bounded prefix of a small set of known public release indexes."""
from html import unescape
import json
import re

import httpx

from .http_stream_transport import cancellable_transport, current_scope

INDEX = {
    "Python": ("https://www.python.org/downloads/",r"Python \d+\.\d+\.\d+ [A-Za-z]{3,10}\.? \d+, 20\d\d"),
    "SQLite": ("https://www.sqlite.org/index.html",r"Version \d+\.\d+\.\d+ \(20\d\d-\d\d-\d\d\)"),
    "Rust": ("https://rust-lang.org/",r"Version \d+\.\d+\.\d+"),
    "Go": ("https://go.dev/doc/devel/release",r"go\d+\.\d+\.\d+ \(released 20\d\d-\d\d-\d\d\)"),
    "Node.js": ("https://nodejs.org/dist/index.json",None),
}


def software(text):
    if not re.search("最新|稳定版|当前|发行版|版本号|LTS|latest|stable",text,re.I):
        return []
    return [name for name in INDEX if re.search(r"(?<![a-z])"+re.escape(name)+r"(?![a-z])",text,re.I)][:3]


def official(name,now):
    url,pattern=INDEX[name]
    scope=current_scope.get()
    if scope and scope.cancelled:
        return []
    buf=bytearray()
    with httpx.Client(trust_env=False,transport=cancellable_transport(),timeout=httpx.Timeout(1.25,connect=0.8)) as client:
        with client.stream("GET",url) as resp:
            resp.raise_for_status()
            for b in resp.iter_bytes(16384):
                if scope and scope.cancelled:
                    return []
                buf.extend(b)
                if len(buf) >= (458752 if not pattern else 147456):
                    break
                if pattern and len(buf)>=49152 and name in ("SQLite","Rust"):
                    break
    if not pattern:
        versions=json.loads(buf)
        facts=[(i["date"],i["version"],"LTS" if i["lts"] else "非LTS") for i in versions if re.fullmatch(r"v\d+\.\d+\.\d+",i["version"]) and i["date"]<=now.date().isoformat()]
        text=str(facts[:8])
    else:
        body=" ".join(unescape(re.sub(r"<[^>]+>"," ",buf.decode("utf8","ignore"))).split())
        facts=re.findall(pattern,body)
        text=" / ".join(facts[:8])
    if not facts:
        return []
    return [{"url":url, "title":name+" 官网当前发布记录", "published_date":None,
             "text":text, "verified_index":True,"checked_date":now.date().isoformat()}]


# Fixed publisher-owned changelogs. Keys match one complete normalized subject,
# never the previous turn. No request data appears in the URL or request headers.
CHANGELOGS = {
    "github": ("https://blog.github.com/changelog/", "time"),
    "claude": ("https://claude.com/changelog", "span"),
    "chatgpt": ("https://help.openai.com/en/articles/6825453-chatgpt-release-notes", "h1"),
}


def _sections(html, tag):
    from datetime import date
    if tag == "time":
        heading = r'<time\b[^>]*\bdatetime="(\d{4}-\d\d-\d\d)[^"]*"[^>]*>[^<]*</time>'
    else:
        heading = rf"<{tag}\b[^>]*>\s*(\d{{4}}-\d\d-\d\d|[A-Za-z]{{3,9}}\s+\d{{1,2}},\s+20\d\d)\s*</{tag}>"
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    markers = list(re.finditer(heading,html,re.I))
    for i,marker in enumerate(markers):
        stamp = marker[1]
        try:
            if "-" in stamp:
                day = date.fromisoformat(stamp)
            else:
                mon, num, year = stamp.replace(",","").split()
                day = date(int(year),months.index(mon[:3].lower())+1,int(num))
        except ValueError:
            continue
        section = html[marker.end():markers[i+1].start() if i+1<len(markers) else len(html)]
        section = re.split(r"<(?:script|style)\b",section,1,flags=re.I)[0]
        if tag=="time":
            headline = re.search(r'<a\b[^>]*href="/changelog/[^"?]+"[^>]*>(.*?)</a>',section,re.S|re.I)
            if headline:
                section = "<h2>"+headline[1]+"</h2>"
        if not re.search(r"<h[1-6]\b",section,re.I):
            continue
        clean = " ".join(unescape(re.sub("<[^>]+>"," ",section)).split())
        if clean:
            yield day, clean[:460]


def changelog(anchor, start, end, now):
    url, tag = CHANGELOGS[anchor]
    scope = current_scope.get()
    buf = bytearray()
    entries = []
    with httpx.Client(trust_env=False,follow_redirects=False,timeout=httpx.Timeout(3,connect=2),
                      transport=cancellable_transport()) as client:
        with client.stream("GET",url) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_bytes(32768):
                if scope and scope.cancelled:
                    return []
                buf.extend(chunk)
                entries = list(_sections(buf.decode("utf8","ignore"),tag))
                if len(buf)>=196608 or (entries and (entries[-1][0]<start or len(entries)>=6)):
                    break
    facts = [f"{day.isoformat()} {body}" for day,body in entries if start<=day<=end]
    if not facts:
        return []
    return [dict(url=url,title=anchor+" 官方更新记录",text="\n".join(facts[:4]),
                 published_date=None,checked_date=now.date().isoformat(),verified_index=True)]

