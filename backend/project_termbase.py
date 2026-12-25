"""翻译成功后补全项目术语库（ADR 0004）。

写入两类术语，只补项目术语库里还没有的原文（同一翻译方向），已有的不覆盖：
1. 这份文档用到的全局术语：术语快照里来自全局术语库、原文在文档里出现过的术语，复制进项目术语库，
   保留全局术语的适用方向。复制后和全局术语库不再关联。
2. 自动抽取术语：BabelDOC 输出的自动抽取术语表，适用方向定为任务的翻译方向。
先写第 1 类再写第 2 类，所以原文相同时以翻译实际用到的全局译法为准。
每条术语按它在原文里出现的位置分类，出现在几种位置就写几条记录（term_category.py，ADR 0005）；
原文里找不到时写一条“其他”。只出现在封面标题里的术语不写入，出现在封面标题和别处的术语只按别处的位置分类，
封面标题按研究名称翻译（ADR 0006）。项目术语库里已有这个原文（任何分类）时，新分类的记录沿用已有的译法，
因为这份文档翻译时用的就是它。同一分类下只要有一个方向和已有术语冲突就整条跳过，不拆开写入。
"""

import csv
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import ApplicableDirection, TermCategory, TermOrigin, TranslationDirection
from backend.models import Project, Term, TranslationJob
from backend.snapshot import GLOBAL
from backend.term_category import Line, categories_for, classify_lines
from backend.termbase import (
    TERMBASE_WRITE_LOCK,
    TermDraft,
    all_terms,
    find_conflicts,
    in_termbase,
    new_term,
    normalize_key,
    source_keys,
    term_to_draft,
    unique_keys,
)

logger = logging.getLogger(__name__)

