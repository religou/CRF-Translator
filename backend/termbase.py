"""全局术语库与项目术语库的领域逻辑：规范化、唯一性校验与增删改查。

两个术语库存在同一张表里：project_id 为空的术语属于全局术语库，否则属于该项目的项目术语库。
函数参数 project_id 为 None 时操作全局术语库。

唯一性规则：在同一个术语库、同一个翻译方向、同一个分类下，原文一侧的规范化表述必须唯一（ADR 0005）。
双向术语同时占用英译中（原文=英文）和中译英（原文=中文）；
仅英译中只占用英译中；仅中译英只占用中译英。
同一原文不同分类的几条记录，译法允许不同；翻译时按分类顺序只取第一条（见 snapshot.py）。

待补英文：全局术语的英文可以暂时为空，这时适用方向只能是仅中译英，不参与翻译、不复制进项目、
不参与和项目术语的比较；补上英文后自动生效。项目术语的英文不能为空。
项目术语库与全局术语库之间不要求唯一：原文相同、译法不同的项目术语覆盖全局术语（ADR 0003），
和全局术语完全相同的项目术语也允许（翻译后会把用到的全局术语复制进项目术语库，ADR 0004）。
"""

import re
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum

from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.orm import Session

from backend.enums import ApplicableDirection, TermCategory, TermOrigin, TranslationDirection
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
    """待校验的术语。ref 标识来源：Excel 行号、已有术语 id 或 None。"""

    zh: str
    en: str
    applicable_direction: ApplicableDirection
    ref: int | None = None
    category: TermCategory = TermCategory.other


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


class TermInvalidError(Exception):
    """术语内容本身不合规（不是和其他术语冲突）。"""


class TermbaseChangedError(Exception):
    """按筛选条件删除时，符合条件的条数和确认时看到的不同。"""

    def __init__(self, expected: int, actual: int):
        super().__init__(f"符合条件的术语从 {expected} 条变成了 {actual} 条")
        self.expected = expected
        self.actual = actual


PENDING_EN_DIRECTION_MESSAGE = "英文为空（待补英文）时，适用方向只能是“仅中译英”"
PENDING_EN_PROJECT_MESSAGE = "项目术语的英文不能为空"


def is_pending(term) -> bool:
    """英文为空、待补英文的术语（Term 或 TermDraft）。"""
    return not (term.en or "").strip()


def check_pending_en(draft: TermDraft, project_id: int | None) -> None:
    if not is_pending(draft):
        return
    if project_id is not None:
        raise TermInvalidError(PENDING_EN_PROJECT_MESSAGE)
    if draft.applicable_direction is not ApplicableDirection.zh2en:
        raise TermInvalidError(PENDING_EN_DIRECTION_MESSAGE)


def source_keys(draft: TermDraft) -> list[tuple[TranslationDirection, str]]:
    """草稿占用的 (翻译方向, 原文一侧规范化表述)。原文为空的方向不占用（待补英文的术语）。"""
    en2zh = (TranslationDirection.en2zh, normalize_key(draft.en))
    zh2en = (TranslationDirection.zh2en, normalize_key(draft.zh))
    if draft.applicable_direction is ApplicableDirection.both:
        keys = [en2zh, zh2en]
    elif draft.applicable_direction is ApplicableDirection.en2zh:
        keys = [en2zh]
    else:
        keys = [zh2en]
    return [key for key in keys if key[1]]


def unique_keys(draft: TermDraft) -> list[tuple[TranslationDirection, str, TermCategory]]:
    """草稿在唯一性校验中占用的 (翻译方向, 原文一侧规范化表述, 分类)。"""
    return [(direction, source, draft.category) for direction, source in source_keys(draft)]


def _source_text(draft: TermDraft, direction: TranslationDirection) -> str:
    text = draft.en if direction is TranslationDirection.en2zh else draft.zh
    return text.strip()


def find_conflicts(
    drafts: Sequence[TermDraft], existing: Iterable[TermDraft]
) -> list[Conflict]:
    """返回草稿之间、草稿与已有术语之间的全部冲突。existing 的 ref 为术语 id。"""
    occupied: dict[tuple[TranslationDirection, str, TermCategory], tuple[TermDraft, bool]] = {}
    for term in existing:
        for key in unique_keys(term):
            occupied.setdefault(key, (term, True))

    conflicts: list[Conflict] = []
    for draft in drafts:
        for key in unique_keys(draft):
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
        for key in unique_keys(draft):
            occupied.setdefault(key, (draft, False))
    return conflicts


def _identity(draft: TermDraft) -> tuple[str, str, ApplicableDirection]:
    return normalize_key(draft.zh), normalize_key(draft.en), draft.applicable_direction


def term_to_draft(term: Term) -> TermDraft:
    return TermDraft(
        zh=term.zh,
        en=term.en,
        applicable_direction=ApplicableDirection(term.applicable_direction),
        ref=term.id,
        category=TermCategory(term.category or TermCategory.other.value),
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
) -> list[Conflict]:
    """草稿写入 project_id 对应术语库前的全部冲突。"""
    return find_conflicts(drafts, [term_to_draft(t) for t in all_terms(session, project_id)])


