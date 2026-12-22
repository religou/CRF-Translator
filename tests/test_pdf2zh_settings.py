import os
from types import SimpleNamespace

import openai.resources.chat.completions as chat_completions
import pytest
from pdf2zh_next.translator import get_translator

from backend.enums import TranslationDirection
from backend.translation import (
    TranslateRequest,
    babeldoc_env,
    build_pdf2zh_settings,
    describe_error,
    pdf2zh_translate,
    stage_label,
)


def make_request(tmp_path, direction=TranslationDirection.en2zh, glossary=None, auto=False):
    return TranslateRequest(
        input_pdf=tmp_path / "source.pdf",
        output_dir=tmp_path / "out",
        direction=direction,
        glossary_csv=glossary,
        translate_table_text=False,
        auto_extract_terms=auto,
    )


def test_settings_validate(settings, tmp_path):
    s = build_pdf2zh_settings(settings, make_request(tmp_path))
    s.validate_settings()
    assert s.pdf.no_mono is False
    assert s.pdf.no_dual is False
    assert s.pdf.max_pages_per_part == 50
    assert s.pdf.translate_table_text is False
    assert (s.translation.lang_in, s.translation.lang_out) == ("en", "zh")
    assert s.translation.output == str(tmp_path / "out")
    assert s.translation.qps == 16
    assert s.translate_engine_settings.openai_timeout == "60.0"
    assert s.translation.min_text_length == 1
    assert s.translation.glossaries is None
    assert s.translation.no_auto_extract_glossary is True


def test_settings_follow_direction_and_switches(settings, tmp_path):
    csv_path = tmp_path / "job-1.csv"
    csv_path.write_text("source,target,tgt_lng\n", encoding="utf-8-sig")
    req = make_request(tmp_path, TranslationDirection.zh2en, glossary=csv_path, auto=True)
    s = build_pdf2zh_settings(settings, req)
    s.validate_settings()
    assert (s.translation.lang_in, s.translation.lang_out) == ("zh", "en")
    assert s.translation.glossaries == str(csv_path.resolve())
    assert s.translation.no_auto_extract_glossary is False


BABELDOC_OPTIONS = {
    "babeldoc_expand_before_shrink": "BABELDOC_EXPAND_BEFORE_SHRINK",
    "babeldoc_merge_cell_lines": "BABELDOC_MERGE_CELL_LINES",
    "babeldoc_glossary_ignore_whitespace": "BABELDOC_GLOSSARY_IGNORE_WHITESPACE",
    "babeldoc_keep_glossaries_with_auto_extract": "BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT",
    "babeldoc_keep_page_marks": "BABELDOC_KEEP_PAGE_MARKS",
}


def test_babeldoc_options_default_on(settings):
    assert all(getattr(settings, field) is True for field in BABELDOC_OPTIONS)
    assert babeldoc_env(settings) == {env: "1" for env in BABELDOC_OPTIONS.values()}


@pytest.mark.parametrize(("field", "env"), BABELDOC_OPTIONS.items())
def test_babeldoc_option_can_be_turned_off(settings, field, env):
    off = settings.model_copy(update={field: False})
    expected = {name: "1" for name in BABELDOC_OPTIONS.values()} | {env: "0"}
    assert babeldoc_env(off) == expected


async def test_babeldoc_env_is_set_before_translation(settings, tmp_path, monkeypatch):
    import pdf2zh_next.high_level as high_level

    seen = []
    marks = []

    async def fake_stream(pdf_settings, input_pdf):
        seen.append(os.environ.get("BABELDOC_EXPAND_BEFORE_SHRINK"))
        marks.append(os.environ.get("BABELDOC_PAGE_MARK_TEXTS"))
        yield {"type": "finish"}

    monkeypatch.setattr(high_level, "do_translate_async_stream", fake_stream)
    monkeypatch.delenv("BABELDOC_EXPAND_BEFORE_SHRINK", raising=False)
    off = settings.model_copy(update={"babeldoc_expand_before_shrink": False})
    events = [e async for e in pdf2zh_translate(off, make_request(tmp_path))]
    req = make_request(tmp_path)
    req.page_mark_texts = ("SHR-A2102-303",)
    events += [e async for e in pdf2zh_translate(settings, req)]
    assert events == [{"type": "finish"}] * 2
    assert seen == ["0", "1"]
    # 页眉上的项目方案编号按任务传给 BabelDOC，没有时清空，不沿用上一个任务的
    assert marks == ["", "SHR-A2102-303"]


def test_installed_babeldoc_reads_page_mark_texts(monkeypatch):
    from babeldoc.format.pdf.translation_config import _resolve_page_mark_texts

    monkeypatch.setenv("BABELDOC_PAGE_MARK_TEXTS", "SHR-A2102-303\n  \nSHR-X")
    assert _resolve_page_mark_texts(None) == ["SHR-A2102-303", "SHR-X"]
    monkeypatch.delenv("BABELDOC_PAGE_MARK_TEXTS")
    assert _resolve_page_mark_texts(None) == []


