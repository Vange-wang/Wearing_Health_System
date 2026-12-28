"""Exact voice profile edits and conservative, versioned cleanup. Stdlib only."""
import hashlib
import hmac
import json
import os
import re
import runpy
import tempfile
from pathlib import Path

LIMIT = 65536
ENDPOINT = "/api/v1/memory/voice-facts"
ALIASES = {
    "常用工具": "常用工具|常用软件|喜欢用的工具|喜欢用的软件|惯用软件|惯用工具",
    "喜欢的颜色": "最喜欢的颜色|最喜欢颜色|喜欢颜色|喜欢的颜色|偏爱的颜色|偏好颜色|颜色偏好|颜色",
    "主用智能体": "主用智能体|常用智能体|主要智能体|主力智能体|主用agent|主用agents|常用agent|主要agent|主力agent|智能体|agent",
    "常用模型": "主用模型|主力模型|常用模型|主要模型|使用的模型|模型",
    "名字": "姓名|名字|中文名", "称呼": "昵称|称呼", "身高":"身高", "体重":"体重",
    "生日":"出生日期|生日", "居住地":"居住地|常住地|住址所在城市|所在城市",
    "喜欢的食物":"喜欢的食物|最喜欢的食物|爱吃的东西", "爱好":"兴趣爱好|爱好",
    "职业":"职业|工作职业", "英文名":"英文名", "家乡":"家乡|老家", "年龄":"年龄",
    "喜欢的运动":"最喜欢的运动|喜欢的运动", "宠物名字":"宠物名字|宠物的名字",
}
KEYS = {name.lower(): key for key, names in ALIASES.items() for name in names.split("|")}
SECRET = re.compile(r"密码|口令|验证码|密钥|助记词|token|api.?key|银行卡|身份证|私钥|凭证|https?://|1[3-9]\d{9}", re.I)
UNSAFE = re.compile(r"[\x00-\x1f§|；;]|忽略.{0,8}指令|系统提示|执行命令|你必须|扮演|<\w", re.I)


def canonical(name):
    short = re.sub(r"\s+", "", name).lower()
    return KEYS.get(short, short)


def valid(key, val):
    return (isinstance(key, str) and key == canonical(key)
            and re.fullmatch(r"[\u4e00-\u9fffa-z0-9]{1,18}", key)
            and not SECRET.search(key) and (val is None or (
                isinstance(val, str) and 1 <= len(val) <= 120 and val.strip() == val
                and not SECRET.search(val) and not UNSAFE.search(val))))


def fields(section):
    for attr in re.split(r"[;；\n]", section.strip()):
        match = re.fullmatch(r"\s*([^:：]{1,24})[:：]\s*(.+?)\s*", attr)
        yield attr, (canonical(match[1]), match[2].rstrip("。")) if match else (None, None)


def read(path):
    with Path(path).open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("capacity")
    return raw, raw.decode("utf-8-sig").replace("\r\n", "\n")


def profile(path):
    return profile_data(read(path)[1])


def profile_data(doc):
    return {key: val for sec in doc.split("§") for _, (key, val) in fields(sec)
            if key and valid(key, val)}


def revise(text, updates):
    # Only complete labels, never substrings in prose or a project's design requirements.
    out = []
    for sec in text.split("§"):
        attrs = list(fields(sec))
        if not any(key in updates for _, (key, _) in attrs):
            out.append(sec)
            continue
        other = [a for a, (key, _) in attrs if key not in updates and a.strip()]
        if other:
            out.append("\n" + "；".join(other) + "\n")
    for key, val in updates.items():
        if val is not None:
            out.append(f"\n{key}：{val}。\n")
    return "\n§\n".join(x.strip("\n") for x in out if x.strip()).strip("\n")


