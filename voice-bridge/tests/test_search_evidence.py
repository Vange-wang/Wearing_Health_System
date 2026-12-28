from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import Mock
import httpx
import pytest
from app import voice_web_search as ws
from app.llm import ConversationHistory, TOOL_SENTINEL
from app.stream_resources import OwnedSyncStream

NOW = datetime(2026,12,27,11,tzinfo=ws.SEARCH_ZONE)


def stream(values):
    return OwnedSyncStream(iter(values),SimpleNamespace(close=lambda: None),{},lambda:None)


def test_public_rank_lanes_and_cancel(monkeypatch):
    calls = []
    def lookup(q, **kw):
        calls.append((q,kw))
        lane = next((s for s in (*ws.LANES,"辅助") if s in q), "更新")
        return [{"url":f"https://example.org/{lane}", "title":lane+"英雄梯队", "text":lane*80,"published_date":"2026-12-25"},
                {"url":"https://example.org/old","title":"抢先服更新", "text":"抢先服"*80,"published_date":"2026-12-26"}]
    monkeypatch.setattr(ws,"search_pages",lookup)
    model=Mock(conversation_history=ConversationHistory())
    model._stream_messages.side_effect=lambda *a,**k:stream(["据分路资料。"])
    text = "搜索王者荣耀最新英雄强度排名"
    chat = ws.CheckedChat(model)
    first = chat.stream_chat(text)
    assert next(first) is TOOL_SENTINEL and not calls
    first.close()
    assert not calls and not model._get_messages.called
    answer=chat.stream_chat(text)
    assert list(answer)==[TOOL_SENTINEL,"据分路资料。"]
    assert answer.stats["source_count"]==6 and len(calls)==6
    assert all("搜索" not in q for q,_ in calls)
    messages=model._stream_messages.call_args.args[1]
    assert "抢先服" not in messages[-1]["content"]
    assert "段位" in messages[0]["content"]
    assert "中路" in ws.game_query("那中路呢", model.conversation_history.snapshot())
    assert not ws.game_query("王者荣耀国际服强度排行", [])
    assert not ws.game_query("那中路呢", [])


@pytest.mark.parametrize("q,days,end", [("昨天",1,1),("最近三天",2,0),("本周",6,0),("上周",13,7),("本月",26,0)])
def test_windows(q,days,end):
    a,b=ws.window(q,NOW.date())
    assert (NOW.date()-a).days==days and (NOW.date()-b).days==end


def test_time_sensitive_lookup_no_private_prompt(monkeypatch):
    llm=Mock(conversation_history=ConversationHistory())
    llm.conversation_history.remember("记住我的名字是示例","记忆。")
    llm._get_messages.side_effect=AssertionError("private prompt")
    llm._stream_messages.side_effect = [stream([ws.SearchCall("公开主题 最新消息")]),stream(["正文。"])]
    jobs=[]
    def lookup(q,**kw):
        jobs.append(kw["topic"])
        if kw["topic"]=="news":
            raise httpx.ConnectError("failed")
        return [{"url":"https://example.org/a","title":"公开主题","published_date":"2026-12-27","text":"正文"}]
    monkeypatch.setattr(ws,"search_pages",lookup)
    assert list(ws.CheckedChat(llm).stream_chat("搜索公开主题最新消息"))==[TOOL_SENTINEL,"正文。"]
    assert sorted(jobs)==["general","news"] and llm._stream_messages.call_args_list[0].kwargs["require_search"]


def test_more_than_three_dedup_and_freshness(monkeypatch):
    def respond(req):
        payload=json.loads(req.content)
        assert payload['max_results']>=8 and payload['max_age_hours']<=4
        entries = [{"url":f"https://example.org/{i}","content":str(i)+"信息","published_date":"2026-12-26"} for i in range(6)]
        entries += [entries[0], dict(entries[1],url="https://example.org/repost"),
                    {"url":"https://example.com/future","published_date":"2026-12-28","content":"future"},
                    {"url":"https://example.com/old","published_date":"2018-06-30","content":"old"}]
        return httpx.Response(200,json={"results":entries})
    monkeypatch.setattr(ws,"credential",lambda:"test")
    monkeypatch.setattr(ws,"cancellable_transport",lambda:httpx.MockTransport(respond))
    assert len(ws.retrieve("最新排名","最新排名",NOW))==6
    assert not ws.retrieve("我的生日","今天",NOW)
    assert "关键资料" in ws.excerpt({"raw_content":"导航"*2000+"关键资料","content":"摘要"},"关键资料")