@pytest.mark.parametrize(("raw", "expected"), [("1", True), ("0", False), (None, False)])
def test_installed_babeldoc_reads_expand_env(raw, expected, monkeypatch):
    # 原版 BabelDOC 没有这个选项；这里失败说明装的不是 vendor/wheels/ 里的 fork。
    from babeldoc.format.pdf.translation_config import _resolve_expand_before_shrink

    if raw is None:
        monkeypatch.delenv("BABELDOC_EXPAND_BEFORE_SHRINK", raising=False)
    else:
        monkeypatch.setenv("BABELDOC_EXPAND_BEFORE_SHRINK", raw)
    assert _resolve_expand_before_shrink(None) is expected


@pytest.mark.parametrize(
    ("attribute", "env"),
    [("merge_cell_lines", "BABELDOC_MERGE_CELL_LINES"),
     ("glossary_ignore_whitespace", "BABELDOC_GLOSSARY_IGNORE_WHITESPACE"),
     ("keep_glossaries_with_auto_extract", "BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT"),
     ("keep_page_marks", "BABELDOC_KEEP_PAGE_MARKS")],
)
@pytest.mark.parametrize(("raw", "expected"), [("1", True), ("0", False), (None, False)])
def test_installed_babeldoc_reads_cell_env(attribute, env, raw, expected, monkeypatch):
    # 表格单元格两个选项从 0.7.1+hengrui.4 起才有，keep_glossaries_with_auto_extract 从 hengrui.5 起才有；
    # keep_page_marks 从 hengrui.7 起才有；这里失败说明 vendor/wheels/ 里的 fork 版本太旧。
    import inspect

    from babeldoc.format.pdf.translation_config import TranslationConfig, _resolve_bool_option

    if raw is None:
        monkeypatch.delenv(env, raising=False)
    else:
        monkeypatch.setenv(env, raw)
    assert attribute in inspect.signature(TranslationConfig).parameters
    assert _resolve_bool_option(None, env) is expected


def test_reasoning_effort_none_is_sent(settings, tmp_path, monkeypatch):
    calls = []

    def fake_create(self, **kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content="译文")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

    # get_translator 构造翻译器时会先做一次健康检查调用，所以在类上打桩。
    monkeypatch.setattr(chat_completions.Completions, "create", fake_create)
    s = build_pdf2zh_settings(settings, make_request(tmp_path))
    s.validate_settings()
    translator = get_translator(s)
    calls.clear()

    assert translator.translate("Subject ID", ignore_cache=True) == "译文"
    (kwargs,) = calls
    assert kwargs["reasoning_effort"] == "none"
    assert kwargs["model"] == "test-model"


@pytest.mark.parametrize(
    ("event", "exc", "expected"),
    [
        (
            {"type": "error", "error": "Babeldoc translation error", "error_type": "BabeldocError",
             "details": "babeldoc.format.pdf.document_il.midend.detect_scanned_file.ScannedPDFError"},
            RuntimeError("x"),
            "该文件为扫描件，暂不支持",
        ),
        # BabelDOC 检测到扫描件时的报错原文（子进程中转成字符串后类型丢失）
        (
            {"type": "error", "error_type": "BabeldocError",
             "error": "Babeldoc translation error: Scanned PDF detected.",
             "details": "Scanned PDF detected."},
            RuntimeError("x"),
            "该文件为扫描件，暂不支持",
        ),
        # 子进程 traceback 末行给出异常类型
        (
            {"type": "error", "error_type": "SubprocessError",
             "error": "Error during translation process: Error code: 401 - {'error': 'invalid token'}",
             "details": 'Traceback (most recent call last):\n  File "x.py", line 10, in f\n'
                        "openai.AuthenticationError: Error code: 401 - {'error': 'invalid token'}\n"},
            None,
            "大模型服务鉴权失败，请检查 API Key 配置",
        ),
        # traceback 中的行号、路径、模块名不能被当成鉴权失败/连接失败/扫描件
        (
            {"type": "error", "error_type": "SubprocessError",
             "error": "Error during translation process: list index out of range",
             "details": "Traceback (most recent call last):\n"
                        '  File "C:/data/jobs/401/x.py", line 401, in run\n'
                        '  File "babeldoc/format/pdf/document_il/midend/detect_scanned_file.py",'
                        " line 1401, in process\n"
                        "    timed_out = scanned_pages > 0\n"
                        "IndexError: list index out of range\n"},
            RuntimeError("x"),
            "翻译失败（内部错误），详见服务日志",
        ),
        # 整页图片、无文字层的 PDF：BabelDOC 0.7.1 不抛 ScannedPDFError，而是报没有段落（端到端实测）
        (
            {"type": "error", "error_type": "BabeldocError",
             "error": "Babeldoc translation error: The document contains no paragraphs. "
                      "- Original error: The document contains no paragraphs."},
            RuntimeError("x"),
            "该文件为扫描件，暂不支持",
        ),
        (None, RuntimeError("AuthenticationError: Error code: 401"), "大模型服务鉴权失败，请检查 API Key 配置"),
        (None, RuntimeError("APIConnectionError: Connection error."), "无法连接大模型服务"),
        (None, RuntimeError("Request timed out"), "无法连接大模型服务"),
        ({"error_type": "SubprocessCrashError", "error": "crashed"}, None, "翻译进程异常退出"),
        (None, ValueError("boom"), "翻译失败（内部错误），详见服务日志"),
    ],
)
def test_describe_error(event, exc, expected):
    assert describe_error(event, exc) == expected


def test_stage_label():
    assert stage_label("Translate Paragraphs") == "翻译段落"
    assert stage_label("Something New") == "处理中"
    assert stage_label(None) == "处理中"
