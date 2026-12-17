"""请求与响应模型。"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from backend.enums import ApplicableDirection, JobStatus, TranslationDirection
from backend.models import Project, Term, TranslationJob
from backend.termbase import Conflict, GlobalRelation, TermDraft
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


class GlobalTermRef(BaseModel):
    """全局术语库中的一条术语。"""

    id: int
    zh: str
    en: str
    applicable_direction_label: str

    @classmethod
    def from_term(cls, term: Term) -> "GlobalTermRef":
        return cls(
            id=term.id,
            zh=term.zh,
            en=term.en,
            applicable_direction_label=ApplicableDirection(term.applicable_direction).label,
        )


class TermOut(BaseModel):
    id: int
    zh: str
    en: str
    applicable_direction: ApplicableDirection
    applicable_direction_label: str
    note: str | None
    updated_at: datetime
    # 只对项目术语有值：与之完全相同的全局术语，以及被它覆盖的全局术语
    same_as_global: GlobalTermRef | None = None
    overrides_global: list[GlobalTermRef] = []

    @classmethod
    def from_term(cls, term: Term, relation: GlobalRelation | None = None) -> "TermOut":
        direction = ApplicableDirection(term.applicable_direction)
        return cls(
            id=term.id,
            zh=term.zh,
            en=term.en,
            applicable_direction=direction,
            applicable_direction_label=direction.label,
            note=term.note,
            updated_at=term.updated_at,
            same_as_global=(
                GlobalTermRef.from_term(relation.same_as_global)
                if relation and relation.same_as_global else None
            ),
            overrides_global=[GlobalTermRef.from_term(t) for t in relation.overridden] if relation else [],
        )


class ProjectIn(BaseModel):
    code: str = Field(max_length=100)
    name: str | None = Field(default=None, max_length=255)

    @field_validator("code")
    @classmethod
    def _code_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("方案编号不能为空")
        return value


class ProjectOut(BaseModel):
    id: int
    code: str
    name: str | None
    job_count: int
    term_count: int
    created_at: datetime

    @classmethod
    def from_project(cls, project: Project, job_count: int, term_count: int) -> "ProjectOut":
        return cls(
            id=project.id,
            code=project.code,
            name=project.name,
            job_count=job_count,
            term_count=term_count,
            created_at=project.created_at,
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
    # True：不是原文冲突，而是全局术语库已有完全相同的术语（conflict_with 为那条全局术语）
    same_as_global: bool = False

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
            same_as_global=conflict.same_as_global,
        )


class Page[T](BaseModel):
    items: list[T]
    total: int


class JobOut(BaseModel):
    id: int
    project_id: int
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
            project_id=job.project_id,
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
