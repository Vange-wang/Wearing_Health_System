"""句子分割器 SentenceBuffer（Spec §6.2 + v0.4 A6 小数点消歧）。

接收 LLM 流式字符，按标点/长度触发分句；流结束时 flush 剩余内容。
A6：英文句点 "." 可作为句子终结标点，但「数字.数字」视为小数点不拆句（延迟判定）。
"""
import logging
import re

logger = logging.getLogger("voice-bridge.splitter")

# 中日英共用句子终结标点（Spec §6.2：。！？〜；\n）
# 含 ～(U+FF5E 全角波浪号)：LLM 实际输出此码位，与 〜(U+301C) 不同，两者都收（Hermes 查证 #2）
# 含 …(U+2026 省略号)：实测「揪心了…要不要」出现在语义停顿处（Hermes 查证 #2 评估决定加）
# 不含 —(U+2014 破折号)：实测「比如——」是引出下文非边界，加会误拆
_SENTENCE_PUNCT = set("。！？!?〜～…；;\n")

# 兜底拆分的可接受软边界（max_chars 超长时优先在这些字符处断，避免词中腰斩）
_SOFT_BOUNDARY = set("，,、 \t")

# 英文句点（A6：可作句号，但需与小数点消歧）
_ENGLISH_PERIOD = "."

# 可朗读字符：字母/数字/下划线 + 中日韩汉字（用于"纯标点跳过"判定）
_SPEAKABLE = re.compile(r"[\w\u4e00-\u9fff]")

# TTS 前清理：剥离 LLM 输出的 markdown/富文本标记，避免 TTS 念出"星号星号"等
# 覆盖：**加粗** / *斜体* / `代码` / # 标题 / [链接](url) / > 引用 等
_MD_BOLD_ITALIC = re.compile(r"\*{1,3}([^*\n]+?)\*{1,3}")   # **xx** / *xx* / ***xx***
_MD_INLINE_CODE = re.compile(r"`([^`\n]+?)`")               # `xx`
_MD_HEADING = re.compile(r"^#{1,6}\s*", re.MULTILINE)       # # 标题
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")             # [文字](url) → 文字
_MD_QUOTE = re.compile(r"^>\s?", re.MULTILINE)              # > 引用
_MD_LIST = re.compile(r"^[-*+]\s+", re.MULTILINE)           # - / * / + 列表
_MD_ASTERISK_LEFT = re.compile(r"\*")                       # 残留孤立星号


def clean_markdown(text: str) -> str:
    """剥离 markdown 标记，保留正文（供 TTS/分句前调用）。"""
    if not text:
        return text
    s = text
    s = _MD_BOLD_ITALIC.sub(r"\1", s)      # **加粗** → 加粗
    s = _MD_INLINE_CODE.sub(r"\1", s)      # `code` → code
    s = _MD_LINK.sub(r"\1", s)             # [文字](url) → 文字
    s = _MD_HEADING.sub("", s)             # # 标题 → 标题
    s = _MD_QUOTE.sub("", s)               # > 引用 → 引用
    s = _MD_LIST.sub("", s)                # - 列表 → 列表
    s = _MD_ASTERISK_LEFT.sub("", s)       # 残留 *（防漏网）
    return s.strip()


