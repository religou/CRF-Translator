"""本机翻译服务（ADR 0007）：按术语翻译时代替大模型接住 BabelDOC 的翻译请求，用各项的译法拼出每个文本块的译文。

BabelDOC 照旧负责解析和排版，翻译请求从大模型网关改发到这里（OpenAI 兼容的 /v1/chat/completions）。
服务只监听 127.0.0.1，每个翻译任务一个随机口令。请求格式由固定版本的 BabelDOC fork 和 pdf2zh-next 决定，有三种：
- 一次多块：提示词里 “## Here is the input:” 后面是 [{"id", "input", "layout_label"}]，回复 [{"id", "output"}]；
- 一次一块：提示词最后 “Now translate the following text:” 后面是原文，回复译文；
- pdf2zh-next 的健康检查和普通翻译：“Input:” 后面是原文（健康检查是 “Hello”）。

一个文本块的译文这样拼：
1. 去掉样式标签后整块正好是一项，直接用这一项的译法；
2. 否则按选项符号、样式标签切开，各段分别找译法后按原来的符号和标签拼回：
   - 一段正好是一项；
   - 一段里的 {vN} 是 BabelDOC 换掉的勾选框或公式字符（_、+、< 等）：先把 {vN} 当分隔符分别找，
     再把 {vN} 当成原来的字符整段找，找到后在译文里把那个字符换回 {vN}；
   - 一段由几项（以及中间的数字、符号）按词连在一起，比如 “eCRF Version: V5.0 eCRF Date: 23 Oct 2026”；
3. 还拼不出来的一段整段算一项：先查术语库，再调翻译接口（ADR 0007 Q20），记下来写进术语清单和项目术语库。
翻译接口失败时记下失败原因，翻译任务结束后据此判为失败，不出半成品。
"""

import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.enums import TermCategory
from backend.term_category import OPTION_MARKERS, compact
from backend.term_extraction import EDGE, is_text
from backend.term_translation import API, Match, TermLookup

logger = logging.getLogger(__name__)

BATCH_MARK = "## Here is the input:"
SINGLE_MARK = "Now translate the following text:"
PLAIN_MARK = "Input:\n\n"
HEALTH_CHECK = "Hello"
SEPARATOR = re.compile("([" + re.escape("".join(OPTION_MARKERS)) + r"]|<style[^>]*>|</style>)")
STYLE_TAG = re.compile(r"<style[^>]*>|</style>")
PLACEHOLDER = re.compile(r"\{v\d+\}")
# 公式占位最多代替几个字符（_、+、>=、≤ 这类）
PLACEHOLDER_CHARS = 4


@dataclass
class WholeBlock:
    """没能按项拼出、整段翻译的文字。"""

    text: str
    target: str
    origin: str
    term: object = None


def _lead_trail(value: str) -> tuple[str, str, str]:
    core = value.strip()
    if not core:
        return value, "", ""
    start = value.index(core)
    return value[:start], core, value[start + len(core):]


class BlockAssembler:
    """用项的译法拼文本块的译文。table：去掉空白的原文 -> 译法。"""

    def __init__(self, table: dict[str, str]):
        self.table = table
        # 含字母数字以外字符（_、+、<、/ 等）的项，用来匹配被 {vN} 换掉字符的文字
        self._symbolic = [k for k in table if any(not ch.isalnum() for ch in k)]

    def _item(self, text: str) -> str | None:
        return self.table.get(compact(text))

    def _with_placeholders(self, core: str) -> str | None:
        return self._replaced_chars(core) or self._placeholder_separated(core)

    def _replaced_chars(self, core: str) -> str | None:
        """{vN} 是 BabelDOC 换掉的字符：“Erythrocytes{v1}U” 对应项 “Erythrocytes_U”，译文里把那个字符换回 {vN}。"""
        tokens = PLACEHOLDER.findall(core)
        regex = re.compile("".join(
            "(.{1,%d}?)" % PLACEHOLDER_CHARS if PLACEHOLDER.fullmatch(part) else re.escape(compact(part))
            for part in re.split(r"(\{v\d+\})", core)
        ))
        hits = [k for k in self._symbolic if regex.fullmatch(k)]
        if len(hits) != 1:
            return None
        found = regex.fullmatch(hits[0])
        target = self.table[hits[0]]
        for token, chars in zip(tokens, found.groups()):
            # 译文里找不到那个字符时不放回 {vN}，BabelDOC 会去掉这个公式字符，用这一项的译法为准
            if target.count(chars) == 1:
                target = target.replace(chars, token, 1)
        return target

    def _placeholder_separated(self, core: str) -> str | None:
        """{vN} 当分隔符：勾选框列表 “{v1}Brain {v2}Esophagus”，各段分别找译法。"""
        pieces = PLACEHOLDER.split(core)
        tokens = PLACEHOLDER.findall(core)
        parts = []
        for piece in pieces:
            lead, inner, trail = _lead_trail(piece)
            if not inner or not is_text(inner):
                parts.append(piece)
                continue
            target = self.segment(inner) if not PLACEHOLDER.search(inner) else None
            if target is None:
                return None
            parts.append(lead + target + trail)
        return "".join(p + (tokens[i] if i < len(tokens) else "") for i, p in enumerate(parts))

    def _joined(self, core: str) -> str | None:
        """几项按词连在一起：按空白切成词，用最少的段数把所有词分到项或数字符号里。"""
        words = core.split()
        n = len(words)
        if n < 2:
            return None
        best: list[tuple[int, list[str]] | None] = [None] * (n + 1)
        best[0] = (0, [])
        for i in range(n):
            if best[i] is None:
                continue
            for j in range(i + 1, n + 1):
                span = " ".join(words[i:j])
                stripped = span.rstrip(EDGE)
                tail = span[len(stripped):]
                if not is_text(span):
                    out = span
                elif self._item(stripped) is not None:
                    out = self._item(stripped) + tail
                else:
                    continue
                cost = best[i][0] + 1
                if best[j] is None or cost < best[j][0]:
                    best[j] = (cost, best[i][1] + [out])
        if best[n] is None or best[n][0] < 2:
            return None
        return " ".join(best[n][1])

    def segment(self, core: str) -> str | None:
        target = self._item(core)
        if target is not None:
            return target
        stripped = core.rstrip(EDGE)
        if stripped != core and self._item(stripped) is not None:
            return self._item(stripped) + core[len(stripped):]
        if PLACEHOLDER.search(core):
            return self._with_placeholders(core)
        return self._joined(core)


