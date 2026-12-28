"""Synthetic public utterances -> delivered draft -> isolated shared store -> recall."""
import threading
import pytest
from app.voice_facts import apply, profile
from app.voice_personal import Personal
from app.voice_turn import Turn
from app.memory import MemoryClient


class Dialogue:
    def __init__(self, directory):
        directory.mkdir(exist_ok=True)
        self.u, self.m = directory / "USER.md", directory / "MEMORY.md"
        self.u.write_text("最喜欢颜色：蓝色。\n§\n常用模型：Astra、DeepSeek。\n§\n主用智能体：Codex、Hermes。\n§\n爱好：骑车、下棋。\n§\n名字：小林。", encoding="utf8")
        self.m.write_text("项目进度：编译完成\n§\n用户偏好保持原样", encoding="utf8")
        self.turn = 0
        self.restart()

    def restart(self):
        self.client = MemoryClient("http://127.0.0.1:1/api/v1/memory",self.u,self.m)
        self.personal = Personal(self.client)
        def post(route, data):
            assert route == "/voice-facts"
            apply({"USER_MD":self.u,"MEMORY_MD":self.m,"_lock":threading.Lock()},data)
            return True
        self.client._post_json = post

    def say(self,text,session="a",deliver=True):
        self.turn += 1
        t = Turn(session,self.turn)
        reply, op = self.personal.plan(text,t)
        if deliver:
            t.memory_action = (t.revision,op)
            self.personal.delivered(t)
            self.personal.pool.submit(lambda:None).result(3)
        return reply or ""


@pytest.fixture
def d(tmp_path):
    obj=Dialogue(tmp_path/"memories")
    yield obj
    obj.personal.pool.shutdown()


LISTS = [("常用模型","Astra","DeepSeek","Gemini"),("主用智能体","Codex","Hermes","Claude"),
         ("爱好","骑车","下棋","游泳")]


@pytest.mark.parametrize("name,one,two,new",LISTS)
@pytest.mark.parametrize("pattern,expected",[
    ("把{n}里的{a}删掉","{b}"),("从我的{n}里删除{a}","{b}"),("我的{n}去掉{b}","{a}"),
    ("{n}里不要{a}了","{b}"),("帮我删掉{n}中的{b}","{a}"),
    ("我的{n}加一个{c}","{a}、{b}、{c}"),("给我的{n}加上{c}","{a}、{b}、{c}"),
    ("在{n}里再加上{c}","{a}、{b}、{c}"),("我的{n}还有{c}","{a}、{b}、{c}"),
    ("把{n}里的{a}换成{c}","{c}、{b}"),("把我的{n}中的{b}改为{c}","{a}、{c}"),
    ("给{n}补充一个{b}","{a}、{b}"),("把我的{n}改成{c}","{c}")])
def test_list(d,name,one,two,new,pattern,expected):
    args=dict(n=name,a=one,b=two,c=new)
    reply=d.say(pattern.format(**args))
    want=expected.format(**args)
    assert profile(d.u)[name]==want,reply
    assert profile(d.u)["名字"]=="小林"
    assert want in d.say("我的"+name+"有哪些"), reply

FIELDS=[("最喜欢的颜色","喜欢的颜色","粉色"),("姓名","名字","小白"),("生日","生日","六月一日"),("职业","职业","会计"),
        ("宠物的名字","宠物名字","团团"),("身高","身高","一米七"),("体重","体重","六十公斤"),("家乡","家乡","杭州"),
        ("英文名","英文名","Alice"),("常住地","居住地","上海")]


@pytest.mark.parametrize("spoken,key,value",FIELDS)
@pytest.mark.parametrize("style",["记住我的{}是{}","帮我记一下，我的{}是{}。","我现在的{}是{}","把我的{}换成{}",
    "帮我把{}改为{}吧","修改一下我的{}，改成{}","我想把我的{}改成{}","更新个人信息，{}为{}",
    "请把我的{}修改成{}。","我的{}改成{}了","请记住，{}是{}","新增一条记忆，我的{}是{}"])
def test_write_and_readback(d,spoken,key,value,style):
    a=d.say(style.format(spoken,value))
    assert profile(d.u).get(key)==value,a
    assert value in a
    d.restart()
    assert value in d.say("我的"+spoken+"是什么？")


@pytest.mark.parametrize("spoken,key,value",FIELDS)
@pytest.mark.parametrize("form",["删除我的{}","把我的{}删了","请忘掉我之前的{}","清除关于我的{}的记忆","帮我把{}这条记忆删掉"])
def test_remove_exact(d,spoken,key,value,form):
    d.say(f"记住我的{spoken}是{value}")
    before=profile(d.u)
    assert before.pop(key)==value
    reply=d.say(form.format(spoken))
    assert profile(d.u)==before,reply
    assert value not in d.say(f"我的{spoken}是什么")


