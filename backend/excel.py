"""全局术语库与项目术语库的 Excel 模板、导出与导入解析（openpyxl）。"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.enums import ApplicableDirection, TermCategory, TermOrigin
from backend.models import Term
from backend.termbase import TermDraft

ZH_HEADER = "中文"
EN_HEADER = "英文"
DIRECTION_HEADER = "适用方向"
CATEGORY_HEADER = "分类"
HEADERS = [ZH_HEADER, EN_HEADER, DIRECTION_HEADER, CATEGORY_HEADER]
EXPORT_HEADERS = [*HEADERS, "创建时间", "修改时间"]
# 项目术语库导出多一列来源；导入时来源一律记为人工
PROJECT_EXPORT_HEADERS = [*EXPORT_HEADERS, "来源"]
_COLUMN_WIDTHS = [30, 40, 12, 12, 20, 20, 10]


@dataclass(frozen=True)
class InvalidRow:
    row: int
    reason: str


class ExcelReadError(Exception):
    pass


def _workbook_bytes(headers: list[str], rows: Iterable[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "术语库"
    ws.append(headers)
    for row in rows:
        ws.append(row)
    for i, width in enumerate(_COLUMN_WIDTHS[: len(headers)]):
        ws.column_dimensions[chr(ord("A") + i)].width = width
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_template() -> bytes:
    return _workbook_bytes(HEADERS, [])


def _local_time(value) -> str:
    """时间存的是 UTC naive，导出时转成服务器本地时间字符串。"""
    return value.replace(tzinfo=UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def export_terms(terms: Iterable[Term], with_origin: bool = False) -> bytes:
    """with_origin 为 True 时（项目术语库）多导出一列来源。"""
    rows = []
    for term in terms:
        row = [
            term.zh,
            term.en,
            ApplicableDirection(term.applicable_direction).label,
            TermCategory(term.category or TermCategory.other.value).label,
            _local_time(term.created_at),
            _local_time(term.updated_at),
        ]
        if with_origin:
            row.append(TermOrigin(term.origin).label)
        rows.append(row)
    return _workbook_bytes(PROJECT_EXPORT_HEADERS if with_origin else EXPORT_HEADERS, rows)


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_import(data: bytes, allow_empty_en: bool = False) -> tuple[list[TermDraft], list[InvalidRow]]:
    """读取首个工作表，第 1 行为表头。

    按表头名称找“中文”“英文”“适用方向”“分类”四列，其余列忽略（以前的模板和导出文件里的“备注”“创建时间”“修改时间”“最后修改时间”
    “来源”列都不读）。表头里没有“中文”“英文”时，按前三列依次为 中文/英文/适用方向。
    分类列没有或留空时按“其他”；填了不认识的分类时这一行无效。
    """
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ExcelReadError("无法读取 Excel 文件") from exc

    drafts: list[TermDraft] = []
    invalid: list[InvalidRow] = []
    try:
        ws = wb.active
        header = [_cell_text(v) for v in next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())]

        def column(name: str, default: int | None) -> int | None:
            return header.index(name) if name in header else default

        by_name = ZH_HEADER in header and EN_HEADER in header
        zh_col = column(ZH_HEADER, 0)
        en_col = column(EN_HEADER, 1)
        direction_col = column(DIRECTION_HEADER, None if by_name else 2)
        category_col = column(CATEGORY_HEADER, None)
        used = [c for c in (zh_col, en_col, direction_col, category_col) if c is not None]
        width = max(used) + 1

        def cell(values: list, col: int | None) -> str:
            return _cell_text(values[col]) if col is not None else ""

        for row_no, values in enumerate(
            ws.iter_rows(min_row=2, max_col=width, values_only=True), start=2
        ):
            values = (list(values) + [None] * width)[:width]
            zh, en = cell(values, zh_col), cell(values, en_col)
            direction_text, category_text = cell(values, direction_col), cell(values, category_col)
            if not any((zh, en, direction_text, category_text)):
                continue
            reasons = []
            if not zh:
                reasons.append("中文为空")
            elif len(zh) > 500:
                reasons.append("中文超过 500 字")
            if not en and not allow_empty_en:
                reasons.append("英文为空")
            elif len(en) > 500:
                reasons.append("英文超过 500 字")
            # 英文为空（只有全局术语库允许）时适用方向留空按仅中译英，填了别的方向无效
            direction = ApplicableDirection.both if en else ApplicableDirection.zh2en
            if direction_text:
                try:
                    direction = ApplicableDirection.from_label(direction_text)
                except ValueError:
                    reasons.append(f"适用方向无效：{direction_text}")
            if not en and allow_empty_en and direction is not ApplicableDirection.zh2en:
                reasons.append("英文为空时，适用方向只能是“仅中译英”")
            category = TermCategory.other
            if category_text:
                try:
                    category = TermCategory.from_label(category_text)
                except ValueError:
                    reasons.append(f"分类无效：{category_text}")
            if reasons:
                invalid.append(InvalidRow(row=row_no, reason="；".join(reasons)))
                continue
            drafts.append(
                TermDraft(zh=zh, en=en, applicable_direction=direction, ref=row_no, category=category)
            )
    finally:
        wb.close()
    return drafts, invalid
