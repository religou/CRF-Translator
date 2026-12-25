"""翻译引擎接入：只通过 pdf2zh_next.high_level.do_translate_async_stream 调用 BabelDOC（ADR 0001）。

pdf2zh_next 在函数内部延迟导入：导入它会连带加载 BabelDOC，应用启动和测试不需要承担这部分开销。
"""
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from backend.config import AppSettings
from backend.enums import TranslationDirection

if TYPE_CHECKING:
    from pdf2zh_next.config.model import SettingsModel


@dataclass
class TranslateRequest:
    input_pdf: Path
    output_dir: Path
    direction: TranslationDirection
    glossary_csv: Path | None
    translate_table_text: bool
    auto_extract_terms: bool
    # 页眉上算作页面标记的文字，即项目方案编号
    page_mark_texts: tuple[str, ...] = ()
    # 按术语翻译时（ADR 0007）：BabelDOC 的翻译请求改发给本机翻译服务，不用翻译缓存
    engine_base_url: str | None = None
    engine_api_key: str | None = None
    engine_qps: int | None = None
    engine_timeout: float | None = None
    ignore_cache: bool = False


def build_pdf2zh_settings(app_settings: AppSettings, req: TranslateRequest) -> "SettingsModel":
    from pdf2zh_next.config.model import PDFSettings, SettingsModel, TranslationSettings
    from pdf2zh_next.config.translate_engine_model import OpenAICompatibleSettings

    return SettingsModel(
        translate_engine_settings=OpenAICompatibleSettings(
            openai_compatible_model=app_settings.openai_model,
            openai_compatible_base_url=req.engine_base_url or app_settings.openai_base_url,
            openai_compatible_api_key=req.engine_api_key or app_settings.openai_api_key.get_secret_value(),
            openai_compatible_reasoning_effort=app_settings.openai_reasoning_effort,
            openai_compatible_timeout=str(req.engine_timeout or app_settings.openai_timeout),
            openai_compatible_send_reasoning_effort=True,
        ),
        translation=TranslationSettings(
            lang_in=req.direction.lang_in,
            lang_out=req.direction.lang_out,
            output=str(req.output_dir),
            qps=req.engine_qps or app_settings.translate_qps,
            min_text_length=app_settings.min_text_length,
            glossaries=str(req.glossary_csv.resolve()) if req.glossary_csv else None,
            no_auto_extract_glossary=not req.auto_extract_terms,
            ignore_cache=req.ignore_cache,
        ),
        pdf=PDFSettings(
            no_mono=False,
            max_pages_per_part=app_settings.max_pages_per_part,
            translate_table_text=req.translate_table_text,
        ),
    )


def babeldoc_env(app_settings: AppSettings) -> dict[str, str]:
    """pdf2zh_next 不认识的 BabelDOC 选项，BabelDOC 在未显式传参时从这些环境变量读取。"""
    options = {
        "BABELDOC_EXPAND_BEFORE_SHRINK": app_settings.babeldoc_expand_before_shrink,
        "BABELDOC_MERGE_CELL_LINES": app_settings.babeldoc_merge_cell_lines,
        "BABELDOC_GLOSSARY_IGNORE_WHITESPACE": app_settings.babeldoc_glossary_ignore_whitespace,
        "BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT": app_settings.babeldoc_keep_glossaries_with_auto_extract,
        "BABELDOC_KEEP_PAGE_MARKS": app_settings.babeldoc_keep_page_marks,
    }
    return {name: "1" if enabled else "0" for name, enabled in options.items()}


async def pdf2zh_translate(app_settings: AppSettings, req: TranslateRequest) -> AsyncIterator[dict]:
    """默认 translate_fn：逐个产出 do_translate_async_stream 的事件。"""
    from pdf2zh_next.high_level import do_translate_async_stream

    # pdf2zh_next 在子进程里构造 BabelDOC 配置，子进程启动时继承本进程的环境变量，
    # 所以在调用前写入；.env 里的配置只有 AppSettings 读得到，不会自动进入环境变量。
    os.environ.update(babeldoc_env(app_settings))
    # 每个任务不同；JobRunner 一次只运行一个任务，所以直接写进程环境变量
    os.environ["BABELDOC_PAGE_MARK_TEXTS"] = "\n".join(req.page_mark_texts)
    settings = build_pdf2zh_settings(app_settings, req)
    async for event in do_translate_async_stream(settings, req.input_pdf):
        yield event


