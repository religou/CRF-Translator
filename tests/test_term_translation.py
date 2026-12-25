"""按术语翻译时给每一项定译法（ADR 0007）。"""

import pytest

from backend.enums import TermCategory as C
from backend.enums import TranslationDirection as D
from backend.models import Term
from backend.term_extraction import Item
from backend.term_translation import API, GLOBAL, PROJECT, STUDY_NAME, TermLookup, block_table, resolve_items

_ids = iter(range(1, 10_000))


def term(zh, en, category="other", direction="both", project_id=None):
    return Term(id=next(_ids), zh=zh, en=en, applicable_direction=direction, category=category, project_id=project_id)


class FakeApi:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def __call__(self, text):
        self.calls.append(text)
        if self.fail:
            raise RuntimeError("down")
        return f" 译:{text} "


def resolve(items, project=(), glob=(), study=None, direction=D.en2zh, api=None):
    api = api or FakeApi()
    lookup = TermLookup(list(project), list(glob), direction)
    return {(r.category, r.text): r for r in resolve_items(items, lookup, study, api)}, api


def test_project_over_global_and_category_first():
    glob = [term("剂量（全局）", "Dose", "variable"), term("进食量", "Unit", "variable"), term("单位", "Unit", "option")]
    project = [term("每次剂量", "Dose", "option", project_id=1)]
    items = [Item(2, "Dose", C.variable), Item(3, "Unit", C.option), Item(3, "Unit", C.variable), Item(4, "UNIT", C.form)]
    got, api = resolve(items, project, glob)
    # 项目术语库里有这个原文（别的分类）：覆盖全局，不看分类
    assert (got[(C.variable, "Dose")].target, got[(C.variable, "Dose")].origin) == ("每次剂量", PROJECT)
    # 同一分类优先；没有同分类的按分类顺序取（变量名称排在选项前）
    assert got[(C.option, "Unit")].target == "单位"
    assert got[(C.variable, "Unit")].target == "进食量"
    assert (got[(C.form, "UNIT")].target, got[(C.form, "UNIT")].origin) == ("进食量", GLOBAL)
    assert api.calls == []


def test_direction_pending_and_whitespace():
    glob = [
        term("知情同意日期", "Informed Consent Date", direction="zh2en"),   # 只在中译英生效
        term("开始日期", "Start Date"),
        term("待补", "", direction="zh2en"),
    ]
    items = [Item(1, "Informed Consent Date", C.variable), Item(1, "Star t Date", C.variable),
             Item(1, "start   date", C.option)]
    got, api = resolve(items, glob=glob)
    assert got[(C.variable, "Informed Consent Date")].origin == API
    # 单元格里被拆开的词去掉空白后也能查到
    assert got[(C.variable, "Star t Date")].target == "开始日期"
    assert got[(C.option, "start   date")].target == "开始日期"
    assert api.calls == ["Informed Consent Date"]
    # 中译英：原文是中文
    got, _ = resolve([Item(1, "知情同意日期", C.variable)], glob=glob, direction=D.zh2en)
    assert got[(C.variable, "知情同意日期")].target == "Informed Consent Date"


def test_cover_title_order():
    title = "A Phase III Study of X"
    project = [term("项目里的封面标题", "A Phase III Study of X", "cover", project_id=1)]
    glob = [term("全局封面标题", "A Phase III Study of X", "cover")]
    items = [Item(1, title, C.cover)]
    got, _ = resolve(items, project, glob, study=("a phase iii  study of x", "一项 X 的 III 期研究"))
    assert (got[(C.cover, title)].target, got[(C.cover, title)].origin) == ("一项 X 的 III 期研究", STUDY_NAME)
    got, _ = resolve(items, project, glob, study=("Another Study", "另一项研究"))
    assert (got[(C.cover, title)].target, got[(C.cover, title)].origin) == ("项目里的封面标题", PROJECT)
    # 项目术语库里只有别的分类、全局术语库里有：都不用，交给翻译接口
    got, api = resolve(items, [term("x", title, "variable", project_id=1)], glob)
    assert got[(C.cover, title)].origin == API and api.calls == [title]


def test_api_once_per_text_pages_and_counts():
    items = [Item(2, "Myoglobin", C.variable), Item(3, "Myoglobin", C.variable), Item(3, "myoglobin", C.option),
             Item(5, "Myoglobin", C.variable)]
    got, api = resolve(items)
    assert api.calls == ["Myoglobin"]
    entry = got[(C.variable, "Myoglobin")]
    assert (entry.target, entry.origin, entry.pages, entry.count) == ("译:Myoglobin", API, [2, 3, 5], 3)
    assert got[(C.option, "myoglobin")].target == "译:Myoglobin"
    assert block_table(got.values()) == {"myoglobin": "译:Myoglobin"}


def test_api_failure_propagates():
    with pytest.raises(RuntimeError):
        resolve([Item(1, "Myoglobin", C.variable)], api=FakeApi(fail=True))