def cleanup(text):
    """Select only explicitly non-personal categories, never arbitrary mixed notes."""
    keep, count = [], 0
    for sec in text.split("§"):
        label = re.match(r"^(?:\d{4}-\d\d-\d\d\s*\|\s*)?(?:项目记录|项目进度|构建记录|运行日志|检索缓存|临时记录|project|build|search_cache|log)\s*[|:：]", sec.strip(), re.I)
        if label and not re.search(r"用户|个人|偏好|喜欢|称呼|姓名|生日|身高|体重|健康|习惯|我的|智能体|主用|常用|要求|禁止|约定", sec) and not SECRET.search(sec):
            count += 1
        else:
            keep.append(sec)
    return "§".join(keep).strip(), count


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def atomic(path, raw, text):
    if b"\r\n" in raw:
        text = text.replace("\n", "\r\n")
    data = text.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
    if len(data) > LIMIT:
        raise ValueError("capacity")
    if raw == data:
        return
    backup = path.parent.parent / "voice-memory-rollback"
    backup.mkdir(mode=0o700, exist_ok=True)
    target = backup / (path.stem + "-" + digest(raw) + ".bak")
    if not target.exists():
        with target.open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
    if target.read_bytes() != raw:
        raise OSError("backup")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.read_bytes() != raw:
            raise ValueError("concurrent change")
        os.replace(tmp, path)
        if path.read_bytes() != data:
            raise OSError("verification")
    finally:
        tmp.unlink(missing_ok=True)


def apply(store, op):
    with store["_lock"]:
        if not isinstance(op, dict):
            raise ValueError()
        if set(op) == {"note","version"}:
            path=store["MEMORY_MD"]
            raw, text=read(path)
            if op["version"]!=digest(raw) or not isinstance(op["note"],list) or len(op["note"])!=2:
                raise ValueError("stale note")
            changed=revise_memo(text,*op["note"])
        elif set(op) == {"archive"}:
            path = store["MEMORY_MD"]
            raw, text = read(path)
            if op["archive"] != digest(raw) or not text.strip():
                raise ValueError("stale archive")
            changed = ""
        elif set(op) == {"cleanup"}:
            path = store["MEMORY_MD"]
            raw, text = read(path)
            if op["cleanup"] != digest(raw):
                raise ValueError("preview stale")
            changed, count = cleanup(text)
            if not count:
                raise ValueError("nothing selected")
        elif set(op) == {"updates", "version"}:
            path = store["USER_MD"]
            raw, text = read(path)
            updates = op["updates"]
            if (not isinstance(updates, dict) or not 1 <= len(updates) <= 8 or
                    not all(valid(k, v) for k, v in updates.items())):
                raise ValueError()
            changed = revise(text, updates)
            if op["version"] != digest(raw) and changed != text:
                raise ValueError("profile changed")
        else:
            raise ValueError()
        atomic(path, raw, changed)


def handler(store, bridge_token=None):
    class VoiceHandler(store["Handler"]):
        def allowed(self):
            token = bridge_token or store["_get_token"]()
            auth = self.headers.get("Authorization", "")
            return bool(token) and hmac.compare_digest(auth.encode(), ("Bearer " + token).encode())

        def do_GET(self):
            if self.path != ENDPOINT:
                return super().do_GET()
            if not self.allowed():
                return self._send_json(401, {"ok": False})
            self._send_json(200, {"ok": True, "version": 1})

        def do_POST(self):
            if self.path != ENDPOINT:
                return super().do_POST()
            if not self.allowed():
                return self._send_json(401, {"ok": False})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 4096:
                    raise ValueError()
                self.connection.settimeout(2)
                apply(store, json.loads(self.rfile.read(size).decode("utf8")))
            except (ValueError, OSError, TypeError, RecursionError):
                return self._send_json(409, {"ok": False})
            self._send_json(200, {"ok": True})
    return VoiceHandler


def serve(script, bridge_token):
    store = runpy.run_path(str(script))["main"].__globals__
    store["Handler"] = handler(store, bridge_token)
    # Do not let a legacy /fact silently prune entries when notes already fill the file.
    store["MEMORY_CHAR_LIMIT"] = float("inf")
    old_write = store["_write_file"]

    def bounded(path, content):
        if len(content.encode("utf8")) > LIMIT:
            return False
        if path == store["MEMORY_MD"] and path.exists():
            try:
                raw, _ = read(path)
                atomic(path, raw, content)
                return True
            except (ValueError, OSError):
                return False
        return old_write(path, content)
    store["_write_file"] = bounded
    store["main"]()


def memo_rows(doc):
    return [s.strip()[5:] for s in doc.split("§") if s.strip().startswith("语音备忘：")]


def revise_memo(doc, old, new):
    if any(v is not None and not valid("备忘",v) for v in (old,new)) or old==new:
        raise ValueError("invalid note")
    items = memo_rows(doc)
    if old and items.count(old)!=1 or new and new in items:
        raise ValueError("ambiguous note")
    keep = [s.strip("\n") for s in doc.split("§") if s.strip() and (not old or s.strip()!="语音备忘："+old)]
    if new:
        keep.append("语音备忘："+new)
    return "\n§\n".join(keep)
