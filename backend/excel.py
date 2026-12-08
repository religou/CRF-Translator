"""术语库与候选术语的 Excel 模板、导出与导入解析（openpyxl）。"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation

from backend.enums import ApplicableDirection
from backend.models import CandidateTerm, Term
from backend.termbase import TermDraft

HEADERS = ["中文", "英文", "适用方向", "备注"]
EXPORT_HEADERS = [*HEADERS, "最后修改时间"]
_COLUMN_WIDTHS = [30, 40, 12, 40, 20]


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


def export_terms(terms: Iterable[Term]) -> bytes:
    rows = []
    for term in terms:
        # updated_at 存的是 UTC naive，导出时转成服务器本地时间字符串
        local = term.updated_at.replace(tzinfo=UTC).astimezone()
        rows.append(
            [
                term.zh,
                term.en,
                ApplicableDirection(term.applicable_direction).label,
                term.note,
                local.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )
    return _workbook_bytes(EXPORT_HEADERS, rows)


CANDIDATE_HEADERS = ["编号", "中文", "英文", "适用方向", "备注", "来源翻译任务", "审核结果"]
_CANDIDATE_COLUMN_WIDTHS = [8, 30, 40, 12, 30, 40, 12]
DECISION_APPROVE = "通过"
DECISION_REJECT = "驳回"


@dataclass(frozen=True)
class CandidateReviewRow:
    """线下审核文件中的一行。decision 为 通过 / 驳回 / None（留空，暂不处理）。"""

    row: int
    id: int
    zh: str
    en: str
    applicable_direction: ApplicableDirection
    note: str | None
    decision: str | None


def export_candidates(rows: Iterable[tuple[CandidateTerm, str | None]]) -> bytes:
    """导出候选术语供线下审核：适用方向默认“双向”，备注与审核结果留空，两列带下拉选项。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "候选术语"
    ws.append(CANDIDATE_HEADERS)
    count = 0
    for candidate, filename in rows:
        ws.append([candidate.id, candidate.zh, candidate.en, ApplicableDirection.both.label, None, filename, None])
        count += 1
    for i, width in enumerate(_CANDIDATE_COLUMN_WIDTHS):
        ws.column_dimensions[chr(ord("A") + i)].width = width
    ws.freeze_panes = "A2"
    last_row = max(count + 1, 2)
    directions = ",".join(d.label for d in ApplicableDirection)
    for column, options in (("D", directions), ("G", f"{DECISION_APPROVE},{DECISION_REJECT}")):
        validation = DataValidation(type="list", formula1=f'"{options}"', allow_blank=True)
        validation.add(f"{column}2:{column}{last_row}")
        ws.add_data_validation(validation)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_candidate_review(data: bytes) -> tuple[list[CandidateReviewRow], list[InvalidRow]]:
    """读取线下审核文件：第 1 行为表头，列顺序同 CANDIDATE_HEADERS，“来源翻译任务”列忽略。"""
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
        raise ExcelReadError("无法读取 Excel 文件") from exc

    rows: list[CandidateReviewRow] = []
    invalid: list[InvalidRow] = []
    seen_ids: dict[int, int] = {}
    width = len(CANDIDATE_HEADERS)
    try:
        ws = wb.active
        for row_no, values in enumerate(ws.iter_rows(min_row=2, max_col=width, values_only=True), start=2):
            cells = [_cell_text(v) for v in (list(values) + [None] * width)[:width]]
            id_text, zh, en, direction_text, note, _source, decision = cells
            if not any(cells):
                continue
            reasons = []
            candidate_id = None
            try:
                candidate_id = int(float(id_text)) if id_text else None
            except ValueError:
                pass
            if candidate_id is None:
                reasons.append("编号为空或无效")
            elif candidate_id in seen_ids:
                reasons.append(f"编号 {candidate_id} 与第 {seen_ids[candidate_id]} 行重复")
            else:
                seen_ids[candidate_id] = row_no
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
            if decision and decision not in (DECISION_APPROVE, DECISION_REJECT):
                reasons.append(f"审核结果无效：{decision}（只能填“通过”“驳回”或留空）")
            if reasons:
                invalid.append(InvalidRow(row=row_no, reason="；".join(reasons)))
                continue
            rows.append(
                CandidateReviewRow(
                    row=row_no,
                    id=candidate_id,
                    zh=zh,
                    en=en,
                    applicable_direction=direction,
                    note=note or None,
                    decision=decision or None,
                )
            )
    finally:
        wb.close()
    return rows, invalid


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