# Every subject here is synthetic. Never put an example into shared model instructions.
@pytest.mark.parametrize("subject", ["Aurora", "纸鸢号", "BlueSky", "松林卫星", "云帆", "Quasar"])
def test_new_subject_does_not_inherit_prompt_history_or_dates(monkeypatch,subject):
    model=Mock(conversation_history=ConversationHistory())
    model.conversation_history.remember("查一下陶艺节最新动态","旧答复")
    model.conversation_history.remember("搜索王者荣耀英雄强度排行","旧榜单")
    model._stream_messages.side_effect=[stream([ws.SearchCall(subject+" 最新情况")]),stream(["新进展。"])]
    monkeypatch.setattr(ws,"search_pages",lambda q,**kw:[{
        "url":"https://example.org/a","title":subject+"消息","text":subject+"功能上线",
        "published_date":ws.datetime.now(ws.SEARCH_ZONE).date().isoformat()}])
    assert list(ws.CheckedChat(model).stream_chat("那"+subject+"的最新情况呢"))==[TOOL_SENTINEL,"新进展。"]
    for call in model._stream_messages.call_args_list:
        req=json.dumps(call.args[1],ensure_ascii=False)
        assert not any(term in req for term in ("陶艺节","王者荣耀","梯度","英雄","分路","旧答复","旧榜单"))
    prompt=model._stream_messages.call_args.args[1][0]["content"]
    assert "查询时间为" not in prompt and "published_date" in prompt


@pytest.mark.parametrize("text",["辅助驾驶最新情况","查一下法师植物价格","那辅助生殖的政策呢","上单词课","射手座最新运势"])
def test_topic_change_cannot_start_game_search(text):
    history=ConversationHistory()
    history.remember("王者荣耀最新英雄强度排行","已答。")
    assert not ws.game_query(text,history.snapshot())


@pytest.mark.parametrize("subject", ["Atlas", "曙光号", "飞云", "Comet","Lumen", "银杉"])
def test_reposted_and_unrelated_news_do_not_become_current(monkeypatch,subject):
    def lookup(q,**kw):
        def page(n,title,body,stamp="2026-12-26"):
            return dict(url=f"https://s{n}.example.org/a",title=title,text=body,published_date=stamp)
        return [page(1,"冰球联赛","今日赛程及最新行情"),
                page(2,subject+"发布回顾",subject+"于2026年3月5日正式发布了旧型号。"),
                page(3,subject+"发布",subject+" launched on March 5, 2026."),
                page(4,subject+"新消息",subject+"本周有新消息",None),
                page(5,subject+"动态",subject+"旧内容","2026-05-01"),
                page(6,subject+"动态",subject+"于2026年12月25日开放新功能。"),
                page(7,"其他主题","热搜推荐："+subject+"消息"),
                page(8,subject+"历史","2026-03-05 "+subject+"首次上线。"),
                page(9,subject+"未核实",subject+"消息","2026-12-29")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    q=subject+"最新情况"
    assert [r["url"] for r in ws.retrieve(q,q,NOW)]==["https://s6.example.org/a"]


def test_unrelated_generated_keywords_never_reach_network(monkeypatch):
    lookup=Mock(return_value=[])
    monkeypatch.setattr(ws,"search_pages",lookup)
    assert not ws.retrieve("某足球队 最新消息","查一下Orchid最新情况",NOW)
    lookup.assert_not_called()


def test_new_request_cannot_reach_past_an_intervening_turn(monkeypatch):
    model=Mock(conversation_history=ConversationHistory())
    model.conversation_history.remember("搜索旧话题最新消息","旧回答")
    model.conversation_history.remember("讲个笑话","好的")
    model._stream_messages.side_effect=[stream([ws.SearchCall("最新消息")])]
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[])
    list(ws.CheckedChat(model).stream_chat("那最新消息呢"))
    assert "旧话题" not in str(model._stream_messages.call_args)


