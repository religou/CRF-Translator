"""按术语翻译（ADR 0007）：给术语抽取出的每一项定译法。

查找顺序：
- 封面标题：和源语言研究名称相同（去掉空白、不区分大小写）时用目标语言研究名称；否则用项目术语库里“封面标题”分类的术语；
  还没有就交给翻译接口。
- 其他项：先查项目术语库，再查全局术语库（项目术语覆盖全局术语，不看分类，ADR 0003、0005）。
  在一个术语库里先找同一分类的术语，找不到再按“表单名称、变量名称、选项、封面标题、其他”的顺序取别的分类。
  都查不到的交给翻译接口，项里包含的术语不锁定。
整项查：先按规范化原文（连续空白合并、去首尾空白、小写），再按去掉全部空白比较，单元格里被拆开的词也能查到。
同一段文字在一个任务里只调用一次翻译接口。
"""

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from backend.enums import ApplicableDirection, TermCategory, TranslationDirection
from backend.models import Term
from backend.term_category import compact
from backend.term_extraction import Item
from backend.termbase import normalize_key

logger = logging.getLogger(__name__)

STUDY_NAME = "study_name"
PROJECT = "project"
GLOBAL = "global"
API = "api"
ORIGIN_LABELS = {STUDY_NAME: "研究名称", PROJECT: "项目术语库", GLOBAL: "全局术语库", API: "AI翻译"}


@dataclass(frozen=True)
class Match:
    target: str
    origin: str
    term: Term | None = None


@dataclass
class Resolved:
    """一项（同一分类、同一原文）的译法，以及它在文档里出现的页码。"""

    category: TermCategory
    text: str
    target: str
    origin: str
    term: Term | None
    pages: list[int] = field(default_factory=list)
    count: int = 0
    # 没能按项切开、整块翻译的文字
    whole_block: bool = False


class TermLookup:
    """项目术语库和全局术语库里在该翻译方向上生效的术语，按原文索引。"""

    def __init__(self, project_terms: Iterable[Term], global_terms: Iterable[Term], direction: TranslationDirection):
        self.direction = direction
        self._tables = [(PROJECT, self._index(project_terms)), (GLOBAL, self._index(global_terms))]

    def _index(self, terms: Iterable[Term]):
        applicable = {ApplicableDirection.both.value, self.direction.value}
        by_norm: dict[str, dict[TermCategory, Term]] = defaultdict(dict)
        by_compact: dict[str, dict[TermCategory, Term]] = defaultdict(dict)
        for term in sorted(terms, key=lambda t: t.id or 0):
            # 待补英文的全局术语不参与翻译
            if term.applicable_direction not in applicable or not (term.en or "").strip() or not term.zh.strip():
                continue
            source = term.en if self.direction is TranslationDirection.en2zh else term.zh
            category = TermCategory(term.category or TermCategory.other.value)
            by_norm[normalize_key(source)].setdefault(category, term)
            by_compact[compact(source)].setdefault(category, term)
        return by_norm, by_compact

    def _target(self, term: Term) -> str:
        return (term.zh if self.direction is TranslationDirection.en2zh else term.en).strip()

    def find(
        self, text: str, category: TermCategory, termbases: tuple[str, ...] = (PROJECT, GLOBAL),
        only_category: bool = False,
    ) -> Match | None:
        for name, (by_norm, by_compact) in self._tables:
            if name not in termbases:
                continue
            candidates = by_norm.get(normalize_key(text)) or by_compact.get(compact(text))
            if not candidates:
                continue
            if category in candidates:
                term = candidates[category]
            elif only_category:
                continue
            else:
                term = candidates[min(candidates, key=lambda c: c.rank)]
            return Match(self._target(term), name, term)
        return None


def resolve_items(
    items: Iterable[Item],
    lookup: TermLookup,
    study_name: tuple[str, str] | None,
    translate: Callable[[str], str],
    concurrency: int = 16,
) -> list[Resolved]:
    """每一项（分类、规范化原文）的译法，按第一次出现的顺序。translate 调用翻译接口，失败时抛异常。"""
    resolved: dict[tuple[TermCategory, str], Resolved] = {}
    for item in items:
        key = (item.category, normalize_key(item.text))
        entry = resolved.get(key)
        if entry is None:
            entry = resolved[key] = Resolved(item.category, item.text, "", "", None)
        entry.count += 1
        if item.page not in entry.pages:
            entry.pages.append(item.page)

    pending: list[Resolved] = []
    for entry in resolved.values():
        match = None
        if entry.category is TermCategory.cover:
            if study_name is not None and compact(study_name[0]) == compact(entry.text):
                match = Match(study_name[1].strip(), STUDY_NAME)
            else:
                match = lookup.find(entry.text, TermCategory.cover, (PROJECT,), only_category=True)
        else:
            match = lookup.find(entry.text, entry.category)
        if match is None:
            pending.append(entry)
        else:
            entry.target, entry.origin, entry.term = match.target, match.origin, match.term

    # 翻译接口：同一段文字只翻一次
    texts = list(dict.fromkeys(compact(e.text) for e in pending))
    first_spelling = {}
    for entry in pending:
        first_spelling.setdefault(compact(entry.text), entry.text)
    if texts:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            results = dict(zip(texts, pool.map(lambda k: translate(first_spelling[k]), texts)))
        for entry in pending:
            entry.target, entry.origin = results[compact(entry.text)].strip(), API
    return list(resolved.values())


def block_table(resolved: Iterable[Resolved]) -> dict[str, str]:
    """给本机翻译服务用的 去掉空白的原文 -> 译法。

    BabelDOC 的文本块不带分类；同一段文字在几种分类里译法不同时，按分类顺序取第一个，并写日志。
    """
    by_key: dict[str, list[Resolved]] = defaultdict(list)
    for entry in resolved:
        by_key[compact(entry.text)].append(entry)
    table = {}
    for key, entries in by_key.items():
        entries.sort(key=lambda e: e.category.rank)
        table[key] = entries[0].target
        if len({e.target for e in entries}) > 1:
            logger.info("“%s”在几种位置上的译法不同，翻译时一律用%s的译法", entries[0].text, entries[0].category.label)
    return table
