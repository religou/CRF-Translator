"""术语清单（ADR 0007）：一个翻译任务里每一项用的译法和出处，随任务永久存档，可以下载成 Excel。

CSV 存在 data/snapshots/job-N-term-list.csv（utf-8-sig），和术语快照一样不随保留期清理。
"""

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from backend.enums import TermCategory
from backend.term_service import WholeBlock
from backend.term_translation import ORIGIN_LABELS, Resolved

HEADER = ["分类", "原文", "译文", "出处", "出现次数", "出现页码", "说明"]
WHOLE_BLOCK_NOTE = "没能按项切开，整段翻译"


@dataclass(frozen=True)
class Entry:
    """术语清单里的一行，也是补全项目术语库的依据。"""

    category: TermCategory
    text: str
    target: str
    origin: str
    term: object = None
    count: int = 0
    pages: tuple[int, ...] = ()
    whole_block: bool = False


def entries(resolved: Iterable[Resolved], whole_blocks: Iterable[WholeBlock]) -> list[Entry]:
    rows = [Entry(r.category, r.text, r.target, r.origin, r.term, r.count, tuple(r.pages)) for r in resolved]
    rows += [Entry(TermCategory.other, w.text, w.target, w.origin, w.term, whole_block=True) for w in whole_blocks]
    return rows


def _pages(pages: tuple[int, ...]) -> str:
    return "、".join(map(str, pages))


def write_csv(path: Path, rows: Iterable[Entry]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for row in rows:
            writer.writerow([
                row.category.label, row.text, row.target, ORIGIN_LABELS.get(row.origin, row.origin),
                row.count or "", _pages(row.pages), WHOLE_BLOCK_NOTE if row.whole_block else "",
            ])


def to_xlsx(csv_path: Path) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "术语清单"
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            ws.append(row)
    for i, width in enumerate([10, 60, 60, 12, 10, 24, 22], start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
