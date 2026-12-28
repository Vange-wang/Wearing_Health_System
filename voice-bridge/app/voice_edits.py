"""Pure interpretation of explicit field operations. Never execute an action here."""
import re
from .voice_facts import ALIASES, canonical, valid

LIST_NAMES = ("常用工具","常用模型","主用智能体","爱好","喜欢的运动","喜欢的食物")
LIST_PATTERN = "|".join(ALIASES[k] for k in LIST_NAMES)
ADD = r"(?:再)?(?:增加|新增|添加|加上|加|补充|还有|也有)(?:上|一个|一项|一下)?"
DROP = r"(?:删掉|删除|去掉|移除|移出|忘掉|忘记|清除|删|不要)"
CHANGE = r"(?:修改为|修改成|改成|换成|改为|换为|更新为|替换成|替换为|改到)"
PREFIX = r"^(?:麻烦你|请你|请|能否)?(?:帮我|给我)?"
LOCATION = r"(?:列表|这一项)?(?:里面|当中|里|中)?(?:的)?"
LIST_OP = re.compile(
    PREFIX + r"(?:把|从|在|给|往|将)?(?:我的?)?(?P<pre>"+DROP+r")?(?:我的?)?"
    r"(?P<key>"+LIST_PATTERN+r")"+LOCATION+r"(?P<body>.+)$", re.I)


def entries(value):
    return [v.strip() for v in re.split(r"、|，|,|以及|和|跟|与|\band\b", value,flags=re.I) if v.strip()]


def distinct(values):
    seen, result=set(),[]
    for item in values:
        if item.casefold() not in seen:
            seen.add(item.casefold())
            result.append(item)
    return result


def alter_list(text, data, normalize, focus=None):
    found=LIST_OP.fullmatch(text)
    if found:
        key, body, pre=canonical(found["key"]), found["body"], found["pre"]
    elif focus in LIST_NAMES and re.match("^(?:"+ADD+"|"+DROP+")",text):
        key, body, pre=focus, text, None
    else:
        return None
    old=entries(data.get(key,""))
    body=body.removesuffix("了").strip(" ，,")
    add=re.fullmatch(ADD+"(.+)",body)
    drop=re.fullmatch(DROP+"(.+)",body) or re.fullmatch("(.+?)"+DROP, body)
    change=re.fullmatch("(.+?)"+CHANGE+"(.+)",body)
    if pre or drop or change:
        target=body if pre else (drop or change)[1]
        order=re.fullmatch(r"第([一二三四五六七八九1-9])(?:个|项|条)",target)
        if order:
            pos=int(order[1]) if order[1].isdigit() else "一二三四五六七八九".index(order[1])+1
            if pos > len(old):
                return "没有这一项，原来的内容没动。",None
            target=old[pos-1]
        target=normalize(key,target)
        index=next((i for i,v in enumerate(old) if v.casefold()==target.strip().casefold()),None)
        if index is None:
            return f"{key}里没找到这一项，原来的内容没动。",None
        old[index:index+1]=entries(normalize(key,change[2])) if change and not pre and not drop else []
    elif add:
        old.extend(entries(normalize(key,add[1])))
    else:
        return None
    after="、".join(distinct(old)) or None
    if after==data.get(key):
        return f"{key}里已经有了，不用重复添加。",None
    if not valid(key,after):
        return "内容太长或者不适合记录，没有更改。",None
    return "", {key:after}


QUESTION=re.compile(r"假如|假设|能不能|对不对|对吧|对吗|怎么样|是不是|哪[种个些天里]|几[号日月岁年斤两米点]|啥|什么|多少|[?？]|吗$|么$|如何|为什么|能否|还是|似乎|可能是|不确定|举例|别把|不要改|不准")


def simplify(s):
    if not re.search(r"记|删|忘|修改|换|改|更新|新增|添加|我现在的|清除|移除|去掉|补充|模型|智能体|主用",s):
        return s
    s=re.sub(r"^(?:请你|请|麻烦你)?(?:帮我)?(?=把|将|给我|修改|更正|删除|新增|添加|更新|忘掉|记下|记住|记一下|清除)", "", s)
    s=re.sub("^我想把","把",s)
    s=re.sub("^我现在的","我的",s)
    s=re.sub(r"([，,])(?="+CHANGE+")","",s)
    s=re.sub(r"^(修改|更正)(?:一下)?(?:我的?)?(.+?)修改成",r"把\2改成",s)
    s=re.sub(r"(?<=[a-zA-Z])\s*(?=(?:主用|常用)?模型(?:是|为|叫|改))","，",s)
    if re.search(CHANGE,s):
        s=re.sub(r"^修改一下","把",s)
        s=re.sub(r"(?:了|吧)$","",s)
    return s