def read_glossary_csv(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        return [
            {k: (v or "").strip() for k, v in row.items() if k}
            for row in csv.DictReader(f)
        ]


def _pair(direction: TranslationDirection, source: str, target: str) -> tuple[str, str]:
    """(source, target) → (中文, 英文)。"""
    return (target, source) if direction is TranslationDirection.en2zh else (source, target)


def placed_categories(source: str, lines: list[Line]) -> list[TermCategory] | None:
    """原文要写成哪几个分类：出现位置的分类，去掉封面标题；原文里找不到时为空列表，只出现在封面标题里时为 None。"""
    found = categories_for(source, lines)
    placed = [c for c in found if c is not TermCategory.cover]
    return None if found and not placed else placed


def used_global_drafts(
    session: Session, snapshot_csv: Path, direction: TranslationDirection, lines: list[Line]
) -> list[TermDraft]:
    """术语快照里来自全局术语库、原文在文档里封面标题以外的地方出现过的术语。

    用全局术语库里对应的那条（中文、英文都相同）取适用方向；任务运行期间那条被改掉或删掉时，
    按快照里的译法写入，适用方向取任务的翻译方向。
    """
    drafts = []
    for row in read_glossary_csv(snapshot_csv):
        source, target = row.get("source", ""), row.get("target", "")
        # 旧快照没有 termbase 列，其中的术语都来自全局术语库
        if not source or not target or row.get("termbase", GLOBAL) != GLOBAL:
            continue
        if not placed_categories(source, lines):
            continue
        zh, en = _pair(direction, source, target)
        term = session.scalar(
            select(Term)
            .where(
                in_termbase(None),
                Term.zh_key == normalize_key(zh),
                Term.en_key == normalize_key(en),
                Term.applicable_direction.in_([ApplicableDirection.both.value, direction.value]),
            )
            .order_by(Term.id)
            .limit(1)
        )
        if term is not None:
            drafts.append(TermDraft(zh=term.zh, en=term.en, applicable_direction=ApplicableDirection(term.applicable_direction), note=term.note))
        else:
            drafts.append(TermDraft(zh=zh, en=en, applicable_direction=ApplicableDirection(direction.value)))
    return drafts


def auto_extracted_drafts(csv_path: Path, direction: TranslationDirection) -> list[TermDraft]:
    drafts = []
    for row in read_glossary_csv(csv_path):
        source, target = row.get("source", ""), row.get("target", "")
        if not source or not target:
            continue
        zh, en = _pair(direction, source[:500], target[:500])
        drafts.append(TermDraft(zh=zh, en=en, applicable_direction=ApplicableDirection(direction.value)))
    return drafts


@dataclass(frozen=True)
class FillResult:
    from_global: int
    auto: int


def _source(draft: TermDraft, direction: TranslationDirection) -> str:
    return draft.en if direction is TranslationDirection.en2zh else draft.zh


def fill_project_termbase(
    session: Session,
    job: TranslationJob,
    source_pdf: Path,
    snapshot_csv: Path | None,
    auto_terms_csv: Path | None,
    lines: list[Line] | None = None,
) -> FillResult:
    """lines：原文 PDF 每一行文字及其分类（classify_lines），不传时按 source_pdf 现算。"""
    direction = TranslationDirection(job.direction)
    if lines is None:
        project = session.get(Project, job.project_id)
        marks = (project.code,) if project is not None else ()
        lines = classify_lines(source_pdf, marks) if source_pdf.is_file() else []
    with TERMBASE_WRITE_LOCK:
        global_drafts = (
            used_global_drafts(session, snapshot_csv, direction, lines)
            if snapshot_csv is not None and snapshot_csv.is_file() else []
        )
        auto_drafts = (
            auto_extracted_drafts(auto_terms_csv, direction)
            if auto_terms_csv is not None and auto_terms_csv.is_file()
            else []
        )
        existing = [term_to_draft(t) for t in all_terms(session, job.project_id)]
        # 项目术语库里各原文（任务的翻译方向）的译法：分类最靠前的那条，和翻译时生效的一致
        by_source: dict[str, TermDraft] = {}
        for draft in sorted(existing, key=lambda d: (d.category.rank, d.ref or 0)):
            if (direction, normalize_key(_source(draft, direction))) in source_keys(draft):
                by_source.setdefault(normalize_key(_source(draft, direction)), draft)
        counts = {TermOrigin.global_: 0, TermOrigin.auto: 0}
        for origin, drafts in ((TermOrigin.global_, global_drafts), (TermOrigin.auto, auto_drafts)):
            for draft in drafts:
                key = normalize_key(_source(draft, direction))
                known = by_source.get(key)
                if known is not None:
                    draft = replace(draft, zh=known.zh, en=known.en, applicable_direction=known.applicable_direction)
                categories = placed_categories(_source(draft, direction), lines)
                if categories is None:
                    continue
                for category in categories or [TermCategory.other]:
                    candidate = replace(draft, category=category, ref=None)
                    if find_conflicts([candidate], existing):
                        continue
                    term = new_term(candidate, job.project_id, origin, job.id)
                    session.add(term)
                    session.flush()
                    added = term_to_draft(term)
                    existing.append(added)
                    by_source.setdefault(key, added)
                    counts[origin] += 1
        session.commit()
    return FillResult(from_global=counts[TermOrigin.global_], auto=counts[TermOrigin.auto])


# ---------- 按术语翻译（ADR 0007） ----------

MAX_TERM_LENGTH = 500
PLACEHOLDER = re.compile(r"\{v\d+\}")


def fill_from_term_list(session: Session, job: TranslationJob, rows) -> FillResult:
    """按术语翻译成功后，把术语清单里项目术语库还没有的项补进来（包括“其他”类）。

    - 查到全局术语的：复制那条全局术语（保留适用方向和备注），分类取这一项在文档里的分类，来源“全局”；
    - 翻译接口给的译法：适用方向为任务的翻译方向，来源“AI翻译”；
    - 来自研究名称和项目术语库的不写；和项目术语库里已有术语冲突的（同一翻译方向、同一分类下原文相同）跳过；
      超过 500 字的跳过。同一原文出现在几种分类，就写几条（ADR 0005）。
    rows：term_list.Entry 列表。
    """
    from backend.term_translation import API
    from backend.term_translation import GLOBAL as FROM_GLOBAL

    direction = TranslationDirection(job.direction)
    with TERMBASE_WRITE_LOCK:
        occupied = {key for term in all_terms(session, job.project_id) for key in unique_keys(term_to_draft(term))}
        counts = {TermOrigin.global_: 0, TermOrigin.auto: 0}
        for row in rows:
            if row.origin == FROM_GLOBAL and row.term is not None:
                term = row.term
                draft = TermDraft(zh=term.zh, en=term.en,
                                  applicable_direction=ApplicableDirection(term.applicable_direction),
                                  note=term.note, category=row.category)
                origin = TermOrigin.global_
            elif row.origin == API:
                zh, en = _pair(direction, row.text, row.target)
                draft = TermDraft(zh=zh, en=en, applicable_direction=ApplicableDirection(direction.value),
                                  category=row.category)
                origin = TermOrigin.auto
            else:
                continue
            if not draft.zh.strip() or not draft.en.strip() or max(len(draft.zh), len(draft.en)) > MAX_TERM_LENGTH:
                continue
            # 带 BabelDOC 公式占位（{v1}）的整段文字只在这次翻译里有意义，不当作术语
            if PLACEHOLDER.search(row.text):
                continue
            keys = unique_keys(draft)
            if any(key in occupied for key in keys):
                continue
            session.add(new_term(draft, job.project_id, origin, job.id))
            occupied.update(keys)
            counts[origin] += 1
        session.commit()
    return FillResult(from_global=counts[TermOrigin.global_], auto=counts[TermOrigin.auto])


