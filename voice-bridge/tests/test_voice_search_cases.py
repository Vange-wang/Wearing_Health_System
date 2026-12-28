"""Fixed calendar and hostile-page fixtures. No network, no API credentials."""
from datetime import date,datetime,timedelta
import json
import httpx
import pytest
from app import voice_web_search as ws

@pytest.mark.parametrize("day",["2026-12-27","2027-01-01","2028-03-01","2026-05-04"])
@pytest.mark.parametrize("text,offset",[
    ("今天的新闻",0),("今日热点",0),("昨天的赛况",1),("昨日发布",1),("前天的新闻",2),("前日的比赛",2),
    ("大前天的结果",3),("三天前的新闻",3),("7天前的发布会",7),("一周前的赛事",7),
    ("今天和昨天两天的新闻",-2),("这两天新消息",-2),("过去48小时的新闻",-3),
    ("近三天国内新闻",-3),("最近四天新消息",-4),("过去五天新手机",-5),("最近六天新闻",-6),
    ("近一周热点",-7),("过去两个星期",-14),("最近十天动态",-10),("近十四天动态",-14),
    ("过去三十天",-30),("近90天新车",-90),("最近十二天",-12),("近半个月人工智能动态",-15)])
def test_relative(day,text,offset):
    d=date.fromisoformat(day)
    want=(d-timedelta(days=offset),)*2 if offset>=0 else (d+timedelta(days=offset+1),d)
    assert ws.window(text,d)==want


@pytest.mark.parametrize("words,start,end",[
    ("本周热点","2026-12-21","2026-12-27"),("上个星期新闻","2026-12-14","2026-12-20"),
    ("这个星期","2026-12-21","2026-12-27"),("上周新闻","2026-12-14","2026-12-20"),
    ("上月新闻","2026-11-01","2026-11-30"),("上个月","2026-11-01","2026-11-30"),
    ("这个月","2026-12-01","2026-12-27"),("今年的发布会","2026-01-01","2026-12-27"),
    ("去年新闻","2025-01-01","2025-12-31"),("2024年2月的新闻","2024-02-01","2024-02-29"),
    ("12月25日的赛况","2026-12-25","2026-12-25"),("12月25号的天气新闻","2026-12-25","2026-12-25"),
    ("2025年12月31日发生了什么","2025-12-31","2025-12-31"),("新闻2026-12-19","2026-12-19","2026-12-19"),
    ("12月1日到12月7日的赛况","2026-12-01","2026-12-07"),("12月1日至3日","2026-12-01","2026-12-03"),
    ("上周三的消息","2026-12-16","2026-12-16"),("本周一的新闻","2026-12-21","2026-12-21"),
    ("十二月二十五日的体育新闻","2026-12-25","2026-12-25")])
def test_absolute(words,start,end):
    assert ws.window(words,date(2026,12,27))==(date.fromisoformat(start),date.fromisoformat(end))


@pytest.mark.parametrize("zone_hour,expected",[(0,26),(1,26),(7,26),(8,26),(12,26),(15,26),(16,27),(17,27),(22,27),(23,27)])
def test_timezone(zone_hour,expected):
    now=datetime(2026,12,27,10,tzinfo=ws.SEARCH_ZONE)
    assert ws.publication_day(f"2026-12-26T{zone_hour:02}:00:00Z",now).day==expected

NOW=datetime(2026,12,27,11,tzinfo=ws.SEARCH_ZONE)


def row(title,host="example.org",day="2026-12-26"):
    return {"url":"https://"+host+"/"+title,"title":title,"text":title+"有明确的证据。"*20,"published_date":day}


@pytest.mark.parametrize("a,b", [("上海","深圳"),("北京","广州"),("足球","篮球"),("新能源","半导体"),("甲公司","乙公司"),("火星","月球")])
def test_independent_coverage(monkeypatch,a,b):
    def lookup(query,**kwargs):
        if b in query and a not in query:
            return [row(b,"other.test","2026-12-23")]
        return [row(a+str(i),str(i)+".example.org") for i in range(10)]
    monkeypatch.setattr(ws,"search_pages",lookup)
    q=a+"和"+b+"最近一周的新闻"
    pages=ws.retrieve(q,q,NOW)
    assert all(any(name in p["title"] for p in pages) for name in (a,b))


@pytest.mark.parametrize("text",["前天的国内新闻","上周三体育新闻","2026年12月2日科技新闻","大前天的航天新闻"])
def test_historical_request_sends_cutoff(monkeypatch,text):
    start,end=ws.window(text,NOW.date())
    def respond(req):
        payload=json.loads(req.content)
        assert "time_range" not in payload
        assert date.fromisoformat(payload["end_date"])==end+timedelta(days=1)
        return httpx.Response(200,json={"results":[dict(row("旧报",day=str(start)),content="内容"),dict(row("未来",day=str(end+timedelta(days=1))),content="后续消息")]})
    monkeypatch.setattr(ws,"credential",lambda:"test")
    monkeypatch.setattr(ws,"cancellable_transport",lambda:httpx.MockTransport(respond))
    result=ws.retrieve(text,text,NOW)
    assert [r["title"] for r in result]==["旧报"]


