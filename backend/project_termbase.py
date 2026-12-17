"""翻译成功后补全项目术语库（ADR 0004）。

写入两类术语，只补项目术语库里还没有的原文（同一翻译方向），已有的不覆盖：
1. 这份文档用到的全局术语：术语快照里来自全局术语库、原文在文档里出现过的术语，复制进项目术语库，
   保留全局术语的适用方向。复制后和全局术语库不再关联。
2. 自动抽取术语：BabelDOC 输出的自动抽取术语表，适用方向定为任务的翻译方向。
先写第 1 类再写第 2 类，所以原文相同时以翻译实际用到的全局译法为准。
一条术语只要有一个方向和已有术语冲突就整条跳过，不拆开写入。
"""

import csv
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import ApplicableDirection, TermOrigin, TranslationDirection
from backend.models import Term, TranslationJob
from backend.snapshot import GLOBAL
from backend.termbase import (
    TERMBASE_WRITE_LOCK,
    TermDraft,
    all_terms,
    find_conflicts,
    in_termbase,
    new_term,
    normalize_key,
    term_to_draft,
)

logger = logging.getLogger(__name__)

_WHITESPACE = re.compile(r"\s+")


def compact(text: str) -> str:
    """匹配用的形式：去掉全部空白、小写。和翻译时的术语匹配口径一致（不区分大小写、忽略空白）。"""
    return _WHITESPACE.sub("", text).lower()


def document_text(pdf_path: Path) -> str:
    """原文 PDF 的全部文字，已转成 compact 形式。"""
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        return compact("".join(page.get_text() for page in doc))


def read_glossary_csv(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        return [
            {k: (v or "").strip() for k, v in row.items() if k}
            for row in csv.DictReader(f)
        ]


def _pair(direction: TranslationDirection, source: str, target: str) -> tuple[str, str]:
    """(source, target) → (中文, 英文)。"""
    return (target, source) if direction is TranslationDirection.en2zh else (source, target)


def used_global_drafts(
    session: Session, snapshot_csv: Path, direction: TranslationDirection, text: str
) -> list[TermDraft]:
    """术语快照里来自全局术语库、原文在文档里出现过的术语。

    用全局术语库里对应的那条（中文、英文都相同）取适用方向；任务运行期间那条被改掉或删掉时，
    按快照里的译法写入，适用方向取任务的翻译方向。
    """
    drafts = []
    for row in read_glossary_csv(snapshot_csv):
        source, target = row.get("source", ""), row.get("target", "")
        # 旧快照没有 termbase 列，其中的术语都来自全局术语库
        if not source or not target or row.get("termbase", GLOBAL) != GLOBAL:
            continue
        if compact(source) not in text:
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


def fill_project_termbase(
    session: Session,
    job: TranslationJob,
    source_pdf: Path,
    snapshot_csv: Path | None,
    auto_terms_csv: Path | None,
) -> FillResult:
    direction = TranslationDirection(job.direction)
    text = document_text(source_pdf) if snapshot_csv is not None and snapshot_csv.is_file() else ""
    with TERMBASE_WRITE_LOCK:
        global_drafts = used_global_drafts(session, snapshot_csv, direction, text) if text else []
        auto_drafts = (
            auto_extracted_drafts(auto_terms_csv, direction)
            if auto_terms_csv is not None and auto_terms_csv.is_file()
            else []
        )
        existing = [term_to_draft(t) for t in all_terms(session, job.project_id)]
        counts = {TermOrigin.global_: 0, TermOrigin.auto: 0}
        for origin, drafts in ((TermOrigin.global_, global_drafts), (TermOrigin.auto, auto_drafts)):
            for draft in drafts:
                if find_conflicts([draft], existing):
                    continue
                term = new_term(draft, job.project_id, origin, job.id)
                session.add(term)
                session.flush()
                existing.append(term_to_draft(term))
                counts[origin] += 1
        session.commit()
    return FillResult(from_global=counts[TermOrigin.global_], auto=counts[TermOrigin.auto])
