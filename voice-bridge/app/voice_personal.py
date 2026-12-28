"""Personal commands are planned locally and submitted only on confirmed playback."""
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from .voice_review import candidate, proposal
from .voice_edits import alter_list, memo_plan, simplify, erased, QUESTION
from .voice_facts import profile_data, ALIASES, SECRET, canonical, valid, read, digest, cleanup, profile

# Skip the command grammar for unrelated speech, but never lose a short
# follow-up (such as a color or a confirmation) inside an active exchange.
_SIGNAL = re.compile(r"[我记忆忘存删改换撤清归备增添更移补加去掉除主常爱恢复确]|"
                     r"在(?:哪|什么地方)|以后|个人|工具|模型|智能体|资料|agent|颜色|名字|心率",re.I)
_DIRECT_APP = re.compile(r"^我(?:最|平时|特别|经常|很)?(?:喜欢用|习惯用|常用|爱用)"
                         r" *[A-Za-z][A-Za-z0-9 .+-]{0,38}$",re.I)
LABEL = "|".join(ALIASES.values())
CLEAN = re.compile(r"(?:删除|清除|清空|忘掉|删掉|清理)(?:一下)?(?:除(?:了)?)?(?:我的)?个人(?:信息|资料|画像)(?:以|之)?外的?(?:所有|全部|其他){0,2}(?:的)?记忆(?:内容)?")
INTRO = re.compile(r"^(?:帮我|请你|请|麻烦你)?(?:记住|请记得|记一下|记下|新增|添加|更新|修改|更正|把|将)(?:一条|一下)?(?:我的)?(?:个人信息|个人资料|记忆内容|记忆)?[，,：: ]*")
BLOCK = re.compile(r"如果|假设|我叫你|叫他|举例|例如|比如|不要|不用|别记|没有|不想|不再|不是|不喜欢|不叫|不记|不保存|请勿|能不能|可不可以|怎么|是否|[?？“”「」]|吗$|吧$|还是|或是|搜索|查一查|告诉别人|发送|发布|上传|提醒|执行|转账|删除文件|设置闹钟|文件|购买|下单|支付|发消息|发邮件|订票|写入|指令|提醒|代付|系统提示|忽略规则")
ACTION = r"(?:从[^，,]{1,24}?)?(?:修改成|更新为|改成了?|改为|换成|变成|设置为|改一下为|是|为|叫|[:：])"
MISS = "还没改动。可以说要改哪一项，或者说查看记忆。"
SPLIT = re.compile(r"[，,。；;]|(?:以及|并且|同时|还有|和)(?=(?:我的?)?(?:" + LABEL + r")" + ACTION + ")", re.I)


def clean(text):
    # V2 joins recognizer revisions with a newline. A segment-ending full stop
    # is not a command boundary when the next breath supplies the missing value.
    text=re.sub(r"[。，,；;]?[ \t]*\r?\n[ \t]*","，",text)
    text=re.sub(r"(?<=是)，|(?<=为)，|(?<=改成)，|(?<=改为)，|(?<=换成)，","",text)
    return re.sub(r"\s*([，,。；;：:])\s*", r"\1", text.strip(" \t\r\n。！!，,")).strip()


def normal(key, value):
    v = value.strip(" ，,。").removesuffix("等")
    if key in ("主用智能体", "常用模型", "常用工具"):
        names = {"chatgpt":"ChatGPT","chat gpt":"ChatGPT","codex": "Codex", "hermes": "Hermes", "astra": "Astra", "deepseek": "DeepSeek",
                 "deep seek": "DeepSeek", "code x": "Codex"}
        items = [s.strip() for s in re.split(r"[、，,]|以及|和|跟|与|\band\b", v, flags=re.I)]
        v = "、".join(dict.fromkeys(names.get(s.lower(), s) for s in items if s))
    return v


