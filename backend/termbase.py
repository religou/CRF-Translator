"""全局术语库与项目术语库的领域逻辑：规范化、唯一性校验与增删改查。

两个术语库存在同一张表里：project_id 为空的术语属于全局术语库，否则属于该项目的项目术语库。
函数参数 project_id 为 None 时操作全局术语库。

唯一性规则：在同一个翻译方向上，原文一侧的规范化表述在同一个术语库中必须唯一。
双向术语同时占用英译中（原文=英文）和中译英（原文=中文）；
仅英译中只占用英译中；仅中译英只占用中译英。
项目术语库与全局术语库之间不要求唯一：原文相同、译法不同的项目术语覆盖全局术语（ADR 0003），
但中文、英文和适用方向都与某条全局术语相同的项目术语没有意义，不允许保存。
"""

import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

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
    same_as_global 为 True 时 other 是一条与项目术语完全相同的全局术语。
    """

    ref: int | None
    direction: TranslationDirection
    source_text: str
    other_ref: int | None
    other_zh: str
    other_en: str
    other_is_term: bool
    same_as_global: bool = False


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


def _identity(draft: TermDraft) -> tuple[str, str, ApplicableDirection]:
    return normalize_key(draft.zh), normalize_key(draft.en), draft.applicable_direction


def find_same_as_global(
    drafts: Sequence[TermDraft], global_terms: Iterable[TermDraft]
) -> list[Conflict]:
    """中文、英文（规范化后）和适用方向都与某条全局术语相同的项目术语草稿。"""
    by_identity = {_identity(t): t for t in global_terms}
    conflicts = []
    for draft in drafts:
        other = by_identity.get(_identity(draft))
        if other is None:
            continue
        direction = source_keys(draft)[0][0]
        conflicts.append(
            Conflict(
                ref=draft.ref,
                direction=direction,
                source_text=_source_text(draft, direction),
                other_ref=other.ref,
                other_zh=other.zh,
                other_en=other.en,
                other_is_term=True,
                same_as_global=True,
            )
        )
    return conflicts


def term_to_draft(term: Term) -> TermDraft:
    return TermDraft(
        zh=term.zh,
        en=term.en,
        applicable_direction=ApplicableDirection(term.applicable_direction),
        ref=term.id,
    )


def in_termbase(project_id: int | None):
    """SQL 条件：术语属于全局术语库（project_id 为 None）或该项目的项目术语库。"""
    return Term.project_id.is_(None) if project_id is None else Term.project_id == project_id


def _nearby(session: Session, draft: TermDraft, project_id: int | None, exclude_id: int | None) -> list[TermDraft]:
    """可能与 draft 冲突或相同的已有术语（按规范化列预筛，方向语义交给 find_conflicts）。"""
    stmt = select(Term).where(
        in_termbase(project_id),
        or_(Term.en_key == normalize_key(draft.en), Term.zh_key == normalize_key(draft.zh)),
    )
    if exclude_id is not None:
        stmt = stmt.where(Term.id != exclude_id)
    return [term_to_draft(t) for t in session.scalars(stmt)]


def check_drafts(
    session: Session, drafts: Sequence[TermDraft], project_id: int | None,
    existing: Iterable[TermDraft] | None = None,
) -> list[Conflict]:
    """草稿写入 project_id 对应术语库前的全部冲突。existing 缺省时读取该术语库全部术语。"""
    if existing is None:
        existing = [term_to_draft(t) for t in all_terms(session, project_id)]
    conflicts = find_conflicts(drafts, existing)
    if project_id is not None:
        conflicts += find_same_as_global(drafts, [term_to_draft(t) for t in all_terms(session, None)])
    return conflicts


def _check_one(session: Session, draft: TermDraft, project_id: int | None, exclude_id: int | None) -> None:
    conflicts = find_conflicts([draft], _nearby(session, draft, project_id, exclude_id))
    if project_id is not None:
        conflicts += find_same_as_global([draft], _nearby(session, draft, None, None))
    if conflicts:
        raise TermConflictError(conflicts)


def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    note = note.strip()
    return note or None


def apply_draft(term: Term, draft: TermDraft) -> None:
    term.zh = draft.zh.strip()
    term.en = draft.en.strip()
    term.applicable_direction = draft.applicable_direction.value
    term.note = _clean_note(draft.note)
    term.zh_key = normalize_key(term.zh)
    term.en_key = normalize_key(term.en)
    term.updated_at = utcnow()


def new_term(draft: TermDraft, project_id: int | None) -> Term:
    term = Term(project_id=project_id)
    apply_draft(term, draft)
    return term


def list_terms(
    session: Session,
    project_id: int | None,
    q: str | None = None,
    applicable_direction: ApplicableDirection | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Term], int]:
    conditions = [in_termbase(project_id)]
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


def all_terms(session: Session, project_id: int | None) -> list[Term]:
    return list(session.scalars(select(Term).where(in_termbase(project_id)).order_by(Term.id)))


def get_term(session: Session, project_id: int | None, term_id: int) -> Term:
    term = session.get(Term, term_id)
    if term is None or term.project_id != project_id:
        raise TermNotFoundError(term_id)
    return term


def create_term(session: Session, project_id: int | None, draft: TermDraft) -> Term:
    with TERMBASE_WRITE_LOCK:
        _check_one(session, draft, project_id, None)
        term = new_term(draft, project_id)
        session.add(term)
        session.commit()
        return term


def update_term(session: Session, project_id: int | None, term_id: int, draft: TermDraft) -> Term:
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        _check_one(session, draft, project_id, term_id)
        apply_draft(term, draft)
        session.commit()
        return term


def delete_term(session: Session, project_id: int | None, term_id: int) -> None:
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        session.delete(term)
        session.commit()


def bulk_insert(session: Session, project_id: int | None, drafts: Sequence[TermDraft]) -> int:
    """整批写入：任何一条冲突（与已有术语、同批之间，或与全局术语完全相同）都不写入，抛 TermConflictError。"""
    with TERMBASE_WRITE_LOCK:
        conflicts = check_drafts(session, drafts, project_id)
        if conflicts:
            raise TermConflictError(conflicts)
        for draft in drafts:
            session.add(new_term(draft, project_id))
        session.commit()
        return len(drafts)


def move_to_global(session: Session, project_id: int, term_id: int) -> Term:
    """把项目术语移到全局术语库。全局术语库在同一翻译方向上已有相同原文时抛 TermConflictError，不移动。"""
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        draft = term_to_draft(term)
        conflicts = find_conflicts([draft], _nearby(session, draft, None, None))
        if conflicts:
            raise TermConflictError(conflicts)
        term.project_id = None
        term.updated_at = utcnow()
        session.commit()
        return term


@dataclass
class GlobalRelation:
    """一条项目术语和全局术语库的关系。"""

    # 有一条中文、英文和适用方向都相同的全局术语
    same_as_global: Term | None = None
    # 被这条项目术语覆盖（同一翻译方向上原文相同、译法不同）的全局术语
    overridden: list[Term] = field(default_factory=list)


def global_relations(session: Session, project_terms: Sequence[Term]) -> dict[int, GlobalRelation]:
    """项目术语 id → 它和全局术语库的关系。"""
    if not project_terms:
        return {}
    zh_keys = {t.zh_key for t in project_terms}
    en_keys = {t.en_key for t in project_terms}
    nearby = list(session.scalars(
        select(Term)
        .where(in_termbase(None), or_(Term.zh_key.in_(zh_keys), Term.en_key.in_(en_keys)))
        .order_by(Term.id)
    ))
    occupied: dict[tuple[TranslationDirection, str], list[Term]] = {}
    for g in nearby:
        for key in source_keys(term_to_draft(g)):
            occupied.setdefault(key, []).append(g)
    relations = {}
    for term in project_terms:
        draft = term_to_draft(term)
        relation = GlobalRelation()
        for key in source_keys(draft):
            for g in occupied.get(key, []):
                if _identity(term_to_draft(g)) == _identity(draft):
                    relation.same_as_global = g
                elif g not in relation.overridden:
                    relation.overridden.append(g)
        relations[term.id] = relation
    return relations
