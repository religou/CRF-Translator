"""按原文 PDF 的版面判断术语分类（ADR 0005）。

先给 PDF 里每一行文字定一个分类，再看术语出现在哪些行里：出现在几种分类的行里，就有几个分类；
一行也没找到时只有“其他”。术语只是一行文字的一部分也算出现在这一行，但含拉丁字母的术语要按整词匹配
（AST 不算出现在 Diastolic 里）。单元格里折成几行的文字（左对齐、上下紧挨、分类相同）合起来也参与匹配，
比如 “Albumin(A” 和 “LB)” 合成 “Albumin(A LB)”。

一行文字的分类，按下面的顺序判断：
1. 封面标题：第 1 页上字号最大、且不落在非白色底色块上的文字。第 1 页字号最大的是表单名称（单页表单）时就没有封面标题。
2. 表单名称：落在横跨表格宽度的非白色底色块上（表单和小节标题条）。
3. 变量名称：落在只占一格的非白色底色块上（日志表的列标题）。
4. 选项：以选项符号（○ ◻ □ ● 等）开头；或者和本页某个选项行左对齐，是折到下一行的选项文字。
5. 变量名称：在表格里，且是所在行（上下有重叠的几行）里最左边的非数字文字。
6. 其他：其余的行，包括表格外的页眉页脚。
规则只看底色是否为白色、色块宽度相对表格宽度、对齐关系，不写死颜色和坐标，换一个 CRF 模板也适用。

封面标题的几行按阅读顺序合成一整段，也作为一行参与匹配，跨行的术语也能找到。系统不会把术语归入"封面标题"
分类：只出现在封面标题里的术语不写进项目术语库（ADR 0006），见 project_termbase.py。

页面标记（表格上方或下方的版本号、页码和页眉上的项目方案编号）不参与匹配，和 BabelDOC fork 的
keep_page_marks 判断一致。
"""

import re
from dataclasses import dataclass
from pathlib import Path

from backend.enums import TermCategory

OPTION_MARKERS = frozenset("○◻□●◯■◼☐☑☒•◦▪▫◆◇❑❒")
# 色块宽度不小于表格宽度的这个比例时，算横跨表格的标题条
WIDE_BAND_RATIO = 0.8
# 判断左对齐、同一行时的容差（pt）
ALIGN_TOLERANCE = 3.0
# 封面标题：和第 1 页最大字号相差不超过这个值的文字
COVER_SIZE_TOLERANCE = 0.5
_WHITESPACE = re.compile(r"\s+")
PAGE_NUMBER = re.compile(r"^\d+/\d+$")
VERSION = re.compile(r"^v\d+(\.\d+)*$")
# 比页面高度的这个比例还高的图形（页面边框、底图）不用来判断表格的上下边界
PAGE_MARK_MAX_SHAPE_HEIGHT = 0.9
_NUMERIC = re.compile(r"^[\d\s.,#/:-]*$")


def compact(text: str) -> str:
    """匹配用的形式：去掉全部空白、小写。和翻译时的术语匹配口径一致。"""
    return _WHITESPACE.sub("", text).lower()


@dataclass(frozen=True)
class Line:
    page: int
    text: str
    compact: str
    category: TermCategory
    # 匹配用：小写、连续空白合成一个空格
    normalized: str = ""
    # 由单元格里折行的几行合成；去空白后包含术语原文也算匹配（“Hemoglobi n(HGB)” 含 “Hemoglobin”）
    merged: bool = False


@dataclass
class _RawLine:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2


def _is_white(color) -> bool:
    return all(c >= 0.97 for c in color)


def _inside(point, rect) -> bool:
    x, y = point
    return rect.x0 <= x <= rect.x1 and rect.y0 <= y <= rect.y1


def _is_option(line: _RawLine) -> bool:
    text = line.text.lstrip()
    return bool(text) and text[0] in OPTION_MARKERS


