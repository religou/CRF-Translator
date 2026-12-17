"""全局术语库与项目术语库的 Excel 模板、导出与导入解析（openpyxl）。"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.enums import ApplicableDirection, TermOrigin
from backend.models import Term
from backend.termbase import TermDraft

HEADERS = ["中文", "英文", "适用方向", "备注"]
EXPORT_HEADERS = [*HEADERS, "最后修改时间"]
# 项目术语库导出多一列来源；导入只读前 4 列，来源一律记为人工
PROJECT_EXPORT_HEADERS = [*EXPORT_HEADERS, "来源"]
_COLUMN_WIDTHS = [30, 40, 12, 40, 20, 10]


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


def export_terms(terms: Iterable[Term], with_origin: bool = False) -> bytes:
    """with_origin 为 True 时（项目术语库）多导出一列来源。"""
    rows = []
    for term in terms:
        # updated_at 存的是 UTC naive，导出时转成服务器本地时间字符串
        local = term.updated_at.replace(tzinfo=UTC).astimezone()
        row = [
            term.zh,
            term.en,
            ApplicableDirection(term.applicable_direction).label,
            term.note,
            local.strftime("%Y-%m-%d %H:%M:%S"),
        ]
        if with_origin:
            row.append(TermOrigin(term.origin).label)
        rows.append(row)
    return _workbook_bytes(PROJECT_EXPORT_HEADERS if with_origin else EXPORT_HEADERS, rows)


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_import(data: bytes) -> tuple[list[TermDraft], list[InvalidRow]]:
    """读取首个工作表：第 1 行为表头，前 4 列依次为 中文/英文/适用方向/备注，其余列忽略。"""
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ExcelReadError("无法读取 Excel 文件") from exc

    drafts: list[TermDraft] = []
    invalid: list[InvalidRow] = []
    try:
        ws = wb.active
        for row_no, values in enumerate(
            ws.iter_rows(min_row=2, max_col=4, values_only=True), start=2
        ):
            cells = [_cell_text(v) for v in (list(values) + [None] * 4)[:4]]
            zh, en, direction_text, note = cells
            if not any(cells):
                continue
            reasons = []
            if not zh:
                reasons.append("中文为空")
            elif len(zh) > 500:
                reasons.append("中文超过 500 字")
            if not en:
                reasons.append("英文为空")
            elif len(en) > 500:
                reasons.append("英文超过 500 字")
            direction = ApplicableDirection.both
            if direction_text:
                try:
                    direction = ApplicableDirection.from_label(direction_text)
                except ValueError:
                    reasons.append(f"适用方向无效：{direction_text}")
            if len(note) > 1000:
                reasons.append("备注超过 1000 字")
            if reasons:
                invalid.append(InvalidRow(row=row_no, reason="；".join(reasons)))
                continue
            drafts.append(
                TermDraft(
                    zh=zh, en=en, applicable_direction=direction, ref=row_no, note=note or None
                )
            )
    finally:
        wb.close()
    return drafts, invalid
