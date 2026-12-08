"""术语快照：翻译任务开始时，把该翻译方向上生效的术语写成 BabelDOC 术语表 CSV。

CSV 列为 source,target,tgt_lng，编码 utf-8-sig（与 babeldoc 自己写 CSV 的方式一致）。
"""
import csv
from collections.abc import Iterable
from pathlib import Path

from backend.enums import ApplicableDirection, TranslationDirection
from backend.models import Term

SNAPSHOT_HEADER = ("source", "target", "tgt_lng")


def snapshot_rows(
    terms: Iterable[Term], direction: TranslationDirection
) -> list[tuple[str, str, str]]:
    """该翻译方向上生效的术语，按 id 升序，返回 (source, target, tgt_lng)。"""
    if direction is TranslationDirection.en2zh:
        applicable = {ApplicableDirection.both.value, ApplicableDirection.en2zh.value}
    else:
        applicable = {ApplicableDirection.both.value, ApplicableDirection.zh2en.value}
    rows = []
    for term in sorted(terms, key=lambda t: t.id):
        if term.applicable_direction not in applicable:
            continue
        if direction is TranslationDirection.en2zh:
            rows.append((term.en, term.zh, direction.lang_out))
        else:
            rows.append((term.zh, term.en, direction.lang_out))
    return rows


def write_snapshot_csv(path: Path, rows: Iterable[tuple[str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(SNAPSHOT_HEADER)
        writer.writerows(rows)