def _check_one(session: Session, draft: TermDraft, project_id: int | None, exclude_id: int | None) -> None:
    conflicts = find_conflicts([draft], _nearby(session, draft, project_id, exclude_id))
    if conflicts:
        raise TermConflictError(conflicts)


def apply_draft(term: Term, draft: TermDraft) -> None:
    term.zh = draft.zh.strip()
    term.en = draft.en.strip()
    term.applicable_direction = draft.applicable_direction.value
    term.category = draft.category.value
    term.zh_key = normalize_key(term.zh)
    term.en_key = normalize_key(term.en)
    term.updated_at = utcnow()


def new_term(
    draft: TermDraft,
    project_id: int | None,
    origin: TermOrigin = TermOrigin.manual,
    source_job_id: int | None = None,
) -> Term:
    term = Term(project_id=project_id, origin=origin.value, source_job_id=source_job_id)
    apply_draft(term, draft)
    # 创建时间只在新建时记，编辑和移到全局术语库都不变
    term.created_at = term.updated_at
    return term


CATEGORY_ORDER = case({c.value: c.rank for c in TermCategory}, value=Term.category, else_=len(TermCategory))
# 同一原文的几条记录排在一起，组内按分类顺序；排序值相同时用它兜底，翻页结果稳定
SOURCE_ORDER = (Term.en_key, Term.zh_key, CATEGORY_ORDER, Term.id)


class TermSort(str, Enum):
    """术语列表可以按哪一列排序。"""

    en = "en"
    zh = "zh"
    created_at = "created_at"
    updated_at = "updated_at"


class SortOrder(str, Enum):
    asc = "asc"
    desc = "desc"


def term_order_by(sort: TermSort | None, order: SortOrder | None) -> list:
    """列表的排序。不指定时按修改时间从新到旧。

    按英文排时待补英文（英文为空）的术语放在最后，不论升序降序。中文按数据库排序规则比较（按编码，不按拼音）。
    """
    sort = sort or TermSort.updated_at
    if order is None:
        order = SortOrder.desc if sort in (TermSort.created_at, TermSort.updated_at) else SortOrder.asc
    column = {TermSort.en: Term.en_key, TermSort.zh: Term.zh_key,
              TermSort.created_at: Term.created_at, TermSort.updated_at: Term.updated_at}[sort]
    primary = column.desc() if order is SortOrder.desc else column.asc()
    head = [case((Term.en_key == "", 1), else_=0)] if sort is TermSort.en else []
    return [*head, primary, *SOURCE_ORDER]


@dataclass(frozen=True)
class TermFilter:
    """术语列表的筛选条件；列表、按条件删除共用，保证删的就是列表里显示的那些。"""

    q: str | None = None
    applicable_direction: ApplicableDirection | None = None
    origin: TermOrigin | None = None
    category: TermCategory | None = None
    pending_en: bool | None = None

    def conditions(self, project_id: int | None) -> list:
        conditions = [in_termbase(project_id)]
        if self.pending_en is not None:
            conditions.append(Term.en_key == "" if self.pending_en else Term.en_key != "")
        if self.origin is not None:
            conditions.append(Term.origin == self.origin.value)
        if self.category is not None:
            conditions.append(Term.category == self.category.value)
        if self.q and self.q.strip():
            q = self.q.strip()
            conditions.append(
                or_(Term.zh.contains(q, autoescape=True), Term.en.contains(q, autoescape=True))
            )
        if self.applicable_direction is not None:
            conditions.append(Term.applicable_direction == self.applicable_direction.value)
        return conditions