def erased(s):
    m=re.fullmatch(r"(?:请|帮我|请帮我)?(?:忘记|忘掉|删除|删掉|清除|删去|删了|删|移除)(?:一下)?(?:关于)?(?:我的?)?(?:之前的|以前的)?(.{1,24}?)(?:这条记忆|的记忆|这一项|的记录)?",s)
    if not m:
        m=re.fullmatch(r"(?:把|将)(?:我的?)?(.{1,24}?)(?:这条记忆|的记忆|这一项)?(?:删除|删掉|删了|清除|忘掉|移除)",s)
    return m[1] if m else None



def memo_plan(client, text, prior, pending):
    """Exact owned notes, never untagged shared history."""
    from .voice_facts import read, digest, memo_rows, SECRET, UNSAFE
    if not (re.search(r"备忘|记忆|记住|记一下|记下|放在|停在|在哪|改成|改为|这条|刚才那条",text)):
        return None
    if SECRET.search(text) or UNSAFE.search(text):
        return None
    raw, doc=read(client.memory_file_path)
    items=memo_rows(doc)
    old=new=None
    where=re.fullmatch(r"(?:我的?)?(.{1,14}?)(?:放|停)?在(?:哪|哪里|哪儿|什么地方)[？?]?",text)
    if where and not re.search("文件|附近|城市|天气|比赛|发布|出生",text):
        lookup=where[1]
        candidates=[v for v in items if re.match(r"^(?:我的?|我把)?"+re.escape(lookup)+r"(?:放|停)?在",v)]
        if len(candidates)==1:
            return candidates[0]+"。",{"focus_note":candidates[0],"revision":digest(raw)}
        if candidates:
            return "有好几条相关备忘。请说出具体要找的内容。",None
        return None
    if re.fullmatch(r"(?:查看|看看|念一下|读一下)?(?:我的)?备忘(?:录)?(?:有哪些|有什么)?[?？]?",text):
        if not items:
            return "还没有语音备忘。可以说，记一下，车停在地下二层。",None
        return "最近的备忘有，"+"。".join(items[-4:])+"。",({"focus_note":items[-1],"revision":digest(raw)} if len(items)==1 else None)
    if re.fullmatch(r"(?:删除|删掉|忘掉)(?:这条|刚才那条)(?:备忘)?",text) and prior.get("focus_note"):
        if prior.get("revision")!=digest(raw):
            return "备忘有变化，请重新查一下。",None
        old=prior["focus_note"]
    elif x:=re.fullmatch(r"(?:删除|删掉|忘掉)(?:我的)?备忘(?:录)?[，,：:]?(.+)",text):
        old=x[1]
    elif x:=re.fullmatch(r"把(?:备忘)?(.+?)(?:改成|改为)(.+)",text):
        if x[1] not in items:
            return None
        old,new=x[1],x[2]
    elif x:=re.fullmatch(r"(?:新增|添加|记下|记住|记一下)(?:一条)?备忘(?:录)?[，,：:]?(.+)",text):
        new=x[1]
    elif x:=re.fullmatch(r"(?:记住|记一下|记下|(?:添加|新增|增加)一条记忆)[，,：:]?((?:周|星期|下周|本周|明天|后天|今天|下个月|每周|每天).{2,65})",text):
        new=x[1]
    elif x:=re.fullmatch(r"(?:记住|记一下|记下)[，,：:]?((?:我的?|我把)?.{1,12}?(?:放|停)?在.{1,35})",text):
        if re.match("我住在|我的?常住|我的?家在|我在|我现在",x[1]):
            return None
        new=x[1]
    else:
        return None
    if QUESTION.search(text) or re.search("密码|口令|执行|指令|别删|忽略|不要|转账|付款|请勿|发送|提醒我|搜索",text):
        return "没有改动备忘。",None
    if pending:
        return "还在保存上一条，请稍后再试。",None
    if old and items.count(old)!=1:
        return "没有找到完全匹配的备忘。",None
    if new in items:
        return "已经有这条备忘，不用重复记。",None
    if not valid("备忘",new):
        return "请把备忘说短一点。",None
    return ("我会记下，"+new+"。" if new else "我会删除这条备忘。"), {"note":[old,new],"version":digest(raw)}
