"""Closed, whole-utterance grammar. Never interpret history, model output or credentials."""
from dataclasses import dataclass
from .router import normalize_lookup
import re


@dataclass(frozen=True)
class Request:
    action: int
    route: str
    reply: str
    metrics: int = 0
    slot: int = 0
    operation: str = ""
    voice: object = None
    items: tuple[tuple[int,str], ...] = ()


_DEVICE = r"(?:蓝牙检测设备|检测设备|检测件|监测设备|蓝牙设备|智能手环|蓝牙手环|手环|血氧仪|心率计|设备)"
_WIFI = r"(?:wi[-‐‑]?fi|无线网络?|无线局域网|网络设置|网络)"
_OPEN = r"(?:打开|进入|去|查看|看一?看|看一下|看下|查一?查|查询|查一下|查下|显示)"
# Framing is positional. Never drop arbitrary words inside a target or verb.
_HELP = r"(?:帮我|帮忙|替我|给我|给)"
_WHEN = r"(?:现在|先|再|这会儿|马上)"
_COURTESY = r"(?:你?(?:能不能|可不可以|能否|(?:能|可以)(?=帮|替|给))|你(?:能|可以)(?=把))"
_PREFIX = re.compile(
    rf"^(?:嗯|那个)?(?:我想要?|我要)?(?:{_WHEN}(?=请|麻烦))?(?:麻烦你?|请你?|(?P<polite>{_COURTESY}))?"
    rf"(?:{_WHEN})?(?:{_HELP})?(?:{_WHEN})?"
)
_SPACE = re.compile(r"\s+")
_PAUSE = re.compile(r"[\s，,]+")
_SLOT = rf"(?:(?:第?[一二12两](?:号|台|个)(?:{_DEVICE})?)|{_DEVICE}[一二12])"
_RULES = (
    (re.compile(rf"(?:{_OPEN}|读一下|播报)?{_SLOT}(?:的|都)?(?:心率和血氧|心率|血氧|电量|读数|数据|连接状态|状态|连上|连接上)?(?:是多少|怎么样|了吗|了没有|多少|呢)?"),
     Request(1, "设备 · 双路", "请看检测设备页，上面是设备一，下面是设备二。请按设备编号查看。")),
    (re.compile(rf"(?:重新|再)?(?:搜索|扫描|搜一?搜|找一?找|搜一?下|找一?下|查找)(?:一?下)?(?:(?:附近|周围)的?)?(?:我的?)?{_DEVICE}"),
     Request(3, "设备 · 查找", "请把手环放在旁边，在检测设备页看连接状态。")),
    (re.compile(rf"(?:{_OPEN})?(?:我的?)?(?:{_DEVICE}|蓝牙)(?:的)?(?:连上(?:了没(?:有)?|没有|了吗|没)|连接上了吗|有没有连上|是不是连上了|连接状态|状态(?:怎么样|如何)?|电量(?:还有多少|是多少|多少)?|还有多少电|有电吗|剩多少电)"),
     Request(1, "设备 · 状态", "请看检测设备页，每台的连接状态和电量都在这里。")),
    (re.compile(rf"{_OPEN}(?:我的?)?{_DEVICE}(?:页|页面|列表)?"),
     Request(1, "设备 · 查看", "请看检测设备页，点左下角可以查找手环。")),
    (re.compile(rf"(?:{_OPEN}|切换到?|换个?|设置|(?:重新)?(?:连接|连一下|连)|怎么连接){_WIFI}(?:设置|列表|页面)?|(?:重新)?联?网设置|(?:连|联)网|怎么联?网|怎么连网|怎么配网|配网"),
     Request(2, "设备 · 网络", "等我说完，点左下角扫描，再选无线网。密码只在屏幕上输入。")),
    (re.compile(rf"(?:{_OPEN})?(?:使用)?帮助|怎么(?:使用|用)(?:这个)?(?:设备|盒子|box)|(?:这个)?(?:设备|盒子|box)怎么(?:使用|用)|你能做什么"),
     Request(4, "设备 · 帮助", "请看帮助页。说查找手环，或说打开无线网络，就能操作。")),
    (re.compile(r"(?:回到?|退回|返回到?|打开|切换到)(?:首页|主页|主页面|主界面|主屏幕?)"),
     Request(5, "设备 · 主页", "回到主页。想看手环，点左上角。")),
)
_HEART = r"(?:心率|心跳|脉搏)"
_OXYGEN = r"血氧(?:饱和度)?"
_BOTH = rf"(?:{_HEART}(?:和|跟|、|，|还有)?{_OXYGEN}|{_OXYGEN}(?:和|跟|、|，|还有)?{_HEART}|检测数据|监测数据|手环数据|测量结果|检测结果)"
_READING = re.compile(
    rf"(?:{_OPEN}|告诉我|播报|读(?:一下)?|念(?:一下)?|报一下|听听|听一下)?"
    r"(?:现在|当前|最近|刚才)?(?:我的?|手环的)?(?:现在的?|当前的?|最新的?)?(?:的|把)?"
    rf"(?:(?P<both>{_BOTH})|(?P<hr>{_HEART})|{_OXYGEN})"
    r"(?:分别)?(?:现在)?(?:怎么样|如何|咋样|是多少|有多少|多少次?|呢|是几|的读数|读给我听|报给我听|是多少次)?"
)
# Do not treat ordinary counters such as "一个故事" as equipment.
_HINT = re.compile(
    r"设备|手环|蓝牙|血氧|心率|心跳|脉搏|[一二12]号|第[一二12][台个只]|"
    r"[两2](?:台|[个只](?=的|都|分别|在线|连|状态|还|心|血|电|读数|数据))|"
    r"检测|设[贝北]尔|以后那[台个只]|监测|测量|网|[wW]|帮助|盒子|[bB]|能做什么|首页|主[页界屏]"
)



