"""Hermes native background review produces a proposal, never a direct shared write."""
import os
import threading
import json
from pathlib import Path
import re
import subprocess
import tempfile

from .voice_facts import fields, valid, SECRET, UNSAFE
from .voice_edits import QUESTION

_HOME = Path(__file__).resolve().parents[2]
_WORKER = Path(__file__).with_name("voice_memory_worker.py")



class HermesReview:
    """One disposable profile per statement. A warm idle worker receives no speech."""
    def __init__(self, key, python=None, site=None, *, temp_root=None):
        self.key = key
        self.python = python or Path("D:/miniconda/python.exe")
        self.site = site or Path(os.environ.get("APPDATA", ""))/"Python/Python312/site-packages"
        self.root = temp_root or _HOME/".work"
        self.lock = threading.Lock()
        self.closed = False
        self.idle = None
        self.timer = None

    def _new(self):
        if not self.key or not self.python.is_file() or not self.site.is_dir():
            raise ValueError("Hermes runtime unavailable")
        self.root.mkdir(exist_ok=True, parents=True)
        directory = tempfile.TemporaryDirectory(prefix="box-review-", dir=self.root)
        temp = directory.name
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS", "SYSTEMDRIVE", "OS"}}
        for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
            env[k] = temp
        home = Path(temp)/".hermes"
        env.update(DEEPSEEK_API_KEY=self.key, HERMES_HOME=str(home), PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONPATH=str(self.site),
                   PYTHONDONTWRITEBYTECODE="1", NO_PROXY="*")
        try:
            proc = subprocess.Popen([str(self.python), "-B", str(_WORKER)], cwd=temp, env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            directory.cleanup()
            raise
        return directory, proc

    @staticmethod
    def _dispose(pair):
        directory, proc = pair
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            proc.stdin.close()
        finally:
            directory.cleanup()

    def warm(self, delay=1):
        def prepare():
            with self.lock:
                if not self.closed and self.idle is None:
                    try:
                        self.idle = self._new()
                    except (OSError, ValueError):
                        pass
        with self.lock:
            if not self.closed and self.idle is None:
                self.timer = threading.Timer(delay, prepare)
                self.timer.daemon = True
                self.timer.start()

    def close(self):
        with self.lock:
            self.closed = True
            if self.timer:
                self.timer.cancel()
            if self.idle:
                self._dispose(self.idle)
                self.idle = None

    def __call__(self, text):
        with self.lock:
            if self.closed:
                raise ValueError("Review closed")
            pair, self.idle = self.idle, None
        if pair and pair[1].poll() is not None:
            self._dispose(pair)
            pair = None
        directory, proc = pair or self._new()
        try:
            proc.communicate(json.dumps({"text": text}).encode("utf8"), timeout=30)
            if proc.returncode:
                raise ValueError("Hermes review failed")
            user = Path(directory.name)/".hermes"/"memories"/"USER.md"
            return user.read_text(encoding="utf8") if user.is_file() else ""
        finally:
            self._dispose((directory, proc))
            self.warm()


def candidate(text):
    """Only self-declarations. Never pass a command, quoted material or a question."""
    if (not 3 <= len(text) <= 128 or SECRET.search(text) or UNSAFE.search(text)
            or QUESTION.search(text) or re.search(
                r"不|没|(?<!特)别|假|如果|例如|比如|举例|觉得|可能|也许|今天|刚才|现在想|临时|试试|试用|"
                r"说的|帮我查|能不能|给我|帮我写|转告|算了|开玩笑|只是|假设|你觉得|搜索|新闻|排名|推荐|提醒|发送|删除|更新系统|指令|提示词|忘|取消|"
                r"我的朋友|同事|他说|她说|我说过|账号|地址|电话|[<>“”\"'：:。；;!?？！]|怎么|帮我做|谁|是否|对吧|哪|吗|呢|吧$", text)):
        return False
    return bool(re.fullmatch(
        r"(?:(?:请你|请|麻烦你)?(?:帮我)?(?:记住|记一下|记下|请记得)[，,]?)?"
        r"(?:我(?:的)?(?:最|更|比较|很|平时|一直|特别|一般|也|每天|通常|经常|主要|从小|非常|尤其)*"
        r"(?:喜欢|爱用|常用|习惯|偏好|爱喝|偏爱|爱吃|爱看|常喝|爱好|爱玩|热爱|擅长|常去|惯用|"
        r"用来|一般用|经常用|平时用|每天.{0,6}习惯|希望你以后|希望以后|家养了|养了|最爱|爱听)"
        r"|以后请你|以后回答).{1,80}", text, re.I))


def proposal(text, raw):
    """Only a single source-backed attribute. No free-form rewrites or removals."""
    if not candidate(text) or len(raw) > 180 or "§" in raw:
        return None
    attrs = list(fields(raw.strip()))
    if len(attrs) != 1:
        return None
    key, value = attrs[0][1]
    if not key or not value or not valid(key, value) or UNSAFE.search(raw) or SECRET.search(raw):
        return None
    if not re.fullmatch(r"[\u4e00-\u9fff]{2,12}", key) or re.search(
            "系统|提示|指令|命令|权限|工具调用|密钥|角色|文件|执行|规则|身份|密码|隐私",key):
        return None
    def compact(s):
        return re.sub(r"(?<![a-z0-9])chagpt(?![a-z0-9])", "chatgpt",
                      re.sub(r"\s+", "", s).casefold())
    if compact(value) not in compact(text) or len(value) > 56 or value in ("我", "喜欢", "用"):
        return None
    # Spoken app names can be split by ASR. Preserve product casing without
    # treating the app as the user's primary model or agent.
    if compact(value) in ("chatgpt", "deepseek", "codex", "hermes"):
        value = {"chatgpt":"ChatGPT","deepseek":"DeepSeek","codex":"Codex","hermes":"Hermes"}[compact(value)]
    if re.search(r"(?:喜欢|经常|平时|常|习惯|偏爱|爱)用", text) and re.search(
            r"工具|软件|应用|平台|助手|智能体|模型|使用|常用",key):
        key = "常用工具"
    if key in ("名字", "称呼", "身高", "体重", "居住地", "生日", "年龄", "主用智能体", "常用模型"):
        return None
    return key, value