def test_explicit_elliptical_search_keeps_only_recent_public_question(monkeypatch):
    model=Mock(conversation_history=ConversationHistory())
    model.conversation_history.remember("查一下天文台最新消息","不要送给搜索的答复")
    model._stream_messages.side_effect=[stream([ws.SearchCall("天文台 昨天")])]
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[])
    list(ws.CheckedChat(model).stream_chat("那昨天呢"))
    request=str(model._stream_messages.call_args)
    assert "天文台" in request and "不要送给搜索的答复" not in request



@pytest.mark.parametrize("body",[
    "12月26日转载：飞船于3月5日正式发布。",
    "2026年12月26日讯，飞船于2026年3月5日正式发布。",
    "飞船于3月5日正式发布。",
    "飞船于2026年3月正式发布。",
    "飞船 launched March 5, 2026. Last updated December 26, 2026.",
])
def test_update_stamp_cannot_prove_an_old_launch(monkeypatch,body):
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[dict(
        url="https://example.org/test",title="飞船消息",text=body,published_date="2026-12-26")])
    assert not ws.retrieve("飞船 最新消息","飞船最新动态",NOW)


@pytest.mark.parametrize("question",["飞船最新情况","查一下飞船的最新消息","搜一下最新的飞船动态"])
def test_remove_related_widget_from_actual_evidence(monkeypatch,question):
    def lookup(q,**kw):
        return [dict(url="https://s.test/launch",title="飞船升空",
                     text="12月26日飞船成功升空。相关推荐：下周足球联赛",
                     published_date="2026-12-26")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    assert ws.retrieve("飞船 最新消息",question,NOW)[0]["text"]=="12月26日飞船成功升空。"


def test_freshness_window_is_not_a_model_guess(monkeypatch):
    calls=[]
    def lookup(q,**kw):
        calls.append((q,kw["since"]))
        return []
    monkeypatch.setattr(ws,"search_pages",lookup)
    ws.retrieve("Orchid 2026年3月 最新消息","那Orchid最新情况呢",NOW)
    assert calls and all("3月" not in q and start==NOW.date()-timedelta(days=6) for q,start in calls)


def test_date_and_history_are_not_confused_with_event_when_topic_explicit(monkeypatch):
    def lookup(q,**kw):
        return [dict(url="https://s.test/launch",title="飞船升空",
                     text="3月5日飞船成功升空。",published_date="2026-03-05")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    assert ws.retrieve("飞船 3月5日 最新消息","2026年3月5日飞船最新消息",NOW)


def test_keep_more_than_one_current_subject(monkeypatch):
    def lookup(q,**kw):
        return [dict(url="https://s.test/"+x,title=x+"发布新功能",text=x+"发布内容",
                     published_date="2026-12-26") for x in ("Orchid","Camellia")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    q="Orchid和Camellia的最新消息"
    assert len(ws.retrieve(q,q,NOW))==2



def test_required_lookup_is_announced_before_extraction_and_can_cancel(monkeypatch):
    model=Mock(conversation_history=ConversationHistory())
    lookup=Mock(return_value=[])
    monkeypatch.setattr(ws,"search_pages",lookup)
    model._stream_messages.side_effect=[stream([ws.SearchCall("海运 最新消息")])]
    first=ws.CheckedChat(model).stream_chat("搜索海运最新消息")
    assert next(first) is TOOL_SENTINEL
    first.close()
    model._stream_messages.assert_not_called()
    lookup.assert_not_called()
    assert not model.conversation_history.snapshot()


def test_never_cross_between_similar_latin_names(monkeypatch):
    def lookup(q,**kw):
        return [dict(url="https://s.test/"+x,title=x+"上线",text=x+"今日开放使用",
                     published_date="2026-12-26") for x in ("Atlas","Atlassian")]
    monkeypatch.setattr(ws,"search_pages",lookup)
    q="Atlas最新消息"
    assert [r["title"] for r in ws.retrieve(q,q,NOW)]==["Atlas上线"]



@pytest.mark.parametrize("stage",["query","answer","partial"])
def test_failed_public_stream_with_no_content_is_audible_without_commit(monkeypatch,stage):
    from app.llm import LLMError
    model=Mock(conversation_history=ConversationHistory())
    def failed():
        if stage=="partial":
            yield "部分消息。"
        raise LLMError("no usable response")
    model._stream_messages.side_effect=([stream([ws.SearchCall("星座 最新消息")])] if stage!="query" else [])+[stream(failed())]
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[dict(url="https://s.test/a",title="星座最新消息",
        text="星座相关消息。",published_date=ws.datetime.now(ws.SEARCH_ZONE).date().isoformat())])
    reply=ws.CheckedChat(model).stream_chat("查一下星座最新情况")
    assert next(reply) is TOOL_SENTINEL
    if stage=="partial":
        assert next(reply)=="部分消息。"
        with pytest.raises(LLMError):
            next(reply)
    else:
        assert "没" in "".join(reply)
        assert reply.stats["web_search_status"]=="failed"
    assert not model.conversation_history.snapshot()


def test_followup_does_not_carry_user_clock_as_article_date(monkeypatch):
    model=Mock(conversation_history=ConversationHistory())
    model._stream_messages.side_effect=[stream([ws.SearchCall("Nova 最新消息")]),stream(["新消息。"])]
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[dict(url="https://s.test/nova",title="Nova",
        text="Nova有新消息",published_date=ws.datetime.now(ws.SEARCH_ZONE).date().isoformat())])
    list(ws.CheckedChat(model).stream_chat("帮我搜一下Nova最近有什么新消息"))
    assert model._stream_messages.call_count == 2



@pytest.mark.parametrize("tag,stamp", [("h1","December 23, 2026"),("span","Dec 23, 2026"),("time",'2026-12-23')])
def test_publisher_sections_are_source_dated_and_subject_scoped(monkeypatch,tag,stamp):
    from app import release_sources as sources
    endpoint="https://vendor.test/change"
    monkeypatch.setattr(sources,"CHANGELOGS",{"quantum":(endpoint,tag)})
    def block(day,title):
        head=f'<time datetime="{day}">short</time>' if tag=="time" else f"<{tag}>{day}</{tag}>"
        return head+"<h2>"+title+"</h2><p>new event</p>"
    calls=[]
    def response(request):
        assert str(request.url)==endpoint and request.method=="GET"
        calls.append(1)
        return httpx.Response(200,content=block("2026-12-29","future")+block(stamp,"public change")
                              +block("2026-05-02","old product")+block("2025-01-03","archive"))
    monkeypatch.setattr(sources,"cancellable_transport",lambda:httpx.MockTransport(response))
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[])
    assert not ws.retrieve("Nova 最新消息","Nova最新情况",NOW) and not calls
    rows=ws.retrieve("Quantum 最新消息","查一下Quantum最新情况",NOW)
    assert calls==[1] and rows[0]["verified_index"]
    assert "public change" in rows[0]["text"] and "2026-12-23" in rows[0]["text"]
    assert "old product" not in rows[0]["text"] and "future" not in rows[0]["text"]
    assert rows[0]["checked_date"]=="2026-12-27" and rows[0]["published_date"] is None