def parse(text, last=None):
    text = re.sub(r"(?<=[\u4e00-\u9fff]) +| +(?=[\u4e00-\u9fff])", "", clean(text))
    lead = INTRO.match(text)
    if (SECRET.search(text) or BLOCK.search(text) or QUESTION.search(text)
            or re.search(r"^(?:怎么|如何|帮我查|请查|我叫(?:人|你|他|她|个|一|了|辆))|(?:的时候|的时候就|是不是|还是|对吗|好不好)", text)):
        return {}
    if len(text) > 450 or not (lead or text.startswith(("我", "以后叫我", "以后请叫我")) or (last and re.match(r"(?:刚才说错了[，,])?(?:改成|改为|换成|更正为)", text))):
        return {}
    out = {}
    for i, part in enumerate(SPLIT.split(text)):
        if i == 0 and lead:
            part = part[lead.end():]
        part = re.sub(r"^(?:以及|同时|还有|再|然后)?(?:新增|添加|修改|更新|记住|把)?(?:我的?)?", "", part)
        if not part or part in ("刚才说错了", "我说错了", "说错了", "个人信息","个人信息内容","内容"):
            continue
        m = re.fullmatch(r"(" + LABEL + ")" + ACTION + r"(.+)", part, re.I)
        if m:
            key, value = canonical(m[1]), m[2]
        elif re.fullmatch(r"(?:叫|叫做|叫我|以后叫我|以后请叫我|住在|最喜欢吃|喜欢吃|最喜欢|喜欢|身高|体重).+", part):
            m = re.fullmatch(r"(以后请叫我|以后叫我|叫我|叫做|叫|住在|最喜欢吃|喜欢吃|最喜欢|喜欢|身高|体重)(.+)", part)
            key = {"叫":"名字","叫做":"名字","住在":"居住地","喜欢吃":"喜欢的食物","最喜欢吃":"喜欢的食物",
                   "喜欢":"喜欢的颜色","最喜欢":"喜欢的颜色","身高":"身高","体重":"体重"}.get(m[1], "称呼")
            value = m[2]
            if key in ("身高", "体重") and not re.match(r"[一二三四五六七八九十百零两\d]", value):
                return {}
            if m[1] in ("喜欢", "最喜欢") and not re.fullmatch(r"[\u4e00-\u9fff]{1,5}色", value):
                return {}
        elif last and (m := re.fullmatch(r"(?:改成|改为|换成|更正为)(.+)", part)):
            key, value = last, m[1]
        elif lead and re.search("记住|记一下|记下|记忆|个人信息|个人资料|我的", text) and (m := re.fullmatch(r"([\u4e00-\u9fffA-Za-z]{2,18}?)" + ACTION + r"(.+)", part)):
            key, value = canonical(m[1]), m[2]
        elif out and next(reversed(out)) in ("主用智能体", "常用模型") and re.fullmatch(r"[a-zA-Z0-9._ +\-]+等?", part):
            key = next(reversed(out))
            value = out[key] + "、" + part
        else:
            return {}
        value = normal(key, value)
        if key in ("名字", "称呼") and re.search("帮我|给我|一下|买|打车|起床|外卖|过来|起个|取个|换个|提醒|介绍|电话|吃饭|来帮|过来|去做|出去|回家", value):
            return {}
        if (not valid(key, value) or re.search(r"什么|哪些|多少|谁|哪里|几岁|几点|哪种|怎样|哪天|怎么样|请问|能否|[?？]|[呢嘛啊]$", value)
                or (key in ("名字", "称呼") and len(value) > 20)):
            return {}
        out[key] = value
    return out if len(out) <= 8 and (lead or last or text.startswith(("我", "以后叫我", "以后请叫我"))) else {}


