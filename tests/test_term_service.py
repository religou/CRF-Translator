"""本机翻译服务（ADR 0007）：用各项的译法拼出 BabelDOC 文本块的译文，拼不出来的整段查术语库或调翻译接口。"""

import json

import httpx
import pytest

from backend.enums import TermCategory as C
from backend.enums import TranslationDirection as D
from backend.models import Term
from backend.term_service import TermTranslationService
from backend.term_translation import API, GLOBAL, TermLookup
from backend.translation import TranslateRequest, build_pdf2zh_settings

TABLE = {
    "yes": "是", "no": "否", "unknown": "未知",
    "brain": "脑", "esophagus": "食管",
    "erythrocytes_u": "尿红细胞_U", "shr-a21028mg/kgq3w+adebrelimab1200mgq3w": "SHR-A2102 8mg/kg Q3W+阿得贝利单抗 1200mg Q3W",
    "blankcrf(unique)": "空白CRF（唯一）", "uniquecasereportform": "唯一病例报告表",
    "forthefollowingquestions,pleasechooseandcirclenumbersfrom1-7thatsuitsyouthebest.": "以下问题请圈出最符合您情况的数字。",
    "ecrfversion:v5.0": "eCRF版本：V5.0", "ecrfdate:23oct2026": "eCRF日期：2026年10月23日",
    "duringthepastweek": "在过去一周中",
    "startdate": "开始日期",
}


class FakeApi:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def __call__(self, text):
        self.calls.append(text)
        if self.fail:
            raise RuntimeError("翻译接口挂了")
        return f"译:{text}"


@pytest.fixture
def make_service():
    services = []

    def make(glob=(), fail=False):
        api = FakeApi(fail)
        lookup = TermLookup([], list(glob), D.en2zh)
        service = TermTranslationService(dict(TABLE), lookup, api)
        services.append(service)
        return service, api

    yield make
    for service in services:
        service.stop()


@pytest.mark.parametrize(("block", "expected"), [
    ("Start Date", "开始日期"),
    ("Star t Dat e", "开始日期"),
    ("○ Yes ○ No ○ Unknown", "○ 是 ○ 否 ○ 未知"),
    ("{v1}Brain {v2}Esophagus", "{v1}脑 {v2}食管"),
    # {vN} 是被换掉的字符：译文里同一个字符换回 {vN}
    ("Erythrocytes{v1}U", "尿红细胞{v1}U"),
    ("○ SHR-A2102 8mg/kg Q3W{v1}Adebrelimab 1200mg Q3W", "○ SHR-A2102 8mg/kg Q3W{v1}阿得贝利单抗 1200mg Q3W"),
    # 样式标签隔开的两项：保留样式标签
    ("<style id='1'>Blank CRF (Unique)</style>Unique Case Report Form", "<style id='1'>空白CRF（唯一）</style>唯一病例报告表"),
    # 一项中间换了字体：去掉样式标签后整块是一项
    ("<style id='1'>For the following questions, please choose and circle numbers from 1-7 that suits you the </style>"
     "<style id='3'>best.</style>", "以下问题请圈出最符合您情况的数字。"),
    # 几项按词连在一起
    ("eCRF Version: V5.0 eCRF Date: 23 Oct 2026", "eCRF版本：V5.0 eCRF日期：2026年10月23日"),
    ("During the past week:", "在过去一周中:"),
    # 只有数字或符号：原样保留
    ("○ 1 ○ 2", "○ 1 ○ 2"),
    ("12.5", "12.5"),
])
def test_blocks_built_from_items(make_service, block, expected):
    service, api = make_service()
    assert service.translate_block(block) == expected
    assert api.calls == [] and service.whole_blocks == {}


def test_unmatched_part_is_one_item(make_service):
    glob = [Term(id=1, zh="其他（全局）", en="Other", applicable_direction="both", category="option")]
    service, api = make_service(glob)
    assert service.translate_block("○ Yes ○ Other ○ Low grade urothelial carcinoma") == \
        "○ 是 ○ 其他（全局） ○ 译:Low grade urothelial carcinoma"
    assert api.calls == ["Low grade urothelial carcinoma"]
    whole = service.whole_blocks
    assert (whole["Other"].origin, whole["Low grade urothelial carcinoma"].origin) == (GLOBAL, API)
    # 同一段文字只翻一次
    service.translate_block("○ Low grade urothelial carcinoma")
    assert api.calls == ["Low grade urothelial carcinoma"]
    assert service.failures == []


def test_api_failure_is_recorded(make_service):
    service, _ = make_service(fail=True)
    prompt = "...\n\nNow translate the following text:\n\nMyoglobin"
    assert service.reply(prompt) == "Myoglobin"
    assert service.failures and "RuntimeError" in service.failures[0]


def batch_prompt(texts):
    items = [{"id": i, "input": t, "layout_label": "fallback_line"} for i, t in enumerate(texts)]
    return "## Output Format\nReturn a JSON array...\n\n## Here is the input:\n\n" + json.dumps(items, indent=2)


def test_prompt_formats(make_service):
    service, _ = make_service()
    out = json.loads(service.reply(batch_prompt(["Start Date", "○ Yes ○ No"])))
    assert out == [{"id": 0, "output": "开始日期"}, {"id": 1, "output": "○ 是 ○ 否"}]
    assert service.reply("rules...\n\nNow translate the following text:\n\nStart Date") == "开始日期"
    # pdf2zh-next 的健康检查
    assert service.reply("You are a professional... Input:\n\nHello") == "你好"
    with pytest.raises(ValueError):
        service.reply("something else")
    assert service.failures == ["无法识别的翻译请求"]


def test_http_and_real_pdf2zh_client(make_service, settings, tmp_path):
    """用 pdf2zh-next 自己的 OpenAI 客户端调用本机翻译服务：健康检查、一次多块。"""
    from pdf2zh_next.translator import get_translator

    service, _ = make_service()
    service.start()
    resp = httpx.post(f"{service.base_url}/chat/completions", json={"messages": [{"role": "user", "content": "x"}]},
                      headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 401

    req = TranslateRequest(
        input_pdf=tmp_path / "source.pdf", output_dir=tmp_path / "out", direction=D.en2zh, glossary_csv=None,
        translate_table_text=False, auto_extract_terms=False, engine_base_url=service.base_url,
        engine_api_key=service.token, ignore_cache=True,
    )
    model = build_pdf2zh_settings(settings, req)
    model.validate_settings()
    assert model.translation.ignore_cache is True
    translator = get_translator(model)       # 构造时向服务发 "Hello" 健康检查
    out = translator.llm_translate(batch_prompt(["Start Date", "{v1}Brain {v2}Esophagus"]))
    assert json.loads(out) == [{"id": 0, "output": "开始日期"}, {"id": 1, "output": "{v1}脑 {v2}食管"}]