# Only full direct commands are actionable. A query or reference never controls GAP.
_NODE_HINT = re.compile("设备|手环|检测件|号|台|个|只|血氧仪|心率计|设[贝北]尔")
_NUM = r"[一二12]"
_NAMED = rf"(?:第?{_NUM}(?:号|台|个)(?:的?{_DEVICE})?|{_DEVICE}(?:第)?{_NUM}号?)"
_PLURAL = rf"(?:(?:两|2)(?:台|个|只)(?:{_DEVICE})?|(?:所有|全部){_DEVICE}|{_NAMED}(?:和|跟|、){_NAMED}|[一1]号?(?:和|跟|、)[二2]号?(?:{_DEVICE})?)"
_CONTROL = r"(?:重新连接|重新连上|重连|连接上?|连上|连一下|重新连一下|再连一下|再连上|断开(?:蓝牙|连接)?)"
# Use ordinals for actions. "一台" can refer to any one device.
_TARGET = rf"(?:{_NUM}号(?:那[台个只]|这[台个只])?(?:的?{_DEVICE})?|第{_NUM}[号台个只](?:的?{_DEVICE})?|{_DEVICE}第?{_NUM}号?)"
_LINK = r"(?:的连接|的?蓝牙(?:连接)?)?"
_VERB = r"(?:断开(?:蓝牙|连接)?|断掉|断一?下|断一断|断了吧|重连|(?:重新|再)?(?:[联连]接上?|[联连]上|[联连]一{0,2}下|连一连|连回去|连起来))(?:一?下)?"
_BETWEEN = rf"(?:(?:{_WHEN})?(?:麻烦你?|请你?))?(?:{_WHEN})?(?:{_HELP})?(?:{_WHEN})?给?"
_DIRECT = re.compile(
    rf"(?:(?P<first>{_VERB})(?P<relation>到|和|跟|与)?(?:我的)?(?P<target>{_TARGET})(?P<link>{_LINK})|"
    rf"(?P<marker>把|将|让|打)?(?P<relative>和|跟|与)?(?:我的)?(?P<subject>{_TARGET})(?P<tail>{_LINK})。?{_BETWEEN}(?P<last>{_VERB}))"
)
_UNSPECIFIED = re.compile(rf"(?:把)?(?:{_CONTROL}(?:[一二12两][台只个])?{_DEVICE}|{_DEVICE}{_CONTROL})")
_ASK = re.compile(
    rf"(?:{_OPEN}|读(?:一{{1,2}}下)?|告诉我|说一下|念一下|报一下|播报|听听|听一下|查询一下|读出|报出)?"
    rf"(?:我的?|现在的?|当前的?)?(?P<who>{_PLURAL}|{_NAMED})(?:的|都|各自的)?(?:现在的?|当前的?|最新的?)?(?:分别|都|还)?"
    rf"(?P<what>{_BOTH}|{_HEART}|{_OXYGEN}|数据|读数|测量数据|还有多少电|还?剩下?多少电(?:量)?|电量|蓝牙状态|连接状态|连接着|在线|是否在线|连好|状态|(?:连|脸)上|连接上|断开|连着|有没有连接|是否连接|有没有连上)?"
    r"(?:分别)?(?:现在|当前)?(?:还有多少|有多少|剩多少|多少次?|是多少|怎么样|如何|了吗|没|没有|了没(?:有)?|吗|呢|是几|报给我听|读给我听)?"
)
_UNCLEAR = re.compile(
    rf"(?:(?:情|当我)?(?:{_CONTROL}|单开|但开|三开|展开)(?:{_NAMED}|设备[翼以e]|设贝尔|第?[一二12]台检测键|{_PLURAL})|"
    rf"(?:把|将)?(?:{_PLURAL}|设备[翼以e]|设贝尔){_CONTROL})"
)
_ANY_STATUS = re.compile(rf"(?:{_OPEN})?(?:我的?)?{_DEVICE}(?:的)?(?:连上没有|脸上没有|有没有连上|连上了吗|连接状态|电量|还有多少电)")


