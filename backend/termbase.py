"""术语库领域逻辑：规范化、唯一性校验与增删改查。

唯一性规则：在同一个翻译方向上，原文一侧的规范化表述在术语库中必须唯一。
双向术语同时占用英译中（原文=英文）和中译英（原文=中文）；
仅英译中只占用英译中；仅中译英只占用中译英。
"""

import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.enums import ApplicableDirection, TranslationDirection
from backend.models import Term, utcnow

# 所有术语库写操作（增删改、批量导入、候选术语通过）都在这把锁下执行。
# 应用是单进程单 worker，进程内锁即可保证“校验 + 写入”不被并发打断。
TERMBASE_WRITE_LOCK = threading.Lock()


def normalize_key(s: str) -> str:
    # 与 babeldoc Glossary.normalize_source 一致：连续空白合并为一个空格、去首尾空白、小写。
    # babeldoc 匹配术语时不区分大小写，并按此规范化去重，唯一性必须用同一口径。
    return re.sub(r"\s+", " ", s).strip().lower()


@dataclass(frozen=True)
class TermDraft:
    """待校验的术语。ref 标识来源：Excel 行号、已有术语 id 或 None。note 不参与唯一性。"""

    zh: str
    en: str
    applicable_direction: ApplicableDirection
    ref: int | None = None
    note: str | None = None


@dataclass(frozen=True)
class Conflict:
    """draft（ref）与 other（other_ref）在 direction 上的原文一侧表述相同。

    other_is_term 为 True 时 other_ref 是术语库中已有术语的 id，否则是同批草稿的 ref。
    """

    ref: int | None
    direction: TranslationDirection
    source_text: str
    other_ref: int | None
    other_zh: str
    other_en: str
    other_is_term: bool


class TermConflictError(Exception):
    def __init__(self, conflicts: list[Conflict]):
        super().__init__("与术语库中已有术语冲突")
        self.conflicts = conflicts


class TermNotFoundError(Exception):
    pass


def source_keys(draft: TermDraft) -> list[tuple[TranslationDirection, str]]:
    """草稿占用的 (翻译方向, 原文一侧规范化表述)。"""
    en2zh = (TranslationDirection.en2zh, normalize_key(draft.en))
    zh2en = (TranslationDirection.zh2en, normalize_key(draft.zh))
    if draft.applicable_direction is ApplicableDirection.both:
        return [en2zh, zh2en]
    if draft.applicable_direction is ApplicableDirection.en2zh:
        return [en2zh]
    return [zh2en]


def _source_text(draft: TermDraft, direction: TranslationDirection) -> str:
    text = draft.en if direction is TranslationDirection.en2zh else draft.zh
    return text.strip()


def find_conflicts(
    drafts: Sequence[TermDraft], existing: Iterable[TermDraft]
) -> list[Conflict]:
    """返回草稿之间、草稿与已有术语之间的全部冲突。existing 的 ref 为术语 id。"""
    occupied: dict[tuple[TranslationDirection, str], tuple[TermDraft, bool]] = {}
    for term in existing:
        for key in source_keys(term):
            occupied.setdefault(key, (term, True))

    conflicts: list[Conflict] = []
    for draft in drafts:
        for key in source_keys(draft):
            hit = occupied.get(key)
            if hit is None:
                continue
            other, other_is_term = hit
            conflicts.append(
                Conflict(
                    ref=draft.ref,
                    direction=key[0],
                    source_text=_source_text(draft, key[0]),
                    other_ref=other.ref,
                    other_zh=other.zh,
                    other_en=other.en,
                    other_is_term=other_is_term,
                )
            )
        for key in source_keys(draft):
            occupied.setdefault(key, (draft, False))
    return conflicts


def term_to_draft(term: Term) -> TermDraft:
    return TermDraft(
        zh=term.zh,
        en=term.en,
        applicable_direction=ApplicableDirection(term.applicable_direction),
        ref=term.id,
    )


def _candidates_for(session: Session, draft: TermDraft, exclude_id: int | None) -> list[TermDraft]:
    """可能与 draft 冲突的已有术语（按规范化列预筛，方向语义交给 find_conflicts）。"""
    stmt = select(Term).where(
        or_(Term.en_key == normalize_key(draft.en), Term.zh_key == normalize_key(draft.zh))
    )
    if exclude_id is not None:
        stmt = stmt.where(Term.id != exclude_id)
    return [term_to_draft(t) for t in session.scalars(stmt)]


def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    note = note.strip()
    return note or None


def _apply(term: Term, draft: TermDraft) -> None:
    term.zh = draft.zh.strip()
    term.en = draft.en.strip()
    term.applicable_direction = draft.applicable_direction.value
    term.note = _clean_note(draft.note)
    term.zh_key = normalize_key(term.zh)
    term.en_key = normalize_key(term.en)
    term.updated_at = utcnow()


def list_terms(
    session: Session,
    q: str | None = None,
    applicable_direction: ApplicableDirection | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Term], int]:
    conditions = []
    if q and q.strip():
        q = q.strip()
        conditions.append(
            or_(Term.zh.contains(q, autoescape=True), Term.en.contains(q, autoescape=True),
                Term.note.contains(q, autoescape=True))
        )
    if applicable_direction is not None:
        conditions.append(Term.applicable_direction == applicable_direction.value)

    total = session.scalar(select(func.count()).select_from(Term).where(*conditions)) or 0
    stmt = (
        select(Term)
        .where(*conditions)
        .order_by(Term.updated_at.desc(), Term.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(session.scalars(stmt)), total


def all_terms(session: Session) -> list[Term]:
    return list(session.scalars(select(Term).order_by(Term.id)))


def create_term(session: Session, draft: TermDraft) -> Term:
    with TERMBASE_WRITE_LOCK:
        conflicts = find_conflicts([draft], _candidates_for(session, draft, None))
        if conflicts:
            raise TermConflictError(conflicts)
        term = Term()
        _apply(term, draft)
        session.add(term)
        session.commit()
        return term


def update_term(session: Session, term_id: int, draft: TermDraft) -> Term:
    with TERMBASE_WRITE_LOCK:
        term = session.get(Term, term_id)
        if term is None:
            raise TermNotFoundError(term_id)
        conflicts = find_conflicts([draft], _candidates_for(session, draft, term_id))
        if conflicts:
            raise TermConflictError(conflicts)
        _apply(term, draft)
        session.commit()
        return term


def delete_term(session: Session, term_id: int) -> None:
    with TERMBASE_WRITE_LOCK:
        term = session.get(Term, term_id)
        if term is None:
            raise TermNotFoundError(term_id)
        session.delete(term)
        session.commit()


def bulk_insert(session: Session, drafts: Sequence[TermDraft]) -> int:
    """整批写入：任何一条冲突（与已有术语或同批之间）都不写入，抛 TermConflictError。"""
    with TERMBASE_WRITE_LOCK:
        existing = [term_to_draft(t) for t in all_terms(session)]
        conflicts = find_conflicts(drafts, existing)
        if conflicts:
            raise TermConflictError(conflicts)
        for draft in drafts:
            term = Term()
            _apply(term, draft)
            session.add(term)
        session.commit()
        return len(drafts)
