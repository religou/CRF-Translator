"""业务枚举。取值存库，label 为界面显示的中文。"""

from enum import Enum


class ApplicableDirection(str, Enum):
    """术语的适用方向。"""

    both = "both"
    en2zh = "en2zh"
    zh2en = "zh2en"

    @property
    def label(self) -> str:
        return _APPLICABLE_DIRECTION_LABELS[self]

    @classmethod
    def from_label(cls, label: str) -> "ApplicableDirection":
        for member, text in _APPLICABLE_DIRECTION_LABELS.items():
            if text == label:
                return member
        raise ValueError(label)


_APPLICABLE_DIRECTION_LABELS = {
    ApplicableDirection.both: "双向",
    ApplicableDirection.en2zh: "仅英译中",
    ApplicableDirection.zh2en: "仅中译英",
}


class TermOrigin(str, Enum):
    """术语来源：项目术语库里的术语是怎么进来的。"""

    global_ = "global"
    auto = "auto"
    manual = "manual"

    @property
    def label(self) -> str:
        return _TERM_ORIGIN_LABELS[self]


_TERM_ORIGIN_LABELS = {
    TermOrigin.global_: "全局",
    TermOrigin.auto: "自动抽取",
    TermOrigin.manual: "人工",
}


class TermCategory(str, Enum):
    """术语分类：术语在 CRF 版面上出现的位置类型。成员顺序即同一原文多条记录之间的优先顺序（ADR 0005）。"""

    form = "form"
    variable = "variable"
    option = "option"
    cover = "cover"
    other = "other"

    @property
    def label(self) -> str:
        return _TERM_CATEGORY_LABELS[self]

    @property
    def rank(self) -> int:
        return list(TermCategory).index(self)

    @classmethod
    def from_label(cls, label: str) -> "TermCategory":
        for member, text in _TERM_CATEGORY_LABELS.items():
            if text == label:
                return member
        raise ValueError(label)


_TERM_CATEGORY_LABELS = {
    TermCategory.form: "表单名称",
    TermCategory.variable: "变量名称",
    TermCategory.option: "选项",
    TermCategory.cover: "封面标题",
    TermCategory.other: "其他",
}


class TranslationDirection(str, Enum):
    """翻译方向。"""

    en2zh = "en2zh"
    zh2en = "zh2en"

    @property
    def label(self) -> str:
        return "英译中" if self is TranslationDirection.en2zh else "中译英"

    @property
    def lang_in(self) -> str:
        return "en" if self is TranslationDirection.en2zh else "zh"

    @property
    def lang_out(self) -> str:
        return "zh" if self is TranslationDirection.en2zh else "en"


class CoverTitleIssue(str, Enum):
    """封面标题没有按研究名称翻译的原因（ADR 0006）。"""

    missing_zh = "missing_zh"
    missing_en = "missing_en"
    missing_both = "missing_both"
    # 源语言研究名称和封面标题对不上
    mismatch = "mismatch"

    def notice(self, direction: TranslationDirection) -> str:
        if self is CoverTitleIssue.mismatch:
            language = "英文" if direction is TranslationDirection.en2zh else "中文"
            reason = f"{language}研究名称与封面标题不一致"
        else:
            reason = _MISSING_NAME_REASONS[self]
        return f"封面标题未按研究名称翻译：{reason}"


_MISSING_NAME_REASONS = {
    CoverTitleIssue.missing_zh: "未填写中文研究名称",
    CoverTitleIssue.missing_en: "未填写英文研究名称",
    CoverTitleIssue.missing_both: "未填写中文和英文研究名称",
}


class JobStatus(str, Enum):
    """翻译任务状态。"""

    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"

    @property
    def label(self) -> str:
        return _JOB_STATUS_LABELS[self]


_JOB_STATUS_LABELS = {
    JobStatus.queued: "排队中",
    JobStatus.running: "运行中",
    JobStatus.succeeded: "已完成",
    JobStatus.failed: "失败",
    JobStatus.cancelled: "已取消",
}