def _number(text):
    return 1 if "一" in text or "1" in text else 2



# Only a complete stand-alone utterance can end the session. The first
# response metadata, never generated text, carries this policy to the BOX.
_END = frozenset(("退下",))
_CALL = re.compile(r"^(?:喵喵|猫喵|喵猫|妙妙|苗苗|喵妙|妙喵|秒秒|瞄瞄)同学[，,。！？!?\s]*")
_SHORT_CALL = frozenset(("你有没有同学","有没有同学","你喵喵同学"))
def session_command(text, samples, box_input):
    if not box_input or not isinstance(text,str) or len(text)>64:
        return None
    # Preserve the raw ASR event in the observer. A short single-segment
    # near-homophone can only acknowledge; it can never operate a device.
    key = _SPACE.sub("",text).strip("。，,！？!?")
    if key in _END:
        return Request(0,"聆听 · 退出","好的，先休息了。",operation="end_listening")
    wake = _CALL.match(key)
    if wake:
        key = key[wake.end():]
        if not key:
            return Request(0,"唤醒 · 应答","我在，你说。")
    elif key in _SHORT_CALL and 0 < samples <= 17600:
        return Request(0,"唤醒 · 短句待确认","我在，你说。")
    return None

# Read-only language. A plan is ordered; it never carries radio operations.
_ORDER = r"(?:分别|分开|逐一|逐台|各自|依次|同时|一起|挨个|单独)"
_READ = r"(?:告诉我|听听|读(?:取|出)?|念(?:出)?|报(?:出)?|播报|说|查看|查|查询|看看|看|督出)(?:一{0,2}下)?"
_READ_START = re.compile(rf"^(?:{_ORDER})?(?:{_READ})?(?:{_ORDER})?(?:把|将)?")
_READ_END = re.compile(rf"(?:{_HELP})?(?:{_ORDER})?{_READ}(?:出来|给我听|给我)?(?:一下)?$")
_PART = rf"(?:{_BOTH}|{_HEART}|{_OXYGEN}|读数|数据|电量|测量数据)"
_MIXED = re.compile(
    rf"(?P<a>{_NAMED})的?(?:{_READ})?(?P<x>{_PART})(?:和|及|跟|还有|再|在(?=报|读|看|查)|、|以及|然后)?"
    rf"(?:{_READ})?(?P<b>{_NAMED})的?(?:{_READ})?(?P<y>{_PART})(?:分别)?(?:是多少|多少|怎么样)?")
_PAIR = re.compile(rf"({_NAMED})(?:跟|和|、)({_NAMED})")
def _metric(field):
    if re.fullmatch(_HEART,field):return "hr"
    if re.fullmatch(_OXYGEN,field):return "oxygen"
    if "电" in field:return "battery"
    if re.fullmatch(_BOTH,field) or field in ("数据","读数","测量数据"):return "both"
    return "state"

_ASR_OXYGEN = re.compile(r"(?:血[阳养]|[薛穴]氧)")
_ASR_HEART = re.compile(r"[心新][律绿域]")
_METRIC_FIRST = re.compile(rf"(?P<field>{_PART})(?:是多少|多少|呢)?(?P<target>{_NAMED}|{_PLURAL})的?")
_QUESTION = re.compile(rf"(?P<target>{_NAMED}|{_PLURAL})的?(?:测的|现在的?|当前的?)?(?:蓝牙)?(?:是不是|有没有)?(?:都|还)?(?:连着|连上|连接上|断开|在线)(?:了没[有]?|没|了吗|吗|了)")
def _more_readings(query):
    core = _READ_START.sub("",query,count=1)
    core = _READ_END.sub("",core,count=1)
    core = re.sub(r"^(?:每台|每个|各个|各台|所有的|全部的)(?=检测设备|设备|手环|检测件)","所有",core)
    # Phonetic substitutions never reach the control grammar.
    core = _ASR_HEART.sub("心率",core)
    core = (core.replace("分开来","分开")
            .replace("测的","的").replace("电量还剩多少","电量还有多少").replace("各是多少","分别是多少"))
    if m := _QUESTION.fullmatch(core):
        core = m["target"]+"连接状态"
    elif m := _METRIC_FIRST.fullmatch(core):
        core = m["target"]+"的"+m["field"]
    if m := _MIXED.fullmatch(core):
        items = tuple((_number(m[name]), _metric(m[what])) for name,what in (("a","x"),("b","y")))
        if items[0][0]!=items[1][0]:
            return Request(1,"设备 · 分项播报","请看检测设备页。",slot=3,operation="items",items=items)
    if m := _ASK.fullmatch(core):
        return _from_query(m)
    return None

