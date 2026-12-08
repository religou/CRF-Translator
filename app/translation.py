"""翻译引擎接入：只通过 pdf2zh_next.high_level.do_translate_async_stream 调用 BabelDOC（ADR 0001）。

pdf2zh_next 在函数内部延迟导入：导入它会连带加载 BabelDOC，应用启动和测试不需要承担这部分开销。
"""
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.config import AppSettings
from app.enums import TranslationDirection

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


def build_pdf2zh_settings(app_settings: AppSettings, req: TranslateRequest) -> "SettingsModel":
    from pdf2zh_next.config.model import PDFSettings, SettingsModel, TranslationSettings
    from pdf2zh_next.config.translate_engine_model import OpenAICompatibleSettings

    return SettingsModel(
        translate_engine_settings=OpenAICompatibleSettings(
            openai_compatible_model=app_settings.openai_model,
            openai_compatible_base_url=app_settings.openai_base_url,
            openai_compatible_api_key=app_settings.openai_api_key.get_secret_value(),
            openai_compatible_reasoning_effort=app_settings.openai_reasoning_effort,
            openai_compatible_send_reasoning_effort=True,
        ),
        translation=TranslationSettings(
            lang_in=req.direction.lang_in,
            lang_out=req.direction.lang_out,
            output=str(req.output_dir),
            qps=app_settings.translate_qps,
            glossaries=str(req.glossary_csv.resolve()) if req.glossary_csv else None,
            no_auto_extract_glossary=not req.auto_extract_terms,
        ),
        pdf=PDFSettings(
            no_mono=True,
            max_pages_per_part=app_settings.max_pages_per_part,
            translate_table_text=req.translate_table_text,
        ),
    )


async def pdf2zh_translate(app_settings: AppSettings, req: TranslateRequest) -> AsyncIterator[dict]:
    """默认 translate_fn：逐个产出 do_translate_async_stream 的事件。"""
    from pdf2zh_next.high_level import do_translate_async_stream

    settings = build_pdf2zh_settings(app_settings, req)
    async for event in do_translate_async_stream(settings, req.input_pdf):
        yield event


def describe_error(error_event: dict | None, exc: BaseException | None) -> str:
    """把引擎报错映射成给用户看的中文原因。原始报错由调用方写日志。"""
    parts: list[str] = []
    if error_event:
        parts += [str(error_event.get(key) or "") for key in ("error", "error_type", "details")]
    if exc is not None:
        parts.append(repr(exc))
    text = "\n".join(parts)
    lowered = text.lower()
    # 整页图片、无文字层的 PDF 在 BabelDOC 0.7.1 中报 "The document contains no paragraphs."
    if "ScannedPDFError" in text or "scanned" in lowered or "contains no paragraphs" in lowered:
        return "该文件为扫描件，暂不支持"
    if "AuthenticationError" in text or "401" in text:
        return "大模型服务鉴权失败，请检查 API Key 配置"
    if "APIConnectionError" in text or "ConnectError" in text or "timed out" in lowered:
        return "无法连接大模型服务"
    if "SubprocessCrashError" in text:
        return "翻译进程异常退出"
    return "翻译失败（内部错误），详见服务日志"


STAGE_LABELS = {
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