@pytest.mark.parametrize("phrase",["最近48小时","近24小时","过去6小时"])
def test_rolling_hours(monkeypatch,phrase):
    def respond(req):
        return httpx.Response(200,json={"results":[dict(url="https://example.org/"+str(i),content=str(i),published_date=stamp) for i,stamp in enumerate(["2026-12-27T10:59:01+08:00","2026-12-25T10:59:59+08:00","2026-12-27T11:01:00+08:00","2026-12-27"])]})
    monkeypatch.setattr(ws,"credential",lambda:"test")
    monkeypatch.setattr(ws,"cancellable_transport",lambda:httpx.MockTransport(respond))
    assert [r["text"] for r in ws.retrieve(phrase+"新闻",phrase,NOW)]==["0"]


@pytest.mark.parametrize("lane",ws.LANES)
def test_both_lane_and_fresh_evidence(monkeypatch,lane):
    def lookup(q,**kw):
        if lane in q or (lane=="游走" and "辅助" in q):
            return [row(lane+"抢先服排名"),row(lane+"英雄梯队","data.test","2026-12-19"),
                    row(lane+"英雄最新梯度","latest.test","2026-12-26")]
        return []
    monkeypatch.setattr(ws,"search_pages",lookup)
    s="王者荣耀"+lane+"最新强度排行"
    pages=ws.retrieve(ws.game_query(s,[]),s,NOW,True)
    assert pages[0]["published_date"]=="2026-12-26" and all("抢先服" not in r["title"] for r in pages)


@pytest.mark.parametrize("term",["我的身份证","个人信息","我的密码","我的生日","我的记忆","12345678901","银行卡","我的地址","用户画像","家庭住址"])
def test_private_terms_never_pass_to_search(monkeypatch,term):
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:pytest.fail("leak"))
    assert not ws.retrieve(term,"帮我搜索"+term,NOW)



def test_index_does_not_hold_answer_open(monkeypatch):
    import time
    import threading
    from app import release_sources as releases
    started=threading.Event()
    def slow(product,now):
        started.set()
        for _ in range(80):
            if ws.current_scope.get() and ws.current_scope.get().cancelled:
                return []
            time.sleep(.01)
        return []
    monkeypatch.setattr(releases,"official",slow)
    def ready(*a,**kwargs):
        assert started.wait(1)
        return [row("最新Python版本")]
    monkeypatch.setattr(ws,"search_pages",ready)
    start=time.monotonic()
    assert ws.retrieve("Python最新版本","Python最新版本",NOW)
    assert time.monotonic()-start<.5


@pytest.mark.parametrize("phrase",["今天","昨天","前天","上周","本周","上个月","去年"])
def test_not_today_by_inference(monkeypatch,phrase):
    def lookup(q,**kw):
        assert kw["since"]==ws.window(phrase,NOW.date())[0]
        return []
    monkeypatch.setattr(ws,"search_pages",lookup)
    ws.retrieve("公开主题 今天",phrase+"体育新闻",NOW)


@pytest.mark.parametrize("name,body,version",[
    ("Python","<li>Python 3.23.4</li><b>Dec. 3, 2032</b>","3.23.4"),
    ("SQLite","Version 3.98.0 (2032-12-01)","3.98.0"),
    ("Rust","Version 2.103.0","2.103.0"),
    ("Go","go2.4.2 (released 2032-12-12)","2.4.2"),
    ("Node.js",'[{"date":"2032-12-21","version":"v33.0.0-beta","lts":false},{"date":"2032-12-07","version":"v32.9.1","lts":"example"}]',"32.9.1")])
def test_official_versions(monkeypatch,name,body,version):
    from app import release_sources as releases
    monkeypatch.setattr(releases,"cancellable_transport",lambda:httpx.MockTransport(lambda r:httpx.Response(200,text=body)))
    results=releases.official(name,NOW.replace(year=2032))
    assert results and version in results[0]["text"] and "beta" not in results[0]["text"]



@pytest.mark.parametrize("subject",["人工智能","国际航天","新能源汽车","体育"])
def test_local_news_variants(monkeypatch,subject):
    calls=[]
    def lookup(query,**kw):
        calls.append((query,kw["since"],kw["until"]))
        if query==subject+" 最新 消息":
            return [row(subject+"新消息","news.test","2026-12-27")]
        return [row("旧的同题报道","news.test","2026-12-25")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    q="最近三天"+subject+"动态"
    result=ws.retrieve(q,q,NOW)
    assert all(a==date(2026,12,25) and b==date(2026,12,27) for _,a,b in calls)
    assert result[0]["published_date"]=="2026-12-27"