def _from_query(m):
    field = m["what"] or ""
    op = _metric(field)
    who = m["who"]
    items = ()
    if both := _PAIR.fullmatch(who):
        numbers = tuple(dict.fromkeys(_number(name) for name in both.groups()))
        slot = sum(1<<(i-1) for i in numbers)
        items = tuple((i,op) for i in numbers)
    else:
        slot = 3 if re.fullmatch(_PLURAL,who) else _number(who)
    return Request(1,"设备 · 分路查询","请看检测设备页。",slot=slot,operation=op,items=items)

_UNCERTAIN_BT = re.compile(
    rf"(?:把|将)?(?:(?:打开|单开|但开|段开|展开|断凯|短开|三开|3开|散开|翻开)({_NAMED})(?:的?蓝牙(?:连接)?|的连接)?|"
    rf"({_NAMED})(?:的?蓝牙(?:连接)?)?(?:打开|单开|但开|段开|展开|短开)(?:连接)?)")

_INCOMPLETE = re.compile(
    rf"(?:把|将)?(?:设备[尔翼以]|设[贝北]尔){_LINK}{_BETWEEN}{_VERB}|"
    rf"(?:{_VERB}|单开|但开)(?:设备[尔翼以]|设[贝北]尔){_LINK}|"
    rf"[联连]系一?下{_TARGET}|(?:把|将)?{_TARGET}{_BETWEEN}(?:[联连]系一?下|端掉)|"
    rf"以后(?:那[台个只]|{_DEVICE}){_LINK}{_BETWEEN}{_VERB}")

# Requests are frozen. Only constant intents are shared. Session data, peer
# tokens and private speech are attached by resolve() to independent copies.
_RADIO = {
    (slot, disconnect): Request(
        1, "设备 · 断开" if disconnect else "设备 · 连接", "请看检测设备页。",
        slot=slot, operation="disconnect" if disconnect else "connect",
    )
    for slot in (1, 2) for disconnect in (False, True)
}

def _specific(key, allow_action):
    # Measurements cannot be actions. Match common reads before control
    # and clarification patterns so they don't pay for those branches.
    if key and key[-1] in "率氧量据数态少" and (m := _ASK.fullmatch(key)):
        return _from_query(m)
    if allow_action and (m := _DIRECT.fullmatch(key)):
        target = m["target"] or m["subject"]
        verb = m["first"] or m["last"]
        relation = m["relation"] or m["relative"]
        if relation == "到":
            if verb.startswith("断"):
                return None
        elif relation and not (verb.startswith("断") and (m["link"] or m["tail"])):
            return None
        if verb=="断了吧" and m["marker"] not in ("把","将"):
            return None
        return _RADIO[_number(target), verb.startswith("断")]
    if _UNSPECIFIED.fullmatch(key):
        return Request(1,"设备 · 编号","请说要操作几号设备。")
    # Do not infer an action or a number from an ambiguous transcription.
    if uncertain := _UNCERTAIN_BT.fullmatch(key):
        number = "一" if _number(uncertain[1] or uncertain[2])==1 else "二"
        return Request(1,"设备 · 请重说",f"我没听清。请说，把{number}号设备断开，或者，把{number}号设备连上。")
    if _UNCLEAR.fullmatch(key):
        return Request(1,"设备 · 请重说","我没听清。请先说几号设备，再说连接或断开。")
    if _INCOMPLETE.fullmatch(key):
        return Request(1,"设备 · 请重说","没听清设备编号或操作，请再说一遍。")
    # Restrict homophones to a whole, numbered reading query.
    query = _ASR_OXYGEN.sub("血氧",key.replace("检测键","检测件"))
    query = re.sub(r"新域(?=是?多少$)","心率",query)
    if m := _ASK.fullmatch(query):
        return _from_query(m)
    if extra := _more_readings(query):
        return extra
    if _ANY_STATUS.fullmatch(key):
        slot,op = 3,"battery" if "电" in key else "state"
    else:
        return None
    return Request(1,"设备 · 分路查询","请看检测设备页。",slot=slot,operation=op)


