"""术语快照：翻译任务开始时，把全局术语库与项目术语库合并后在该翻译方向上生效的术语写成 BabelDOC 术语表 CSV。

CSV 列为 source,target,tgt_lng,termbase，编码 utf-8-sig（与 babeldoc 自己写 CSV 的方式一致）。
termbase 标明术语来源：global（全局术语库）或 project（项目术语库），BabelDOC 读取时忽略这一列。
早期的快照没有 termbase 列，其中的术语都来自全局术语库（当时还没有项目术语库）。
"""

import csv
from collections.abc import Iterable
from pathlib import Path

from backend.enums import ApplicableDirection, TranslationDirection
from backend.models import Term
from backend.termbase import normalize_key

SNAPSHOT_HEADER = ("source", "target", "tgt_lng", "termbase")
GLOBAL = "global"
PROJECT = "project"


def _applicable(direction: TranslationDirection) -> set[str]:
    return {ApplicableDirection.both.value, direction.value}


def _row(term: Term, direction: TranslationDirection, termbase: str) -> tuple[str, str, str, str]:
    if direction is TranslationDirection.en2zh:
        return term.en, term.zh, direction.lang_out, termbase
    return term.zh, term.en, direction.lang_out, termbase


def snapshot_rows(
    global_terms: Iterable[Term], project_terms: Iterable[Term], direction: TranslationDirection
) -> list[tuple[str, str, str, str]]:
    """该翻译方向上生效的术语：项目术语在前，再是未被项目术语覆盖的全局术语，各自按 id 升序。

    项目术语覆盖原文（规范化后）相同的全局术语（ADR 0003）。
    """
    applicable = _applicable(direction)
    project = [t for t in sorted(project_terms, key=lambda t: t.id) if t.applicable_direction in applicable]
    rows = [_row(t, direction, PROJECT) for t in project]
    overridden = {normalize_key(row[0]) for row in rows}
    for term in sorted(global_terms, key=lambda t: t.id):
        if term.applicable_direction not in applicable:
            continue
        row = _row(term, direction, GLOBAL)
        if normalize_key(row[0]) not in overridden:
            rows.append(row)
    return rows


def write_snapshot_csv(path: Path, rows: Iterable[tuple[str, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(SNAPSHOT_HEADER)
        writer.writerows(rows)