# traceback 或报错文本中顶格的 “模块.异常类名: 消息” 行，取出异常类名。
# 缩进的 `File "...", line 401` 行和路径不会命中。
_EXCEPTION_LINE = re.compile(r"^(?:[A-Za-z_]\w*\.)*([A-Za-z_]\w*(?:Error|Exception))(?::|$)", re.M)

# 子进程里的异常经 pdf2zh_next 转成字符串后类型会丢失，只能按完整的报错短语识别（不区分大小写）。
_SCANNED_PHRASES = ("scanned pdf detected", "contains no paragraphs")
_AUTH_PHRASES = ("error code: 401",)
_CONNECTION_PHRASES = ("connection error.", "request timed out")

_SCANNED_TYPES = {"ScannedPDFError"}
_AUTH_TYPES = {"AuthenticationError"}
_CONNECTION_TYPES = {"APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout"}
_CRASH_TYPES = {"SubprocessCrashError"}


def _exception_names(error_event: dict | None, exc: BaseException | None, texts: list[str]) -> set[str]:
    names: set[str] = set()
    if error_event and error_event.get("error_type"):
        names.add(str(error_event["error_type"]))
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        names.update(cls.__name__ for cls in type(exc).__mro__)
        exc = exc.__cause__ or exc.__context__
    for text in texts:
        names.update(_EXCEPTION_LINE.findall(text))
    return names


def describe_error(error_event: dict | None, exc: BaseException | None) -> str:
    """把引擎报错映射成给用户看的中文原因。原始报错由调用方写日志。

    优先按异常类型判断（error_type、异常对象及其链、traceback 中的异常行），
    其余只做完整短语匹配，避免 traceback 里的行号、路径被误判。
    """
    texts: list[str] = []
    if error_event:
        texts += [str(error_event.get(key) or "") for key in ("error", "details")]
    if exc is not None:
        texts.append(str(exc))
    names = _exception_names(error_event, exc, texts)
    lowered = "\n".join(texts).lower()

    def matches(types: set[str], phrases: tuple[str, ...]) -> bool:
        return bool(names & types) or any(phrase in lowered for phrase in phrases)

    # 整页图片、无文字层的 PDF 在 BabelDOC 0.7.1 中报 "The document contains no paragraphs."
    if matches(_SCANNED_TYPES, _SCANNED_PHRASES):
        return "该文件为扫描件，暂不支持"
    # 按术语翻译时的翻译接口（ADR 0007）
    if "TranslateApiError" in names:
        return "翻译接口登录失败，请检查账号配置" if "翻译接口登录失败" in lowered else "翻译接口调用失败"
    if matches(_AUTH_TYPES, _AUTH_PHRASES):
        return "大模型服务鉴权失败，请检查 API Key 配置"
    if matches(_CONNECTION_TYPES, _CONNECTION_PHRASES):
        return "无法连接大模型服务"
    if matches(_CRASH_TYPES, ()):
        return "翻译进程异常退出"
    return "翻译失败（内部错误），详见服务日志"


STAGE_LABELS = {
    "Resolve Terms": "按术语定译法",
    "Parse PDF and Create Intermediate Representation": "解析 PDF",
    "DetectScannedFile": "检测扫描件",
    "Parse Page Layout": "分析版面",
    "Parse Table": "识别表格",
    "Parse Paragraphs": "识别段落",
    "Parse Formulas and Styles": "识别公式与样式",
    "Automatic Term Extraction": "自动术语抽取",
    "Translate Paragraphs": "翻译段落",
    "Typesetting": "排版",
    "Add Fonts": "添加字体",
    "Generate drawing instructions": "生成绘制指令",
    "Subset font": "字体子集化",
    "Save PDF": "保存 PDF",
}


def stage_label(name: str | None) -> str:
    return STAGE_LABELS.get(name or "", "处理中")