def _classify_page(page, page_index: int, raw: list[_RawLine]) -> list[TermCategory]:
    import pymupdf

    drawings = page.get_drawings()
    table = None
    if drawings:
        # 表格线大多是高或宽为 0 的线段，Rect 的并集运算会忽略空矩形，所以按坐标直接取范围
        rects = [d["rect"] for d in drawings]
        table = pymupdf.Rect(
            min(r.x0 for r in rects), min(r.y0 for r in rects),
            max(r.x1 for r in rects), max(r.y1 for r in rects),
        )
    fills = [d["rect"] for d in drawings if d.get("fill") is not None and not _is_white(d["fill"])]
    table_width = table.width if table is not None else 0.0

    cover_size = max((r.size for r in raw), default=0.0) if page_index == 0 else None
    option_x = [r.x0 for r in raw if _is_option(r)]

    categories = []
    for line in raw:
        categories.append(_classify_line(line, raw, table, fills, table_width, cover_size, option_x))
    return categories


def _classify_line(line, raw, table, fills, table_width, cover_size, option_x) -> TermCategory:
    fill = next((rect for rect in fills if _inside(line.center, rect)), None)
    if cover_size is not None and fill is None and line.size >= cover_size - COVER_SIZE_TOLERANCE:
        return TermCategory.cover
    if fill is not None:
        if table_width and fill.width >= WIDE_BAND_RATIO * table_width:
            return TermCategory.form
        return TermCategory.variable
    if _is_option(line) or any(abs(line.x0 - x) <= ALIGN_TOLERANCE for x in option_x):
        return TermCategory.option
    if table is None or not _inside(line.center, table):
        return TermCategory.other
    if _NUMERIC.match(line.text):
        return TermCategory.other
    # 所在行：上下有重叠、同在表格里的文字；最左边的非数字文字是变量名称
    for other in raw:
        if other is line or _NUMERIC.match(other.text) or not _inside(other.center, table):
            continue
        overlaps = other.y0 < line.y1 - ALIGN_TOLERANCE and other.y1 > line.y0 + ALIGN_TOLERANCE
        if overlaps and other.x0 < line.x0 - ALIGN_TOLERANCE:
            return TermCategory.other
    return TermCategory.variable


def _page_marks(page, raw: list[_RawLine], texts: set[str]) -> list[bool]:
    """每一行是否是页面标记：在所有图形上方或下方，且是版本号、页码或 texts 里的文字。"""
    shapes = [d["rect"] for d in page.get_drawings()
              if d["rect"].height <= PAGE_MARK_MAX_SHAPE_HEIGHT * page.rect.height]
    if not shapes:
        return [False] * len(raw)
    top = min(r.y0 for r in shapes)
    bottom = max(r.y1 for r in shapes)
    flags = []
    for line in raw:
        in_margin = line.y1 <= top + 1 or line.y0 >= bottom - 1
        text = compact(line.text)
        flags.append(in_margin and bool(PAGE_NUMBER.match(text) or VERSION.match(text) or text in texts))
    return flags


def _page_lines(page, page_index: int, texts: set[str]) -> tuple[list[_RawLine], list[TermCategory]]:
    """一页上除页面标记以外的每一行文字及其分类。"""
    raw = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            if not text.strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            size = max(span["size"] for span in line["spans"])
            raw.append(_RawLine(text, x0, y0, x1, y1, size))
    marks = _page_marks(page, raw, texts)
    raw = [line for line, mark in zip(raw, marks) if not mark]
    return raw, _classify_page(page, page_index, raw)


def _join_cover(raw: list[_RawLine], categories: list[TermCategory]) -> tuple[str | None, int]:
    """(封面标题的几行按阅读顺序合成的一整段, 行数)；没有封面标题时为 (None, 0)。"""
    cover = sorted((line for line, c in zip(raw, categories) if c is TermCategory.cover), key=lambda r: (r.y0, r.x0))
    if not cover:
        return None, 0
    return " ".join(line.text.strip() for line in cover), len(cover)