def list_terms(
    session: Session,
    project_id: int | None,
    q: str | None = None,
    applicable_direction: ApplicableDirection | None = None,
    page: int = 1,
    page_size: int = 20,
    origin: TermOrigin | None = None,
    category: TermCategory | None = None,
    pending_en: bool | None = None,
    sort: TermSort | None = None,
    order: SortOrder | None = None,
) -> tuple[list[Term], int]:
    conditions = TermFilter(q, applicable_direction, origin, category, pending_en).conditions(project_id)
    total = session.scalar(select(func.count()).select_from(Term).where(*conditions)) or 0
    stmt = (
        select(Term)
        .where(*conditions)
        .order_by(*term_order_by(sort, order))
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
    check_pending_en(draft, project_id)
    with TERMBASE_WRITE_LOCK:
        _check_one(session, draft, project_id, None)
        term = new_term(draft, project_id)
        session.add(term)
        session.commit()
        return term


def update_term(session: Session, project_id: int | None, term_id: int, draft: TermDraft) -> Term:
    check_pending_en(draft, project_id)
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        _check_one(session, draft, project_id, term_id)
        # 改了译法的项目术语算人工确认过：来源改为人工，不再关联写入它的任务。只改分类不算。
        before = (term.zh, term.en, term.applicable_direction)
        apply_draft(term, draft)
        if (term.zh, term.en, term.applicable_direction) != before:
            term.origin = TermOrigin.manual.value
            term.source_job_id = None
        session.commit()
        return term


def delete_term(session: Session, project_id: int | None, term_id: int) -> None:
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        session.delete(term)
        session.commit()


def delete_terms(session: Session, project_id: int | None, ids: Sequence[int]) -> int:
    """批量删除，只删属于该术语库的；返回删除条数。"""
    if not ids:
        return 0
    with TERMBASE_WRITE_LOCK:
        terms = list(session.scalars(select(Term).where(in_termbase(project_id), Term.id.in_(list(ids)))))
        for term in terms:
            session.delete(term)
        session.commit()
        return len(terms)


def delete_matching(session: Session, project_id: int | None, term_filter: TermFilter, expected: int) -> int:
    """删除术语库里符合筛选条件的全部术语，返回删除条数。

    expected 是确认时看到的条数；和现在符合条件的条数不同时（比如翻译任务刚补入了术语）一条都不删，
    抛 TermbaseChangedError。
    """
    conditions = term_filter.conditions(project_id)
    with TERMBASE_WRITE_LOCK:
        actual = session.scalar(select(func.count()).select_from(Term).where(*conditions)) or 0
        if actual != expected:
            raise TermbaseChangedError(expected, actual)
        deleted = session.execute(
            delete(Term).where(*conditions).execution_options(synchronize_session=False)
        ).rowcount
        session.commit()
        return deleted


def bulk_insert(session: Session, project_id: int | None, drafts: Sequence[TermDraft]) -> int:
    """整批写入：任何一条冲突（与已有术语、同批之间，或与全局术语完全相同）都不写入，抛 TermConflictError。"""
    for draft in drafts:
        check_pending_en(draft, project_id)
    with TERMBASE_WRITE_LOCK:
        conflicts = check_drafts(session, drafts, project_id)
        if conflicts:
            raise TermConflictError(conflicts)
        for draft in drafts:
            session.add(new_term(draft, project_id))
        session.commit()
        return len(drafts)


def same_source_terms(session: Session, project_id: int | None, term: Term) -> list[Term]:
    """术语库里和 term 在某个翻译方向上原文相同的全部记录（含 term 本身，不看分类），按分类顺序排列。"""
    keys = set(source_keys(term_to_draft(term)))
    nearby = session.scalars(
        select(Term).where(in_termbase(project_id), or_(Term.en_key == term.en_key, Term.zh_key == term.zh_key))
    )
    group = [t for t in nearby if keys & set(source_keys(term_to_draft(t)))]
    return sorted(group, key=lambda t: (TermCategory(t.category).rank, t.id))


def move_to_global(session: Session, project_id: int, term_id: int) -> list[Term]:
    """把项目术语和原文相同的其他记录一起移到全局术语库，保留各自的分类。

    全局术语库在同一翻译方向上已有相同原文（不看分类）时抛 TermConflictError，整组不移动。
    """
    with TERMBASE_WRITE_LOCK:
        term = get_term(session, project_id, term_id)
        group = same_source_terms(session, project_id, term)
        conflicts = []
        for member in group:
            draft = term_to_draft(member)
            occupied = [
                TermDraft(t.zh, t.en, t.applicable_direction, ref=t.ref, category=draft.category)
                for t in _nearby(session, draft, None, None)
            ]
            conflicts += find_conflicts([draft], occupied)
        if conflicts:
            raise TermConflictError(conflicts)
        now = utcnow()
        for member in group:
            member.project_id = None
            member.origin = TermOrigin.manual.value
            member.source_job_id = None
            member.updated_at = now
        session.commit()
        return group


def inconsistent_ids(session: Session, project_id: int | None, terms: Sequence[Term]) -> set[int]:
    """terms 中和同一术语库里原文相同的其他记录译法不一致的术语 id（ADR 0005）。"""
    if not terms:
        return set()
    zh_keys = {t.zh_key for t in terms}
    en_keys = {t.en_key for t in terms}
    nearby = [t for t in session.scalars(
        select(Term).where(in_termbase(project_id), or_(Term.zh_key.in_(zh_keys), Term.en_key.in_(en_keys)))
    ) if not is_pending(t)]
    translations: dict[tuple[TranslationDirection, str], set[tuple[str, str]]] = {}
    for t in nearby:
        for key in source_keys(term_to_draft(t)):
            translations.setdefault(key, set()).add((t.zh_key, t.en_key))
    return {
        t.id for t in terms
        if not is_pending(t)
        and any(len(translations.get(key, ())) > 1 for key in source_keys(term_to_draft(t)))
    }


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
        .where(in_termbase(None), Term.en_key != "", or_(Term.zh_key.in_(zh_keys), Term.en_key.in_(en_keys)))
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