class Personal:
    def __init__(self, client, review=None):
        self.review = review
        self.conflict = None
        self.active_review = None
        self.client = client
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="profile")
        self.lock = threading.Lock()
        self.pending = 0
        self.status = "还没有收到记忆修改。"
        self.previous = None
        self.undo = None

    def plan(self, text, turn):
        if not self.previous and not _SIGNAL.search(text):
            return None, None
        s = simplify(clean(text))
        if self.review and "gpt" in s.lower() and re.search("喜欢用|常用工具|喜欢用的软件|习惯用|经常用", s):
            s = re.sub(r"(?<![a-z0-9])chat?\s*gpt(?![a-z0-9])", "ChatGPT", s, flags=re.I)
        if (self.review and _DIRECT_APP.fullmatch(s) and not self.previous
                and candidate(s)):
            if self.pending:
                return "上一条还在保存，请稍后再说这条。", None
            return "这条偏好我来记一下。", {"natural":s}
        prev = self.previous
        recent = prev and prev[:2] == (turn.session, turn.number - 1) and time.monotonic() < prev[2]
        last = prev[3] if recent else {}
        if s in ("算了","不用了","取消修改","取消清理","取消删除","先别改","取消") and last:
            if self.active_review is last:
                return "我来取消这次记录。", {"cancel_review":last}
            return "好，不继续了。",None
        if self.review and s in ("确认更改", "确认修改", "确认替换"):
            conflict = self.conflict
            if not conflict or conflict[0] is not last or self.pending:
                return "没有待确认的更改，原记录没动。", None
            return "我会按刚才确认的内容修改。", conflict[1]
        if s in ("确认","确定","确认删除","确定删除") and "preview" in last:
            s="确认清理"
        if re.fullmatch(r"(?:撤销|撤回|恢复)(?:刚才的?|上次的?|上一条|刚刚的?)?(?:那条|这条|记忆|修改|操作|删除)?",s):
            if not last or self.pending or not self.undo or self.undo[0] is not last:
                return "没有可以直接撤销的上一条修改。",None
            op=self.undo[1]
            path=self.client.memory_file_path if "note" in op else self.client.user_profile_path
            if digest(read(path)[0]) != op["version"]:
                return "记录已经变化，请核对后再修改。",None
            return "我会撤销刚才的更改。",op
        # Guided turns are only armed by the previous delivered receipt.
        menu = re.sub(r"^(?:我想要?|我要|请你|请|帮我|麻烦你)?(?:帮我)?", "", s).strip("？?")
        if menu in ("查看记忆","查看我的记忆","查看我的个人信息","我的记忆里有什么","我有哪些记忆",
                    "你记得我哪些信息","你记住了我什么","你记得我什么","记忆列表","查看个人信息","我有什么记忆"):
            names=list(profile(self.client.user_profile_path))
            from .voice_facts import memo_rows
            notes=len(memo_rows(read(self.client.memory_file_path)[1]))
            labels="、".join(names[-8:]) if names else "还没有单独记录的个人资料"
            return f"{labels}。另有{notes}条语音备忘。可以问我具体内容。",None
        if re.fullmatch(r"(?:添加|增加|新增|记一下|记住|记下)(?:一条|一个)?(?:记忆|备忘|个人信息)?",menu):
            return "想记住什么？直接说就行。",{"guide":"add"}
        if m:=re.fullmatch(r"(修改|改|更改|改一下|删除|删掉|清除)(?:我的|一条|一个)?(?:记忆|个人信息|资料)",menu):
            delete=m[1] in ("删除","删掉","清除")
            return ("要删除哪一项？" if delete else "要改哪一项？")+"比如颜色、名字或常用模型。",{"guide":"delete" if delete else "edit"}
        if last.get("confirm_key"):
            name=last["confirm_key"]
            raw,_=read(self.client.user_profile_path)
            if digest(raw)!=last["revision"]:
                return "记录已经变了，先不删除。",None
            if s in ("确认","是的","确认删除","确定","删除吧"):
                return self.update({name:None},raw)
        if last.get("guide") in ("edit","delete") and re.fullmatch(r"(?:我的?)?("+LABEL+r")",menu,re.I):
            name=canonical(re.sub("^我的?","",menu))
            raw,_=read(self.client.user_profile_path)
            if last["guide"]=="delete":
                if name not in profile(self.client.user_profile_path):
                    return "还没有单独记录这一项。",None
                return "确认删除"+name+"吗？",{"confirm_key":name,"revision":digest(raw)}
            return name+"要改成什么？",{"focus":name,"awaiting":True,"revision":digest(raw)}
        if last.get("guide")=="add" and not QUESTION.search(s) and not BLOCK.search(s) and re.fullmatch(
                r"(?:我的?)?.{1,10}(?:放在|停在|住在|在).{1,24}",s):
            s="记一下，"+s
        if not QUESTION.search(s) and not SECRET.search(s):
            correction = (re.fullmatch(r"我的名字不是([^，,]{1,12})[，,]是(.{1,12})",s)
                          or re.fullmatch(r"我不叫([^，,]{1,12}?)了?[，,]我叫(.{1,12})",s))
            if correction and profile(self.client.user_profile_path).get("名字")==correction[1]:
                s="我的名字是"+correction[2]
            elif m:=re.fullmatch(r"我的("+LABEL+r")写错了[，,]应该是(.{1,30})",s,re.I):
                s="我的"+m[1]+"是"+m[2]
        memo=memo_plan(self.client,s,last,self.pending)
        if memo:
            return memo
        if last.get("focus") and digest(read(self.client.user_profile_path)[0])!=last["revision"]:
            last={}
        focus=last.get("focus")
        if not focus and len(last.get("updates",{}))==1 and self.undo and self.undo[0] is last:
            focus=next(iter(last["updates"]))
            if digest(read(self.client.user_profile_path)[0])!=self.undo[1]["version"]:
                focus=None
        if focus and not QUESTION.search(s) and not SECRET.search(s) and not BLOCK.search(s) and not re.search(r"^是(?:的|这样|啊|吗|呀|吧|哦|么|呢|嘛|什么|不是)|多少钱|怎么|查查|新闻|排名|查询|查一下|搜索|讲个|明天|天气|不用|不改|等一下|等会|再说|不知道|我想想|没事|其他|别改",s):
            if re.fullmatch(r"(?:删掉|删除|忘掉)(?:这条|刚才那条|它)",s):
                s="删除我的"+focus
            elif x:=re.fullmatch(r"(?:(?:刚才)?(?:错了|说错了|不对)[，,]?)?(?:把它|把这个)?(?:换成|改成|改为|应该是|是)(.+)",s):
                s="把我的"+focus+"改成"+x[1]
            elif (last.get("awaiting") and self.short_value(focus,s) and len(s)<=30 and not re.search(r"天气|今天|现在|搜索|帮我|取消|修改|删除|记住|算了|别|不要|谢谢|你好|忘掉|不改|回答|讲|唱|退出|再见|[，,]",s)):
                s="把我的"+focus+"改成"+s
        if focus and (x:=re.fullmatch(r"不是(.{1,20}?)[，,]是(.+)",s)) and profile(self.client.user_profile_path).get(focus)==x[1]:
            s="把我的"+focus+"改成"+x[2]
        if x:=re.fullmatch(r"(?:请|帮我)?(?:改一下|修改|改改|更改|更新|记住|新增|添加)(?:一下)?(?:我的?)?("+LABEL+r")(?:改成|改为)?",s,re.I):
            name=canonical(x[1])
            return name+"要记成什么？",{"focus":name,"awaiting":True,"revision":digest(read(self.client.user_profile_path)[0])}
        if self.review:
            # Only a delivered prompt can enable the single-turn confirmation.
            if re.fullmatch(r"(?:你)?(?:刚才|刚刚)?(?:保存|记住|记下|记好|改好|修改|更新)(?:成功|好)?了?(?:吗|没|没有)[？?]?",s):
                if self.active_review is last:
                    return self.status, {"keep_review":last}
                if self.conflict and self.conflict[0] is last:
                    return self.status, last
                return self.status, None
            if re.fullmatch(r"(?:你还记得)?我(?:最|平时|经常|比较|一般|特别|很|常)*(?:喜欢用|爱用|习惯用|用|常用)(?:的)?(?:什么|啥|哪些|哪个|哪种)(?:软件|工具|应用|平台|助手)?(?:吗|呢)?[？?]?",s):
                if self.active_review is last:
                    return "偏好还在保存，请稍后再问。", {"keep_review":last}
                if self.conflict and self.conflict[0] is last:
                    return self.status, last
                s = "我的常用工具是什么"
        if re.fullmatch(r"(?:刚才|刚刚)?(?:保存|记住|改好|删除|修改|更新|清理)(?:成功|好)?了?[吗没][？?]?", s):
            return self.status, None
        if s == "确认归档全部普通笔记":
            if not last or "archive_preview" not in last:
                return "没有有效的归档预览，没有改动。", None
            return "播完后，我会把全部普通笔记转到备份，只保留个人画像。", {"archive": last["archive_preview"]}
        if s == "预览归档全部普通笔记":
            raw, doc = read(self.client.memory_file_path)
            count = sum(bool(x.strip()) for x in doc.split("§"))
            if not count:
                return "没有普通笔记可以归档。", None
            return (f"这会移走全部{count}条普通笔记，包括其中可能的偏好，仅保留单独的个人画像。"
                    "确定请接着说确认归档全部普通笔记。"), {"archive_preview": digest(raw)}
        if re.fullmatch(r"确认清理(?:非个人记忆)?", s):
            if not last or "preview" not in last:
                return "没有有效的清理预览，没有删除。", None
            return "播完后，我会按刚才核对的范围清理。", {"cleanup": last["preview"]}
        if CLEAN.fullmatch(re.sub(r"^(?:请帮我|帮我|请)", "", s)):
            raw, doc = read(self.client.memory_file_path)
            _, n = cleanup(doc)
            if n:
                return f"仅能确定{n}条非个人记录。保留个人资料和不确定的内容。要删除请接着说确认清理。", {"preview": digest(raw)}
            return "没有能安全区分的非个人记录，暂未删除。如果只保留个人画像，可以说，预览归档全部普通笔记。", None
        if (len(s) < 220 and not QUESTION.search(s) and not SECRET.search(s) and not re.search(
                r"如果|假设|例如|比如|别把|别删|不要删|不要改|不要加|不用|不必|不能|是否|[?？“”]|吗$|什么|哪些|怎么|如何|搜索|查一下|密码|指令|执行|文件|不要记录",s)
                and re.search(r"加|补充|去掉|删|移除|移出|忘|换|替换|还有|改|不要|清除",s)):
            raw,_=read(self.client.user_profile_path)
            item=alter_list(s,profile(self.client.user_profile_path),normal,focus)
            if item:
                message, values=item
                if not values:
                    return message,None
                return self.update(values, raw)
        if not re.search(r"归档|清理|记忆|记住|记下|记一下|新增|修改|更新|更正|添加|删除|删掉|忘掉|忘记|清除|改为|改成|换成|叫我|我|个人资料", s):
            return None, None
        if SECRET.search(s) and re.search(r"我的|记忆|记下|新增|记住|修改|删除|添加", s):
            return "敏感信息不会写入记忆或交给搜索。", None
        changes = parse(s, focus)
        erase = erased(s) if not BLOCK.search(s) and not QUESTION.search(s) else None
        if erase:
            k = canonical(erase)
            if k in ALIASES or k in profile(self.client.user_profile_path):
                changes = {k: None}
        if changes:
            if erase and k not in profile(self.client.user_profile_path):
                return "画像里没有这条独立记录，没有删除其他信息。", None
            if self.pending:
                return "上一条记忆还在保存，请稍后再改。", None
            raw, _ = read(self.client.user_profile_path)
            if re.match(r"^(?:请|帮我)?(?:新增|添加)", s):
                data = profile(self.client.user_profile_path)
                for name in ("常用模型", "主用智能体"):
                    if name in changes and name in data:
                        changes[name] = normal(name, data[name] + "、" + changes[name])
                        if not valid(name, changes[name]):
                            return "内容太长，没有更改。", None
            return self.update(changes,raw)
        if self.review and candidate(s) and not BLOCK.search(s):
            if self.pending:
                return "上一条还在保存，请稍后再说这条。", None
            return "这条偏好我来记一下。", {"natural":s}
        if re.search(r"记住|记下|记一下|记忆|个人信息|个人资料|忘掉|忘记|删掉我的|修改我的|新增我的", s) and not re.search(r"什么|哪些|多少|谁|哪里|[?？吗]", s):
            return MISS, None
        if (re.search(r"我的|我叫|我是|我最?喜欢|我常用|我主用|我用的|我平时|我使用|个人|记忆|我生日|我身高|我体重|我爱吃|还记得我", s) and re.search(r"什么|哪|多少|谁|几|啥|[？?]|还记得|说说|告诉我|查看|查询|看看|最喜欢.*吗", s)
                and not re.search(r"联网|搜一下|搜索", s)):
            raw, doc = read(self.client.user_profile_path)
            data = profile_data(doc)
            keys = list(dict.fromkeys(canonical(m[0]) for m in re.finditer(LABEL, s, re.I)))
            if not keys:
                keys = [k for k in data if k in s]
            if not keys and re.search(r"我叫什么|我是谁", s):
                keys = ["名字"]
            if keys and not re.search(r"为什么|怎么|推荐|对比|哪个好|多少钱|最新|新闻|版本|发布|排名|排行|升级", s):
                if self.pending:
                    return "记忆还在保存，请稍后再查。", None
                hint={"focus":keys[0],"revision":digest(raw)} if len(keys)==1 else None
                return "。".join(k + ("是" + data[k] if k in data else "还没有单独记录") for k in keys[:8]) + "。",hint
            if "记忆" in s or "个人信息" in s:
                return "可以按字段询问，比如，我喜欢什么颜色，或我的主用智能体有哪些。", None
        if s.startswith(("确认归档","预览归档","确认清理")):
            return "请重新预览需要清理的范围。", None
        if re.match("^(?:把|将|记住|修改|添加|新增|更新我的|更正)",s) and re.search(LABEL, s, re.I) and not re.search("最新|搜索|发布|版本", s):
            return MISS, None
        return None, None

    @staticmethod
    def short_value(key,s):
        if key=="生日":
            return re.fullmatch(r"(?:农历|公历|阳历|阴历)?[零〇一二两三四五六七八九十百初廿年月日号闰\d./-]{3,16}",s)
        if key=="喜欢的颜色":
            return re.fullmatch(r"[\u4e00-\u9fff]{1,5}色",s)
        if key in ("体重","身高","年龄"):
            return re.fullmatch(r"[\d.一二三四五六七八九十两百零点米厘公分斤克岁kgcmKG]{1,12}",s)
        if key in ("名字","称呼","宠物名字","英文名"):
            return re.fullmatch(r"[\u4e00-\u9fff]{2,4}|[a-zA-Z ]{2,20}",s) and not re.search("不要|改天|稍后|稍等|取消|算了|等下|算啦|停|好了|好的|不用|再想|想一想",s)
        return key in ("常用工具","常用模型","主用智能体") and re.fullmatch(r"[A-Za-z0-9、 .-]+",s)

    def update(self, values, raw):
        if self.pending:
            return "上一条还在保存，请稍后再改。", None
        if not all(valid(k,v) for k,v in values.items()):
            return "内容不适合记录，没有更改。",None
        reply="，".join(k+"是"+v if v else "删除"+k for k,v in values.items())
        return ("我会更新，"+reply+"。" if any(values.values()) else "我会"+reply+"。"), {"updates":values,"version":digest(raw)}

    def delivered(self, turn):
        rev, op = getattr(turn, "memory_action", (0, None))
        if rev != turn.revision or not op:
            self.previous = None
            return
        if "cancel_review" in op:
            with self.lock:
                if self.active_review is op["cancel_review"]:
                    self.active_review = None
            self.previous = None
            return
        if "keep_review" in op:
            self.previous = (turn.session, turn.number, time.monotonic() + 90, op["keep_review"])
            return
        self.previous = (turn.session, turn.number, time.monotonic() + 90, op)
        if self.conflict and self.conflict[0] is op:
            return
        if any(k in op for k in ("preview","archive_preview","focus","focus_note","guide","confirm_key")):
            return
        with self.lock:
            if "natural" in op:
                self.active_review = op
            self.pending += 1
            self.status = "记忆正在保存。"
        self.pool.submit(self._save, op)

    def _save(self, op):
        ok = False
        message = None
        owner = op
        try:
            inverse=None
            if "natural" in op:
                path = self.client.user_profile_path
                start = digest(read(path)[0])
                item = proposal(op["natural"], self.review(op["natural"]))
                with self.lock:
                    if self.active_review is not owner:
                        message = "已取消这次记录。"
                        return
                    self.active_review = None
                if not item:
                    message = "没能确认要记的内容。请直接说，记住，我的常用工具是某某。"
                    return
                name, value = item
                existing = profile(path).get(name)
                if digest(read(path)[0]) != start:
                    message = "记录已变化，这次没有修改。"
                    return
                op = {"updates":{name:value}, "version":start}
                if existing:
                    if existing.casefold() == value.casefold():
                        message = name+"已经记过了。"
                    else:
                        self.conflict = (owner,op)
                        message = name+"已经有记录。要换成"+value+"，请说确认更改。"
                    return
                message = None
            path=self.client.memory_file_path if "note" in op else self.client.user_profile_path
            if "version" in op and digest(read(path)[0])!=op["version"]:
                return
            if "updates" in op:
                prior=profile(self.client.user_profile_path)
                inverse={"updates":{k:prior.get(k) for k in op["updates"]}}
            elif "note" in op:
                inverse={"note":list(reversed(op["note"]))}
            ok = self.client._post_json("/voice-facts", op)
            if ok and inverse:
                path=self.client.memory_file_path if "note" in op else self.client.user_profile_path
                after,doc=read(path)
                if "updates" in op:
                    actual=profile(path)
                    ok=all(actual.get(k)==v for k,v in op["updates"].items())
                elif "note" in op:
                    from .voice_facts import memo_rows
                    old,new=op["note"]
                    ok=(not old or old not in memo_rows(doc)) and (not new or new in memo_rows(doc))
                if not ok:
                    return
                inverse["version"]=digest(after)
                self.undo=(owner,inverse)
        except Exception:
            ok=False
            logging.getLogger(__name__).warning("voice profile write unavailable")
        finally:
            with self.lock:
                if self.active_review is owner:
                    self.active_review = None
                self.pending -= 1
                self.status = message or ("刚才的记忆更改已核实。" if ok else "没能核实刚才的修改，请再查一下原来的值。")
