"""请求与响应模型。"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from backend.enums import ApplicableDirection, CoverTitleIssue, JobStatus, TermCategory, TermOrigin, TranslationDirection
from backend.models import Project, Term, TranslationJob
from backend.termbase import Conflict, GlobalRelation, TermDraft, is_pending
from backend.translation import stage_label


class TermIn(BaseModel):
    zh: str = Field(max_length=500)
    # 全局术语的英文可以暂时为空（待补英文），见 termbase.check_pending_en
    en: str = Field(default="", max_length=500)
    applicable_direction: ApplicableDirection = ApplicableDirection.both
    note: str | None = Field(default=None, max_length=1000)
    category: TermCategory = TermCategory.other

    @field_validator("zh")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value

    @field_validator("en")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    def to_draft(self, ref: int | None = None) -> TermDraft:
        return TermDraft(
            zh=self.zh,
            en=self.en,
            applicable_direction=self.applicable_direction,
            ref=ref,
            note=self.note,
            category=self.category,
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
    # 英文为空的全局术语：在补上英文之前不参与翻译
    pending_en: bool = False
    category: TermCategory
    category_label: str
    # 同一术语库里原文相同的其他记录（不同分类）译法和它不一样（ADR 0005）
    inconsistent: bool = False
    updated_at: datetime
    # 只对项目术语有意义：来源、写入它的翻译任务，以及和全局术语库的关系
    origin: TermOrigin
    origin_label: str
    source_job_id: int | None
    source_filename: str | None = None
    same_as_global: GlobalTermRef | None = None
    overrides_global: list[GlobalTermRef] = []

    @classmethod
    def from_term(
        cls,
        term: Term,
        relation: GlobalRelation | None = None,
        source_filename: str | None = None,
        inconsistent: bool = False,
    ) -> "TermOut":
        direction = ApplicableDirection(term.applicable_direction)
        category = TermCategory(term.category or TermCategory.other.value)
        origin = TermOrigin(term.origin or TermOrigin.manual.value)
        return cls(
            id=term.id,
            zh=term.zh,
            en=term.en,
            applicable_direction=direction,
            applicable_direction_label=direction.label,
            note=term.note,
            pending_en=is_pending(term),
            category=category,
            category_label=category.label,
            inconsistent=inconsistent,
            updated_at=term.updated_at,
            origin=origin,
            origin_label=origin.label,
            source_job_id=term.source_job_id,
            source_filename=source_filename,
            same_as_global=(
                GlobalTermRef.from_term(relation.same_as_global)
                if relation and relation.same_as_global else None
            ),
            overrides_global=[GlobalTermRef.from_term(t) for t in relation.overridden] if relation else [],
        )


class ProjectIn(BaseModel):
    code: str = Field(max_length=100)
    # 研究名称（ADR 0006），都可以不填
    name_zh: str | None = Field(default=None, max_length=500)
    name_en: str | None = Field(default=None, max_length=500)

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
    name_zh: str | None
    name_en: str | None
    job_count: int
    # 排队中和运行中的翻译任务数
    active_job_count: int
    term_count: int
    created_at: datetime

    @classmethod
    def from_project(cls, project: Project, job_count: int, active_job_count: int, term_count: int) -> "ProjectOut":
        return cls(
            id=project.id,
            code=project.code,
            name_zh=project.name_zh,
            name_en=project.name_en,
            job_count=job_count,
            active_job_count=active_job_count,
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
    # 按术语翻译的任务成功后有术语清单（ADR 0007）
    has_term_list: bool = False
    # 翻译成功、但封面标题没有按研究名称翻译时的提示（ADR 0006）
    cover_title_notice: str | None = None

    @classmethod
    def from_job(cls, job: TranslationJob, queue_position: int | None) -> "JobOut":
        direction = TranslationDirection(job.direction)
        status = JobStatus(job.status)
        notice = None
        if status is JobStatus.succeeded and job.cover_title_issue:
            notice = CoverTitleIssue(job.cover_title_issue).notice(direction)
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
            has_term_list=job.term_list_path is not None,
            cover_title_notice=notice,
        )


class DeleteTermsRequest(BaseModel):
    ids: list[int]


class DeleteAllTermsRequest(BaseModel):
    """删除项目术语库里符合筛选条件的全部术语。筛选条件和列表接口相同，取列表当前生效的那些。"""

    q: str | None = None
    applicable_direction: ApplicableDirection | None = None
    origin: TermOrigin | None = None
    category: TermCategory | None = None
    # 确认框里显示的条数；和删除时符合条件的条数不同就不删
    expected_count: int = Field(ge=0)
    # 用户输入的本项目方案编号
    confirm_code: str = Field(max_length=100)
