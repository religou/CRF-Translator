"""请求与响应模型。"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from backend.enums import ApplicableDirection, JobStatus, TranslationDirection
from backend.models import Term, TranslationJob
from backend.termbase import Conflict, TermDraft
from backend.translation import stage_label


class TermIn(BaseModel):
    zh: str = Field(max_length=500)
    en: str = Field(max_length=500)
    applicable_direction: ApplicableDirection = ApplicableDirection.both
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("zh", "en")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value

    def to_draft(self, ref: int | None = None) -> TermDraft:
        return TermDraft(
            zh=self.zh,
            en=self.en,
            applicable_direction=self.applicable_direction,
            ref=ref,
            note=self.note,
        )


class TermOut(BaseModel):
    id: int
    zh: str
    en: str
    applicable_direction: ApplicableDirection
    applicable_direction_label: str
    note: str | None
    updated_at: datetime

    @classmethod
    def from_term(cls, term: Term) -> "TermOut":
        direction = ApplicableDirection(term.applicable_direction)
        return cls(
            id=term.id,
            zh=term.zh,
            en=term.en,
            applicable_direction=direction,
            applicable_direction_label=direction.label,
            note=term.note,
            updated_at=term.updated_at,
        )


class ConflictWith(BaseModel):
    """冲突对象：术语库中的已有术语（term_id）或导入文件中的另一行（row）。"""

    row: int | None = None
    term_id: int | None = None
    zh: str
    en: str


class ConflictOut(BaseModel):
    direction: str
    direction_label: str
    source_text: str
    row: int | None = None
    term_id: int | None = None
    conflict_with: ConflictWith

    @classmethod
    def from_conflict(
        cls, conflict: Conflict, *, row: int | None = None, term_id: int | None = None
    ) -> "ConflictOut":
        if conflict.other_is_term:
            other = ConflictWith(term_id=conflict.other_ref, zh=conflict.other_zh, en=conflict.other_en)
        else:
            other = ConflictWith(row=conflict.other_ref, zh=conflict.other_zh, en=conflict.other_en)
        return cls(
            direction=conflict.direction.value,
            direction_label=conflict.direction.label,
            source_text=conflict.source_text,
            row=row,
            term_id=term_id,
            conflict_with=other,
        )


class Page[T](BaseModel):
    items: list[T]
    total: int


class JobOut(BaseModel):
    id: int
    filename: str
    direction: TranslationDirection
    direction_label: str
    status: JobStatus
    status_label: str
    queue_position: int | None
    progress: float
    stage_label: str | None
    error_message: str | None
    translate_table_text: bool
    auto_extract_terms: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    has_dual_pdf: bool
    has_mono_pdf: bool
    has_snapshot: bool
    files_purged: bool

    @classmethod
    def from_job(cls, job: TranslationJob, queue_position: int | None) -> "JobOut":
        direction = TranslationDirection(job.direction)
        status = JobStatus(job.status)
        return cls(
            id=job.id,
            filename=job.filename,
            direction=direction,
            direction_label=direction.label,
            status=status,
            status_label=status.label,
            queue_position=queue_position,
            progress=job.progress or 0,
            stage_label=stage_label(job.stage) if status is JobStatus.running else None,
            error_message=job.error_message,
            translate_table_text=job.translate_table_text,
            auto_extract_terms=job.auto_extract_terms,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            has_dual_pdf=job.dual_pdf_path is not None and job.files_purged_at is None,
            has_mono_pdf=job.mono_pdf_path is not None and job.files_purged_at is None,
            has_snapshot=job.snapshot_path is not None,
            files_purged=job.files_purged_at is not None,
        )


class CandidateOut(BaseModel):
    id: int
    zh: str
    en: str
    source_job_id: int | None
    source_filename: str | None
    created_at: datetime


class ApproveItem(BaseModel):
    """通过一条候选术语；未传 zh/en 时用候选原值。"""

    id: int
    zh: str | None = Field(default=None, max_length=500)
    en: str | None = Field(default=None, max_length=500)
    applicable_direction: ApplicableDirection = ApplicableDirection.both
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("zh", "en")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


class ApproveRequest(BaseModel):
    items: list[ApproveItem]


class CandidateConflictOut(BaseModel):
    id: int
    conflicts: list[ConflictOut]


class ApproveResult(BaseModel):
    approved: list[int]
    conflicts: list[CandidateConflictOut]
    missing: list[int]


class RejectRequest(BaseModel):
    ids: list[int]
