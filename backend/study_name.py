"""研究名称（ADR 0006）：文档里与源语言研究名称相同的文字，整段译成目标语言的研究名称。

任务开始时按研究名称生成一条 (原文, 译文)，排在术语快照最前面（snapshot.py）；同时判断封面标题会不会按研究名称翻译，
不会时记下原因，任务成功后在任务列表里提示。
"""

from backend.enums import CoverTitleIssue, TranslationDirection
from backend.models import Project
from backend.term_category import compact


def _names(project: Project | None) -> tuple[str, str]:
    if project is None:
        return "", ""
    return (project.name_zh or "").strip(), (project.name_en or "").strip()


def study_name_pair(project: Project | None, direction: TranslationDirection) -> tuple[str, str] | None:
    """(原文, 译文)；中文、英文研究名称有一个没填时为 None。"""
    zh, en = _names(project)
    if not zh or not en:
        return None
    return (en, zh) if direction is TranslationDirection.en2zh else (zh, en)


def cover_title_issue(
    project: Project | None, direction: TranslationDirection, title: str | None
) -> CoverTitleIssue | None:
    """封面标题不会按研究名称翻译的原因；文档没有封面标题，或者会按研究名称翻译时为 None。

    和 BabelDOC 匹配术语的口径一致：源语言研究名称去掉空白、不区分大小写后包含在封面标题里，就算对得上。
    """
    if not title:
        return None
    zh, en = _names(project)
    if not zh and not en:
        return CoverTitleIssue.missing_both
    if not zh:
        return CoverTitleIssue.missing_zh
    if not en:
        return CoverTitleIssue.missing_en
    source = en if direction is TranslationDirection.en2zh else zh
    return None if compact(source) in compact(title) else CoverTitleIssue.mismatch