class SentenceBuffer:
    """流式字符 → 完整句子列表。

    触发条件（任一满足即输出当前 buffered 文本为一句）：
    1. 遇到标点（。！？〜；\\n）
    2. 遇到英文句点 "."（A6，且非小数点——数字.数字 不拆）
    3. 缓冲区长度 ≥ max_chars（长句保护）
    4. 显式 flush()（LLM 流结束）
    连续标点合并为一次分割；纯标点/空白句子跳过。
    """

    def __init__(self, max_chars: int = 50):
        self.max_chars = int(max_chars)
        self._buf: list[str] = []
        self._pending_dot = False  # 上一个字符是 "."，等下一个字符判定小数点/句号

    def feed(self, text: str) -> list[str]:
        """喂入一段字符流，返回其中新产出的完整句子。"""
        out: list[str] = []
        for ch in text:
            # 判定上一个 "."：后面是数字→小数点（不拆）；否则→句号（拆）
            if self._pending_dot:
                self._pending_dot = False
                if not ch.isdigit():
                    out.extend(self._flush())
            self._buf.append(ch)
            if ch in _SENTENCE_PUNCT:
                out.extend(self._flush())
            elif ch == _ENGLISH_PERIOD:
                self._pending_dot = True  # 延迟到下一个字符判定
            elif len(self._buf) >= self.max_chars:
                out.extend(self._split_at_boundary())  # 兜底：对齐软边界，防词中腰斩
        return out

    def flush(self) -> list[str]:
        """流结束，输出剩余内容（即使无标点）。"""
        self._pending_dot = False
        return self._flush()

    def _split_at_boundary(self) -> list[str]:
        """max_chars 兜底拆分：优先在最近的可接受软边界（逗号/顿号/空格）处断。

        边界字符归前一句（保留逗号的收尾自然停顿）；找不到任何软边界才硬切（整句 flush）+ 日志。
        防「那|些」类词中腰斩（Hermes 查证 #3）。
        """
        buf = "".join(self._buf)
        for i in range(len(buf) - 1, 0, -1):  # 从后往前找最近的软边界（跳过 i=0，避免空头）
            if buf[i] in _SOFT_BOUNDARY:
                head = buf[: i + 1]
                tail = buf[i + 1 :]
                self._buf = list(tail)
                s = head.strip()
                if s and _SPEAKABLE.search(s):
                    logger.debug("sentence (%d chars, soft-boundary split): %s", len(s), s[:40])
                    return [s]
                return []
        # 无软边界 → 硬切（整句 flush）+ 日志
        logger.warning("分句兜底硬切（%d chars 无软边界）: %s", len(buf), buf[:40])
        return self._flush()

    def _flush(self) -> list[str]:
        if not self._buf:
            return []
        s = "".join(self._buf).strip()
        self._buf = []
        s = clean_markdown(s)  # 句子组装完成后再清一次（覆盖跨 chunk 的 ** 标记）
        if not s or not _SPEAKABLE.search(s):
            return []  # 纯标点/空白跳过（Spec §6.2 空句子）
        logger.debug("sentence (%d chars): %s", len(s), s[:40])
        return [s]


# Caption-enabled V2 only. Legacy SentenceBuffer remains the first-task oracle.
from dataclasses import dataclass


@dataclass(frozen=True)
class SpeechPiece:
    tts_text: str
    raw_text: str
    reason: str
    raw_start: int
    raw_end: int


def clean_display(text: str, *, at_line_start: bool = True) -> str:
    """Clean once before transport; never invent whitespace or eat paragraphs."""
    if not text or text.isspace():
        return text
    left = len(text) - len(text.lstrip())
    right = len(text.rstrip())
    content = text[left:right]
    first_line_start = at_line_start or '\n' in text[:left] or '\r' in text[:left]
    line_start = r"^" if first_line_start else r"(?<=\n)"
    # A marker-only list line may have its required horizontal separator in T.
    if first_line_start and content in ('-', '+') and text[right:right+1] in (' ', '\t'):
        content = ''
    content = _MD_BOLD_ITALIC.sub(r"\1", content)
    content = _MD_INLINE_CODE.sub(r"\1", content)
    # Horizontal whitespace only: \s* here would swallow blank paragraphs.
    content = re.sub(line_start + r"#{1,6}[ \t]*", "", content, flags=re.MULTILINE)
    content = re.sub(r"\[([^\]\n]+)\]\([^\n)]*\)", r"\1", content)
    content = re.sub(line_start + r">[ \t]?", "", content, flags=re.MULTILINE)
    content = re.sub(line_start + r"[-*+][ \t]+", "", content, flags=re.MULTILINE)
    content = _MD_ASTERISK_LEFT.sub("", content)
    return text[:left] + content + text[right:]


