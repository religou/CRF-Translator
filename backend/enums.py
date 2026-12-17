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