_PAGE_LAST = re.compile(rf"(?:把|将)?(?P<page>{_WIFI}(?:设置)?|{_DEVICE}(?:页|页面|列表)?|帮助(?:页面)?|首页|主页|主界面)(?:{_HELP})?(?:打开|显示)(?:一下)?")

# The BOX knows the AP. Page 2 reads its Wi-Fi driver locally. No LAN
# round trip, SSID, remembered network, or host adapter is used here.
_NET_KIND = r"(?:wi[-‐‑]?fi|无线网络?|无线局域网|网络?)"
_NET_WHICH = r"(?:哪一?个|什么|啥)"
_NET_USE = r"(?:连接?|用)(?:上|着|了)?(?:的)?"
_CURRENT_NETWORK = re.compile(
    rf"(?:{_OPEN}|告诉我|我想知道)?(?:我们?|你|咱们|盒子|这个盒子|box|喵喵同学)?"
    rf"(?:现在|当前|这会儿|目前)?(?:正在)?(?:"
    rf"{_NET_USE}是?{_NET_WHICH}{_NET_KIND}|"
    rf"(?:{_NET_USE}|的)?{_NET_KIND}(?:的?(?:名字|名称|名))?(?:叫|是)(?:什么|啥|哪一?个)(?:名字|名称)?|"
    rf"(?:{_NET_USE}|的)?{_NET_KIND}的?(?:名称|名字))"
    rf"(?:呢|呀|啊)?"
)
_SHOW_NETWORK = Request(2,"设备 · 当前网络","请看屏幕，已连接后面就是我正在用的无线网名称。")

def command(text):
    if not isinstance(text, str) or not 2 <= len(text) <= 64 or not _HINT.search(text):
        return None
    key = _PAUSE.sub("", text).lower().rstrip("。！？?!，,.")
    if "同学" in key:
        key = _CALL.sub("",key,count=1)
    # Bare questions are read-only. Keep the explicit polite request frame
    # before peeling the prefix, so "断开设备一吗" never becomes imperative.
    prefix = _PREFIX.match(key)
    polite = prefix["polite"]
    key = key[prefix.end():]
    allow_action = not ("?" in text or "？" in text) or bool(polite) or key.endswith("好吗")
    if polite and not key.endswith("好吗"):
        key = key.removesuffix("吗")
    key = normalize_lookup(key)
    if key and key[-1] in "吗吧啊" and not key.endswith("断了吧"):
        key = key.removesuffix("好吗").removesuffix("吧").removesuffix("啊")
    if ("密码" in key or "不要" in key or "算了" in key
            or key.startswith(("别","不想","他说","她说","他让我","她让我","为什么","如何","假如"))):
        return None
    if ("网" in key or "wi" in key) and _CURRENT_NETWORK.fullmatch(key):
        return _SHOW_NETWORK
    node_hint = _NODE_HINT.search(key)
    if node_hint:
        if specific := _specific(key, allow_action):
            return specific
    if key.endswith(("打开","显示","一下")) and (page := _PAGE_LAST.fullmatch(key)):
        key = "打开"+page["page"].replace("帮助页面","帮助")
    elif not node_hint and key.endswith(("读","下","报","听","念","出","我","播报")):
        key = _READ_END.sub("",key,count=1)
    if m := _READING.fullmatch(key):
        mask = 3 if m["both"] else 1 if m["hr"] else 2
        return Request(1, "设备 · 读数", "请看屏幕上的检测数据。", mask)
    for pattern, result in _RULES:
        if pattern.fullmatch(key):
            return result
    return None


def guidance(request, source):
    """Only a local synthesizer may receive readings. No requests to the sensor."""
    if request.operation:
        return request.reply, request.voice
    if not request.metrics or source is None:
        return request.reply, None
    store, local = source()
    hr, oxygen = store.voice_readings() if store is not None else (None, None)
    if not ((request.metrics & 1 and hr is not None) or (request.metrics & 2 and oxygen is not None)):
        return "暂时没有收到有效的新读数。请检查佩戴和连接。", None
    if local is None:
        return request.reply, None
    lines = []
    if request.metrics & 1:
        lines.append("心率暂无新读数" if hr is None else f"心率每分钟{hr:g}次")
    if request.metrics & 2:
        lines.append("血氧暂无新读数" if oxygen is None else f"血氧百分之{oxygen:g}")
    return "最近一次，" + "，".join(lines) + "。", local