def classify_lines(pdf_path: Path, page_mark_texts: tuple[str, ...] = ()) -> list[Line]:
    """PDF 里每一行文字及其分类，不含页面标记。page_mark_texts：页眉上算作页面标记的文字（项目方案编号）。"""
    texts = {compact(t) for t in page_mark_texts if t.strip()}
    import pymupdf

    lines: list[Line] = []
    with pymupdf.open(pdf_path) as doc:
        for index, page in enumerate(doc):
            raw, categories = _page_lines(page, index, texts)
            for line, category in zip(raw, categories):
                lines.append(Line(index + 1, line.text, compact(line.text), category, _normalize(line.text)))
            lines += _wrapped_cells(index + 1, raw, categories)
            title, count = _join_cover(raw, categories)
            if count > 1:
                # 按整词匹配（merged 为假）：合成时行与行之间补了空格，跨行的术语照样能按整词找到
                lines.append(Line(index + 1, title, compact(title), TermCategory.cover, _normalize(title)))
    return lines


def cover_title(pdf_path: Path, page_mark_texts: tuple[str, ...] = ()) -> str | None:
    """文档的封面标题：第 1 页上封面标题的几行合成的一整段，行与行之间补一个空格；没有时为 None。"""
    texts = {compact(t) for t in page_mark_texts if t.strip()}
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        if doc.page_count == 0:
            return None
        return _join_cover(*_page_lines(doc[0], 0, texts))[0]


def _normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip().lower()


def cell_groups(raw: list[_RawLine], categories: list[TermCategory]) -> list[list[int]]:
    """把一页的行分成单元格：左对齐、上一行下沿和下一行上沿相距不到半个行高、分类相同的连续几行算一格。

    返回每格里各行的下标（按从上到下），每一行恰好属于一格。
    """
    order = sorted(range(len(raw)), key=lambda i: (round(raw[i].x0), raw[i].y0))
    cells: list[list[int]] = []
    for i in order:
        last = cells[-1][-1] if cells else None
        if last is not None:
            a, b = raw[last], raw[i]
            height = a.y1 - a.y0
            if (abs(a.x0 - b.x0) <= ALIGN_TOLERANCE and categories[last] is categories[i]
                    and -0.5 * height <= b.y0 - a.y1 <= 0.5 * height):
                cells[-1].append(i)
                continue
        cells.append([i])
    return cells


def _wrapped_cells(page: int, raw: list[_RawLine], categories: list[TermCategory]) -> list[Line]:
    """单元格里折行的文字（见 cell_groups）合成一条。"""
    merged = []
    for cell in cell_groups(raw, categories):
        if len(cell) < 2:
            continue
        text = " ".join(raw[i].text.strip() for i in cell)
        merged.append(Line(page, text, compact(text), categories[cell[0]], _normalize(text), merged=True))
    return merged


_LATIN = re.compile(r"[a-z0-9]", re.I)


def _matcher(source: str):
    """含拉丁字母或数字的原文按整词匹配（前后不能紧挨字母数字），其余（中文）按子串匹配。"""
    normalized = _normalize(source)
    if not normalized:
        return None
    key = compact(source)
    if _LATIN.search(normalized):
        pattern = re.compile(r"(?<![a-z0-9])" + re.escape(normalized) + r"(?![a-z0-9])")
        return lambda line: bool(pattern.search(line.normalized)) or (line.merged and key in line.compact)
    return lambda line: key in line.compact


def categories_for(source: str, lines: list[Line]) -> list[TermCategory]:
    """原文 source 出现过的各种分类，按分类顺序；一行也没找到时为空。"""
    match = _matcher(source)
    if match is None:
        return []
    found = {line.category for line in lines if match(line)}
    return sorted(found, key=lambda c: c.rank)