class TermTranslationService:
    def __init__(self, table: dict[str, str], lookup: TermLookup, translate: Callable[[str], str],
                 concurrency: int = 16):
        self.assembler = BlockAssembler(table)
        self.lookup = lookup
        self._translate = translate
        self._api_slots = threading.Semaphore(max(1, concurrency))
        self._pool = ThreadPoolExecutor(max_workers=max(1, concurrency))
        self.token = secrets.token_urlsafe(24)
        self.failures: list[str] = []
        self.whole_blocks: dict[str, WholeBlock] = {}
        self._memo: dict[str, str] = {}
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._thread: threading.Thread | None = None

    # ---------- 拼译文 ----------

    def _fallback(self, core: str) -> str:
        """整段算一项：先查术语库，再调翻译接口。"""
        with self._lock:
            known = self.whole_blocks.get(core)
        if known is not None:
            return known.target
        match = self.lookup.find(core, TermCategory.other)
        if match is None:
            with self._api_slots:
                target = self._translate(core)
            match = Match(target.strip(), API)
        logger.info("文本块和项对不上，整段翻译：%r", core[:200])
        with self._lock:
            self.whole_blocks.setdefault(core, WholeBlock(core, match.target, match.origin, match.term))
        return match.target

    def translate_block(self, text: str) -> str:
        with self._lock:
            if text in self._memo:
                return self._memo[text]
        result = self._translate_block(text)
        with self._lock:
            self._memo[text] = result
        return result

    def _translate_block(self, text: str) -> str:
        plain = STYLE_TAG.sub("", text)
        if not is_text(PLACEHOLDER.sub("", plain)):
            return text
        # 去掉样式标签后整块正好是一项（如一项中间换了字体）：直接用这一项的译法，不再保留样式标签
        whole = self.assembler.table.get(compact(plain))
        if whole is not None:
            return whole
        out = []
        for piece in SEPARATOR.split(text):
            if not piece or SEPARATOR.fullmatch(piece):
                out.append(piece)
                continue
            lead, core, trail = _lead_trail(piece)
            if not core or not is_text(PLACEHOLDER.sub("", core)):
                out.append(piece)
                continue
            target = self.assembler.segment(core)
            if target is None:
                target = self._fallback(core)
            out.append(lead + target + trail)
        return "".join(out)

    def _safe_block(self, text: str) -> str:
        try:
            return self.translate_block(text)
        except Exception as exc:
            logger.exception("本机翻译服务翻译文本块失败：%r", text[:200])
            with self._lock:
                self.failures.append(f"{type(exc).__name__}: {exc}")
            return text

    def reply(self, prompt: str) -> str:
        """一个翻译请求的回复内容。"""
        if BATCH_MARK in prompt:
            items = json.loads(prompt.split(BATCH_MARK, 1)[1])
            outputs = list(self._pool.map(lambda it: self._safe_block(it["input"]), items))
            return json.dumps([{"id": it["id"], "output": out} for it, out in zip(items, outputs)], ensure_ascii=False)
        if SINGLE_MARK in prompt:
            return self._safe_block(prompt.rsplit(SINGLE_MARK, 1)[1].strip())
        if PLAIN_MARK in prompt:
            text = prompt.rsplit(PLAIN_MARK, 1)[1]
            return "你好" if text.strip() == HEALTH_CHECK else self._safe_block(text)
        with self._lock:
            self.failures.append("无法识别的翻译请求")
        raise ValueError("无法识别的翻译请求")

    # ---------- HTTP ----------

    def _handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.headers.get("Authorization") != f"Bearer {service.token}":
                    self._send(401, {"error": {"message": "unauthorized"}})
                    return
                if not self.path.endswith("/chat/completions"):
                    self._send(404, {"error": {"message": "not found"}})
                    return
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                    content = service.reply(body["messages"][-1]["content"])
                except Exception as exc:
                    logger.exception("本机翻译服务处理请求失败")
                    self._send(500, {"error": {"message": f"{type(exc).__name__}"}})
                    return
                self._send(200, {
                    "id": "term", "object": "chat.completion", "created": int(time.time()), "model": "term",
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": content}}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                })

            def _send(self, status, payload):
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        return Handler

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, name="term-service", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        # 没启动过的服务不能 shutdown（会一直等 serve_forever 结束）
        if self._thread is not None:
            self._server.shutdown()
            self._thread = None
        self._server.server_close()
        self._pool.shutdown(wait=False)