class DisplayCleaner:
    """Per-response source line context, independent of semantic/transport cuts."""
    def __init__(self):
        self.at_line_start = True

    def clean(self, text: str) -> str:
        display = clean_display(text, at_line_start=self.at_line_start)
        # Advance using RAW source, not the shortened display string.
        for ch in text:
            if ch in '\r\n':
                self.at_line_start = True
            elif ch not in ' \t':
                self.at_line_start = False
        return display


# Only a leading list marker, optionally introduced by a short title.
# An ordinary number at the end of a sentence and decimals stay untouched.
_LIST_PREFIX = re.compile(r"^(\s*(?:[^\r\n:：]{1,20}[:：]\s*)?)(\d{1,3})\.(?!\d)\s*")


class CaptionSentenceBuffer:
    """Lazy events: first TTS text/trigger matches legacy, later text uses sentences.

    raw offsets index the input only. Display text is cleaned separately after
    audio yield and has no shared offset space with these source positions.
    """
    _ABBREVIATIONS = frozenset(('dr.', 'mr.', 'mrs.', 'ms.', 'prof.', 'sr.',
                               'jr.', 'st.', 'vs.', 'etc.', 'e.g.', 'i.e.'))
    _CLOSERS = frozenset('"\'”’)]}')

    def __init__(self, max_chars=50, soft_limit=240, hard_limit=320):
        self.legacy = SentenceBuffer(max_chars)
        self.soft_limit, self.hard_limit = soft_limit, hard_limit
        self.first = True
        self.raw = ''
        self.start = 0
        self.pending = False

    def _piece(self, count, reason, tts=None):
        raw, self.raw = self.raw[:count], self.raw[count:]
        start = self.start
        self.start += count
        text = clean_markdown(raw) if tts is None else tts
        if not _SPEAKABLE.search(text):
            text = ''
        elif '.' in text:
            prefix = _LIST_PREFIX.match(text)
            if prefix and prefix.end() < len(text):
                text = prefix[1].rstrip() + prefix[2] + '、' + text[prefix.end():]
        if text.endswith(('：', ':')) and len(text) <= 21:
            text = text[:-1] + '。'
        return SpeechPiece(text, raw, reason, start, self.start)

    def _abbreviation(self):
        match = re.search(r'([A-Za-z]+(?:\.[A-Za-z]+)*\.)$', self.raw)
        token = match.group(1) if match else ''
        return token.lower() in self._ABBREVIATIONS or bool(
            re.fullmatch(r'(?:[A-Za-z]\.)+', token))

    def _later(self, ch):
        if self.pending:
            last = self.raw[-1]
            decimal = last == '.' and len(self.raw) > 1 and self.raw[-2].isdigit() and ch.isdigit()
            protected = last == '.' and self._abbreviation()
            if decimal or protected or (last == '.' and _LIST_PREFIX.fullmatch(self.raw)):
                self.pending = False
            elif ch not in self._CLOSERS and ch not in '.!?。！？':
                self.pending = False
                yield self._piece(len(self.raw), 'natural')
        self.raw += ch
        if ch in '。！？；;〜～…':
            self.pending = False
            yield self._piece(len(self.raw), 'natural')
        elif ch in '.!?':
            self.pending = True
        elif ch == '\n':
            self.pending = False
            # Keep short headings with their content. This applies only
            # after the first phrase. Never rewrite the displayed text.
            heading = len(self.raw) <= 24 and clean_markdown(self.raw).endswith(('：', ':'))
            if not heading and not _LIST_PREFIX.fullmatch(self.raw):
                yield self._piece(len(self.raw), 'natural')
        if len(self.raw) >= self.soft_limit:
            boundary = 0
            # Prefer clause punctuation, then words; no new timer/lookahead.
            for marks in (',，;；', ' \t\n'):
                for i in range(len(self.raw) - 1, self.soft_limit // 2 - 1, -1):
                    if self.raw[i] in marks:
                        boundary = i + 1
                        break
                if boundary:
                    break
            if boundary or len(self.raw) >= self.hard_limit:
                yield self._piece(boundary or self.hard_limit, 'capacity')
                self.pending = bool(self.raw and self.raw[-1] in '.!?。！？；;〜～…')

    def feed_events(self, text):
        for ch in text:
            if not self.first:
                yield from self._later(ch)
                continue
            if self.legacy._pending_dot and not ch.isdigit() and _LIST_PREFIX.fullmatch(self.raw):
                # A number alone is not the first spoken phrase. Keep the
                # original first-phrase length bound, including across chunks.
                self.legacy._pending_dot = False
            if ch == '\n' and _LIST_PREFIX.fullmatch(self.raw) and len(self.raw) + 1 < self.legacy.max_chars:
                self.raw += ch
                self.legacy.feed(' ')
                continue
            was_dot = self.legacy._pending_dot
            self.raw += ch
            outputs = self.legacy.feed(ch)
            if not outputs:
                continue
            # A deferred period flush occurs before this character. Otherwise
            # the legacy retained tail defines the exact consumed source span.
            cut = len(self.raw) - (1 if was_dot and not ch.isdigit()
                                   else len(self.legacy._buf))
            event = self._piece(cut, 'baseline_first', outputs[0])
            remainder, self.raw = self.raw, ''
            self.first = False
            yield event  # caller can enqueue first TTS before processing suffix
            for rest in remainder:
                yield from self._later(rest)

    def flush_events(self):
        if self.first:
            texts = self.legacy.flush()
            if self.raw:
                yield self._piece(len(self.raw), 'baseline_first' if texts else 'eof',
                                  texts[0] if texts else '')
            self.first = False
        elif self.raw:
            yield self._piece(len(self.raw), 'eof')
        self.pending = False


class DialogueCadenceBuffer:
    """Leave the first spoken phrase alone; pair two adjacent short sentences.

    Preserves raw caption offsets, punctuation and order. Long text, line
    breaks and question/exclamation boundaries are not joined. While waiting
    for a match, release the pending phrase as soon as the next unit is too
    long, rather than holding it until that sentence finishes.
    """
    def __init__(self, inner, short_limit=18):
        self.inner = inner
        self.short_limit = short_limit
        self.pending = None

    def _short(self, part):
        t = part.tts_text.strip()
        raw = part.raw_text
        return (part.reason in ('natural', 'eof') and 2 <= len(t) <= self.short_limit
                and bool(re.search(r'[\u4e00-\u9fff]', t))
                and not re.search(r'[\r\n！？!?]', raw)
                and not re.match(r'^\s*(?:[-*#>]|\d+[.)、])', raw))

    def _accept(self, piece):
        if self.pending is not None:
            previous, self.pending = self.pending, None
            if self._short(piece) and previous.raw_end == piece.raw_start:
                joined = previous.tts_text.rstrip() + piece.tts_text.lstrip()
                yield SpeechPiece(joined, previous.raw_text + piece.raw_text,
                                  'paired', previous.raw_start, piece.raw_end)
                return
            yield previous
        spoken = piece.tts_text.rstrip()
        if self._short(piece) and spoken.endswith(('。', '；', ';')):
            self.pending = piece
        else:
            yield piece

    def feed_events(self, text):
        for ch in text:
            for piece in self.inner.feed_events(ch):
                yield from self._accept(piece)
            if self.pending is not None and len(self.inner.raw.strip()) > self.short_limit:
                previous, self.pending = self.pending, None
                yield previous

    def flush_events(self):
        for piece in self.inner.flush_events():
            yield from self._accept(piece)
        if self.pending is not None:
            previous, self.pending = self.pending, None
            yield previous