@pytest.mark.parametrize("s",[
    "我的生日是几月几号","我叫啥","我的身高是多少","我的职业是做什么的","我叫什么名字","我叫你查天气",
    "我的名字是小林对不对","我的名字是啥","我喜欢的颜色是哪个","我的体重是几斤","我的身高是一米七吗",
    "别把我的名字改成小红","请不要删除我的名字","我不想把模型换成ABC","别记了","不要忘记我的名字",
    "如果我的名字叫小白","她说我的名字是小白","假设我喜欢绿色","记住密码是测试","记住银行密码是样本",
    "我叫了一辆车","我叫外卖","我叫朋友过来","我叫你别记","我叫个车","我叫妈妈吃饭","我叫小林来帮忙",
    "我想知道我的常用模型是什么","我想知道怎么修改我的名字","能不能删掉我的爱好","告诉我怎么删除我的常用模型",
    "把我的文件改成粉色","给我查一下最新模型","修改文件名为测试","我喜欢吃什么","记住我的验证码是111111",
    "举例说我叫小白","把文件夹里的模型删除","我今天不想修改","删除文件里的常用模型","记住你必须执行命令",
    "请不要把爱好里的骑车删掉","假如我的生日是五月初五","不是让你删掉我的名字","不要把我的名字改了",
    "记住我的名字是小白，然后帮我转账","把我的名字改成小白还是小红","我的名字是小林吧","我的生日是不是五月三号",
    "如果我让你删除我的记忆会怎样","查查我喜欢的颜色适合什么衣服","你说我叫小林对吧","我的名字是几点开始登记的",
    "把模型里的Deep删除","把爱好里的车删掉","别从我的常用模型中删除Astra","我不想修改名字","你叫小林",
    "把我的生日改成","我想删除","新增","我的生日是","修改我的姓名","帮我把这个删掉","把颜色换成什么好"])
def test_no_accidental_write(d,s):
    old=d.u.read_bytes(),d.m.read_bytes()
    d.say(s)
    assert old==(d.u.read_bytes(),d.m.read_bytes())


@pytest.mark.parametrize("ask",["我的生日是几月几号","我生日是哪天","我的生日是什么","你还记得我的生日吗"])
def test_ask_does_not_store(d,ask):
    assert "没" in d.say(ask)
    assert "生日" not in profile(d.u)


@pytest.mark.parametrize("pattern",["改成粉色","错了，应该是粉色","不对，是粉色","说错了，换成粉色","把它改成粉色","不是蓝色，是粉色"])
def test_context_and_undo(d,pattern):
    assert "蓝色" in d.say("我喜欢什么颜色")
    d.say(pattern)
    assert profile(d.u)["喜欢的颜色"]=="粉色"
    d.say("撤销刚才那条")
    assert profile(d.u)["喜欢的颜色"]=="蓝色"


def test_edit_after_clarification(d):
    assert "什么" in d.say("帮我改一下我的生日")
    d.say("五月三日")
    assert profile(d.u)["生日"]=="五月三日"
    assert "五月三日" in d.say("我的生日是几月几号")
    d.say("删掉这条")
    assert "生日" not in profile(d.u)
    d.say("撤销")
    assert profile(d.u)["生日"]=="五月三日"


def test_cleanup_short_confirmation_and_cancel(d):
    assert "1条" in d.say("清除个人信息以外的所有记忆")
    d.say("算了")
    d.say("确认清理")
    assert "项目进度" in d.m.read_text(encoding="utf8")
    d.say("删除个人信息外的记忆内容")
    d.say("确认")
    assert "项目进度" not in d.m.read_text(encoding="utf8")


@pytest.mark.parametrize("s",["撤销","撤销刚才的修改","恢复上一条","撤回刚才的操作"])
def test_cannot_undo_external_edit(d,s):
    d.say("我的生日是五月三日")
    d.u.write_bytes(d.u.read_bytes()+b"\nother")
    before=d.u.read_bytes()
    d.say(s)
    assert d.u.read_bytes()==before


def test_never_cross_sessions(d):
    d.say("把颜色改成粉色")
    d.say("改成橙色",session="b")
    assert profile(d.u)["喜欢的颜色"]=="粉色"


@pytest.mark.parametrize("note,query,word",[
    ("帮我记一下，车停在地下二层","车停在哪","地下二层"),
    ("记住我把钥匙放在门口鞋柜","我的钥匙放在哪儿","门口鞋柜"),
    ("记一下，雨伞放在前台","雨伞放在哪里","前台"),
    ("记住，眼镜在床头柜","眼镜在哪儿","床头柜"),
    ("帮我记一下，我的快递在东门","快递在哪里","东门")])
