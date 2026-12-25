"""术语抽取（ADR 0007）：按版面把上传文档上要翻译的文字一项一项取出来，每项定一个术语分类，不调用大模型。

一项是版面上的一个完整单位：一个单元格里的文字（折行的合在一起，见 term_category.cell_groups）、一个选项
（不含选项符号）、一个表单标题条、整个封面标题。分类沿用 term_category.py 的版面规则。
- 一格里出现选项符号时，从选项符号处切开：前面的文字保留原分类（如题目），后面每个选项各算一项。
  问卷题目和下一行的选项行左对齐、上下紧挨时会被合成一格，这样能把它们分开。
- 下划线填写位（如 “___________”）去掉，不算进字段名。
- 页面标记、纯数字、只有符号的文字和下划线填写位不抽取，翻译时原样保留。
"""

import re
from dataclasses import dataclass
from pathlib import Path

from backend.enums import TermCategory
from backend.term_category import OPTION_MARKERS, _join_cover, _page_lines, cell_groups, compact

MARKER_SPLIT = re.compile("[" + re.escape("".join(OPTION_MARKERS)) + "]")
FILL_IN = re.compile(r"_{2,}")
WHITESPACE = re.compile(r"\s+")
# 纯数字、日期分隔符、百分号这类符号和下划线：不抽取，原样保留
NOT_TEXT = re.compile(r"^[\d\s.,:;/()%#_\-–—]*$")
# 项首尾去掉的空白和冒号（“Sponsor :” 里的冒号翻译时从原文保留）
EDGE = " \t：:"


@dataclass(frozen=True)
class Item:
    """抽取出的一项在文档里的一次出现。"""

    page: int
    text: str
    category: TermCategory


def is_text(value: str) -> bool:
    """是不是要翻译的文字（不是空白、纯数字或只有符号）。"""
    return bool(value.strip()) and not NOT_TEXT.match(value)


def clean(value: str) -> str:
    return WHITESPACE.sub(" ", FILL_IN.sub(" ", value)).strip(EDGE)


def _split_cell(text: str, category: TermCategory) -> list[tuple[str, TermCategory]]:
    """一格的文字按选项符号切开：符号前面的保留原分类，后面每段是一个选项。"""
    parts = MARKER_SPLIT.split(text)
    result = [(parts[0], category)]
    result += [(part, TermCategory.option) for part in parts[1:]]
    return result


def extract_items(pdf_path: Path, page_mark_texts: tuple[str, ...] = ()) -> list[Item]:
    """文档里每一项的每一次出现，按页、再按版面从上到下的顺序。"""
    import pymupdf

    marks = {compact(t) for t in page_mark_texts if t.strip()}
    items: list[Item] = []
    with pymupdf.open(pdf_path) as doc:
        for index, page in enumerate(doc):
            raw, categories = _page_lines(page, index, marks)
            if index == 0:
                title, _ = _join_cover(raw, categories)
                if title and is_text(title):
                    items.append(Item(1, clean(title), TermCategory.cover))
            groups = [g for g in cell_groups(raw, categories) if categories[g[0]] is not TermCategory.cover]
            groups.sort(key=lambda g: (raw[g[0]].y0, raw[g[0]].x0))
            for group in groups:
                text = " ".join(raw[i].text.strip() for i in group)
                for part, category in _split_cell(text, categories[group[0]]):
                    part = clean(part)
                    if is_text(part):
                        items.append(Item(index + 1, part, category))
    return items
