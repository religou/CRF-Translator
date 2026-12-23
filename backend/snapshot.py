"""术语快照：翻译任务开始时，把全局术语库与项目术语库合并后在该翻译方向上生效的术语写成 BabelDOC 术语表 CSV。

CSV 列为 source,target,tgt_lng,termbase，编码 utf-8-sig（与 babeldoc 自己写 CSV 的方式一致）。
termbase 标明来源：study_name（按研究名称生成的那一条，ADR 0006）、global（全局术语库）或 project（项目术语库），
BabelDOC 读取时忽略这一列。早期的快照没有 termbase 列，其中的术语都来自全局术语库（当时还没有项目术语库）。
"""

import csv
from collections.abc import Iterable
from pathlib import Path

from backend.enums import ApplicableDirection, TermCategory, TranslationDirection
from backend.models import Term
from backend.termbase import normalize_key

SNAPSHOT_HEADER = ("source", "target", "tgt_lng", "termbase")
GLOBAL = "global"
PROJECT = "project"
STUDY_NAME = "study_name"


def _applicable(direction: TranslationDirection) -> set[str]:
    return {ApplicableDirection.both.value, direction.value}


def _row(term: Term, direction: TranslationDirection, termbase: str) -> tuple[str, str, str, str]:
    if direction is TranslationDirection.en2zh:
        return term.en, term.zh, direction.lang_out, termbase
    return term.zh, term.en, direction.lang_out, termbase


def _by_category(terms: Iterable[Term]) -> list[Term]:
    return sorted(terms, key=lambda t: (TermCategory(t.category or TermCategory.other.value).rank, t.id))


def _first_per_source(
    terms: Iterable[Term], direction: TranslationDirection, termbase: str, taken: set[str]
) -> list[tuple[str, str, str, str]]:
    """同一原文（规范化后）只取一条：按分类顺序，再按 id（ADR 0005）。taken 里的原文跳过，取到的加入 taken。"""
    applicable = _applicable(direction)
    rows = []
    for term in _by_category(terms):
        # 待补英文的全局术语不参与翻译
        if term.applicable_direction not in applicable or not (term.en or "").strip() or not term.zh.strip():
            continue
        row = _row(term, direction, termbase)
        key = normalize_key(row[0])
        if key in taken:
            continue
        taken.add(key)
        rows.append(row)
    return rows


def snapshot_rows(
    global_terms: Iterable[Term],
    project_terms: Iterable[Term],
    direction: TranslationDirection,
    study_name: tuple[str, str] | None = None,
) -> list[tuple[str, str, str, str]]:
    """该翻译方向上生效的术语：按研究名称生成的 (原文, 译文) 在最前，再是项目术语，最后是未被覆盖的全局术语。

    研究名称优先于任何术语（ADR 0006）。项目术语覆盖原文（规范化后）相同的全局术语，不看分类（ADR 0003、0005）。
    同一术语库里原文相同的几条记录（不同分类）只取一条，按分类顺序取第一条。
    """
    taken: set[str] = set()
    rows = []
    if study_name is not None:
        source, target = study_name
        taken.add(normalize_key(source))
        rows.append((source, target, direction.lang_out, STUDY_NAME))
    rows += _first_per_source(project_terms, direction, PROJECT, taken)
    rows += _first_per_source(global_terms, direction, GLOBAL, taken)
    return rows


def write_snapshot_csv(path: Path, rows: Iterable[tuple[str, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(SNAPSHOT_HEADER)
        writer.writerows(rows)