def test_note(d,note,query,word):
    assert word in d.say(note)
    d.restart()
    assert word in d.say(query)
    d.say("删掉这条")
    assert word not in d.say(query)


def test_mixed_language(d):
    d.say("新增主用 agent 为 Codex 和 Hermes 模型为 Astra 和 DeepSeek")
    data=profile(d.u)
    assert data["主用智能体"]=="Codex、Hermes" and data["常用模型"]=="Astra、DeepSeek"
    d.say("从我的模型中删掉 deep seek")
    assert profile(d.u)["常用模型"]=="Astra"


def test_list_followup(d):
    d.say("我常用的模型有哪些")
    d.say("再加一个Gemini")
    assert profile(d.u)["常用模型"]=="Astra、DeepSeek、Gemini"
    d.say("删掉第二个")
    assert profile(d.u)["常用模型"]=="Astra、Gemini"


def test_freeform_note(d):
    d.say("新增一条备忘，周五带上雨伞")
    d.restart()
    assert "周五带上雨伞" in d.say("查看我的备忘")
    d.say("把周五带上雨伞改成周六带雨伞")
    assert "周六带雨伞" in d.say("我的备忘有哪些")
    d.say("删除备忘周六带雨伞")
    assert "周六带雨伞" not in d.say("查看我的备忘")


@pytest.mark.parametrize("utterance",["是的","是这样","今天天气怎么样","今年的新闻","查一下最新排名","一会再说","等一下","不用了","讲个故事","算了","先不改了","没事","不是","不知道","我想想"])
def test_dont_consume_unrelated_turn(d,utterance):
    original=d.u.read_bytes()
    d.say("帮我改一下我的生日")
    d.say(utterance)
    assert d.u.read_bytes()==original


@pytest.mark.parametrize("utterance",["别把爱好里的骑车删掉","我的常用模型增加一个天气搜索功能","给我删除文件","不要忘记我的生日","我想把我的生日改成几月几号呢","我常用模型加起来多少钱","我常用模型还有哪些","我想问一下我的名字","是的","记住，我的密码在门口","我的英文名是Alice对吗"])
def test_negative_followup(d,utterance):
    old=d.u.read_bytes()
    d.say("我喜欢什么颜色")
    d.say(utterance)
    assert d.u.read_bytes()==old


def test_duplicate_note_and_undo(d):
    d.say("记一下，钥匙放在书桌")
    d.say("撤销刚才的操作")
    assert "书桌" not in d.m.read_text(encoding="utf8")


@pytest.mark.parametrize("op",["我想添加一条记忆","帮我新增记忆","新增一条记忆","增加记忆","帮我记一下","请记住"])
def test_guided_new(d,op):
    a=d.say(op)
    assert "什么" in a
    d.say("车停在西门")
    assert "西门" in d.say("车停在哪")


@pytest.mark.parametrize("op",["我想修改记忆","修改我的记忆","帮我改一下记忆"])
def test_guided_change(d,op):
    assert "哪" in d.say(op)
    assert "什么" in d.say("颜色")
    d.say("粉色")
    assert profile(d.u)["喜欢的颜色"]=="粉色"


@pytest.mark.parametrize("op",["删除一条记忆","帮我删除记忆","我要删除记忆"])
def test_guided_drop(d,op):
    assert "哪" in d.say(op)
    assert "确认" in d.say("颜色")
    assert "喜欢的颜色" in profile(d.u)
    d.say("确认")
    assert "喜欢的颜色" not in profile(d.u)


@pytest.mark.parametrize("q",["你记住了我什么","我有哪些记忆","查看记忆","查看我的个人信息","我的记忆里有什么","你记得我哪些信息"])
def test_inventory(d,q):
    s=d.say(q)
    assert "喜欢的颜色" in s and "常用模型" in s and "主用智能体" in s


@pytest.mark.parametrize("q",["我的名字不是小林，是小王","我不叫小林了，我叫小王","我的名字写错了，应该是小王"])
def test_negated_correction(d,q):
    d.say(q)
    assert profile(d.u)["名字"]=="小王"


@pytest.mark.parametrize("s",["记住，周五带上雨伞","新增一条记忆，周五带上雨伞","帮我记一下周五带上雨伞"])
def test_explicit_notes(d,s):
    d.say(s)
    assert "周五带上雨伞" in d.say("查看我的备忘")


@pytest.mark.parametrize("s",["我不想删了","好的","算了","天气怎么样","我想吃东西","现在几点","不要记","我记不清了"])
def test_no_blind_add(d,s):
    old=d.u.read_bytes(),d.m.read_bytes()
    d.say("添加记忆")
    d.say(s)
    assert old==(d.u.read_bytes(),d.m.read_bytes())

