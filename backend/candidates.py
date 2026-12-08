"""候选术语：导入 BabelDOC 自动抽取结果，审核（通过、修改后通过、驳回），以及 Excel 线下审核。"""

import csv
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from backend.enums import TranslationDirection
from backend.excel import DECISION_APPROVE, DECISION_REJECT, CandidateReviewRow, InvalidRow
from backend.models import CandidateTerm, Term, TranslationJob, utcnow
from backend.schemas import ApproveItem, ApproveResult, CandidateConflictOut, ConflictOut
from backend.termbase import (
    TERMBASE_WRITE_LOCK,
    TermConflictError,
    TermDraft,
    _apply,
    find_conflicts,
    normalize_key,
    term_to_draft,
)


def _read_pairs(csv_path: Path, direction: TranslationDirection) -> list[tuple[str, str]]:
    """读取 BabelDOC 写的 source,target,tgt_lng，返回 [(中文, 英文)]。"""
    pairs: list[tuple[str, str]] = []
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            source = (row.get("source") or "").strip()
            target = (row.get("target") or "").strip()
            if not source or not target:
                continue
            if direction is TranslationDirection.en2zh:
                pairs.append((target, source))
            else:
                pairs.append((source, target))
    return pairs


def import_auto_extracted(session: Session, job: TranslationJob, csv_path: Path) -> int:
    """把自动抽取的术语导入待审核列表，已在术语库、待审核列表或同文件内出现的组合跳过。"""
    pairs = _read_pairs(csv_path, TranslationDirection(job.direction))
    with TERMBASE_WRITE_LOCK:
        seen: set[tuple[str, str]] = {
            (zh, en) for zh, en in session.execute(select(Term.zh_key, Term.en_key))
        }
        seen.update(
            (zh, en) for zh, en in session.execute(select(CandidateTerm.zh_key, CandidateTerm.en_key))
        )
        now = utcnow()
        inserted = 0
        for zh, en in pairs:
            key = (normalize_key(zh), normalize_key(en))
            if key in seen:
                continue
            seen.add(key)
            session.add(
                CandidateTerm(
                    zh=zh[:500],
                    en=en[:500],
                    zh_key=key[0][:500],
                    en_key=key[1][:500],
                    source_job_id=job.id,
                    created_at=now,
                )
            )
            inserted += 1
        session.commit()
        return inserted


def _search_conditions(q: str | None) -> list:
    if not q or not q.strip():
        return []
    q = q.strip()
    return [or_(CandidateTerm.zh.contains(q, autoescape=True), CandidateTerm.en.contains(q, autoescape=True))]


def _with_filename(conditions: list):
    return (
        select(CandidateTerm, TranslationJob.filename)
        .outerjoin(TranslationJob, CandidateTerm.source_job_id == TranslationJob.id)
        .where(*conditions)
        .order_by(CandidateTerm.id)
    )


def list_candidates(
    session: Session, q: str | None = None, page: int = 1, page_size: int = 20
) -> tuple[list[tuple[CandidateTerm, str | None]], int]:
    """返回 ([(候选术语, 来源任务文件名)], 总数)，id 升序。"""
    conditions = _search_conditions(q)
    total = session.scalar(select(func.count()).select_from(CandidateTerm).where(*conditions)) or 0
    stmt = _with_filename(conditions).offset((page - 1) * page_size).limit(page_size)
    return [(c, filename) for c, filename in session.execute(stmt)], total


def all_candidates(session: Session, q: str | None = None) -> list[tuple[CandidateTerm, str | None]]:
    """搜索条件下的全部候选术语（不分页），用于导出。"""
    return [(c, filename) for c, filename in session.execute(_with_filename(_search_conditions(q)))]


class ReviewInvalidError(Exception):
    def __init__(self, invalid_rows: list[InvalidRow]):
        super().__init__("审核文件有无效行")
        self.invalid_rows = invalid_rows


@dataclass(frozen=True)
class ReviewResult:
    approved: int
    rejected: int
    updated: int


def apply_review(session: Session, rows: list[CandidateReviewRow]) -> ReviewResult:
    """按线下审核文件整批处理：通过的进入术语库，驳回的删除，留空的保留并同步改过的中英文。

    任何一行引用了不存在的候选术语，或通过的行与术语库、同批通过的行冲突，都整批拒绝，不做任何修改。
    """
    with TERMBASE_WRITE_LOCK:
        ids = [r.id for r in rows]
        found = {c.id: c for c in session.scalars(select(CandidateTerm).where(CandidateTerm.id.in_(ids)))} if ids else {}
        missing = [
            InvalidRow(row=r.row, reason=f"编号 {r.id} 的候选术语不存在（可能已被审核或驳回）")
            for r in rows
            if r.id not in found
        ]
        if missing:
            raise ReviewInvalidError(missing)

        approved_rows = [r for r in rows if r.decision == DECISION_APPROVE]
        drafts = [
            TermDraft(zh=r.zh, en=r.en, applicable_direction=r.applicable_direction, ref=r.row, note=r.note)
            for r in approved_rows
        ]
        conflicts = find_conflicts(drafts, [term_to_draft(t) for t in session.scalars(select(Term))])
        if conflicts:
            raise TermConflictError(conflicts)

        approved = rejected = updated = 0
        for draft in drafts:
            term = Term()
            _apply(term, draft)
            session.add(term)
        for r in rows:
            candidate = found[r.id]
            if r.decision in (DECISION_APPROVE, DECISION_REJECT):
                session.delete(candidate)
                if r.decision == DECISION_APPROVE:
                    approved += 1
                else:
                    rejected += 1
            elif (candidate.zh, candidate.en) != (r.zh, r.en):
                candidate.zh = r.zh
                candidate.en = r.en
                candidate.zh_key = normalize_key(r.zh)[:500]
                candidate.en_key = normalize_key(r.en)[:500]
                updated += 1
        session.commit()
        return ReviewResult(approved=approved, rejected=rejected, updated=updated)


def approve(session: Session, items: list[ApproveItem]) -> ApproveResult:
    """逐条通过：有冲突的候选保留并返回冲突明细；批次内先通过的术语参与后续条目的检查。"""
    result = ApproveResult(approved=[], conflicts=[], missing=[])
    with TERMBASE_WRITE_LOCK:
        existing = [term_to_draft(t) for t in session.scalars(select(Term).order_by(Term.id))]
        for item in items:
            candidate = session.get(CandidateTerm, item.id)
            if candidate is None:
                result.missing.append(item.id)
                continue
            draft = TermDraft(
                zh=item.zh if item.zh is not None else candidate.zh,
                en=item.en if item.en is not None else candidate.en,
                applicable_direction=item.applicable_direction,
                note=item.note,
            )
            conflicts = find_conflicts([draft], existing)
            if conflicts:
                result.conflicts.append(
                    CandidateConflictOut(
                        id=item.id,
                        conflicts=[ConflictOut.from_conflict(c) for c in conflicts],
                    )
                )
                continue
            term = Term()
            _apply(term, draft)
            session.add(term)
            session.delete(candidate)
            session.flush()
            existing.append(term_to_draft(term))
            result.approved.append(item.id)
        session.commit()
    return result


def reject(session: Session, ids: list[int]) -> int:
    if not ids:
        return 0
    result = session.execute(delete(CandidateTerm).where(CandidateTerm.id.in_(ids)))
    session.commit()
    return result.rowcount