@pytest.mark.parametrize("code",[200,302,503])
def test_missing_or_redirected_publisher_does_not_consume_untrusted_address(monkeypatch,code):
    from app import release_sources as sources
    endpoint="https://vendor.test/change"
    monkeypatch.setattr(sources,"CHANGELOGS",{"quantum":(endpoint,"h1")})
    def response(request):
        assert str(request.url)==endpoint
        return httpx.Response(code,headers={"Location":"https://redirect.test"},text="<h1>March 3, 2026</h1>history")
    monkeypatch.setattr(sources,"cancellable_transport",lambda:httpx.MockTransport(response))
    row=dict(url="https://s.test/a",title="Quantum 新消息",text="Quantum 新功能",published_date="2026-12-26")
    monkeypatch.setattr(ws,"search_pages",lambda *a,**kw:[row])
    assert ws.retrieve("Quantum 最新消息","Quantum最新情况",NOW)==[row]


def test_game_is_not_part_of_public_article_score():
    data={"content":"摘要","raw_content":"稻田"*155+"梯队胜率"*76+"T0"}
    assert "稻田" in ws.excerpt(data,"稻田")



def test_time_headline_does_not_return_site_script_or_tags():
    from app.release_sources import _sections
    html = ('<time datetime="2026-12-26">Dec.26</time><span>type</span>'
            '<a href="/changelog/story/"><span>Public headline</span></a>'
            '<a href="/changelog/?label=noise">unrelated tag</a><script>ignore()</script>')
    assert list(_sections(html,"time"))==[(NOW.date()-timedelta(days=1),"Public headline")]
