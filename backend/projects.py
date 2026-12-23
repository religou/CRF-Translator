"""项目：一个临床研究，以方案编号标识。方案编号全系统唯一（不区分大小写），只能删除没有翻译任务的项目。"""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.enums import JobStatus
from backend.models import Project, Term, TranslationJob, utcnow

ACTIVE_STATUSES = (JobStatus.queued.value, JobStatus.running.value)


class ProjectNotFoundError(Exception):
    pass


class ProjectCodeTakenError(Exception):
    def __init__(self, other: Project):
        super().__init__("方案编号已被其他项目使用")
        self.other = other


class ProjectNotEmptyError(Exception):
    pass


def code_key(code: str) -> str:
    return code.strip().lower()


def get_project(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise ProjectNotFoundError(project_id)
    return project


def _check_code(session: Session, code: str, exclude_id: int | None) -> None:
    stmt = select(Project).where(Project.code_key == code_key(code))
    if exclude_id is not None:
        stmt = stmt.where(Project.id != exclude_id)
    other = session.scalar(stmt)
    if other is not None:
        raise ProjectCodeTakenError(other)


def _apply(project: Project, code: str, name_zh: str | None, name_en: str | None) -> None:
    project.code = code.strip()
    project.code_key = code_key(code)
    project.name_zh = (name_zh or "").strip() or None
    project.name_en = (name_en or "").strip() or None
    project.updated_at = utcnow()


def create_project(session: Session, code: str, name_zh: str | None, name_en: str | None) -> Project:
    _check_code(session, code, None)
    project = Project(created_at=utcnow())
    _apply(project, code, name_zh, name_en)
    session.add(project)
    session.commit()
    return project


def update_project(
    session: Session, project_id: int, code: str, name_zh: str | None, name_en: str | None
) -> Project:
    project = get_project(session, project_id)
    _check_code(session, code, project_id)
    _apply(project, code, name_zh, name_en)
    session.commit()
    return project


def job_count(session: Session, project_id: int) -> int:
    return session.scalar(
        select(func.count()).select_from(TranslationJob).where(TranslationJob.project_id == project_id)
    ) or 0


def active_job_count(session: Session, project_id: int) -> int:
    """排队中和运行中的翻译任务数。"""
    return session.scalar(
        select(func.count()).select_from(TranslationJob)
        .where(TranslationJob.project_id == project_id, TranslationJob.status.in_(ACTIVE_STATUSES))
    ) or 0


def delete_project(session: Session, project_id: int) -> None:
    """删除没有翻译任务的项目，它的项目术语库一起删除。"""
    project = get_project(session, project_id)
    if job_count(session, project_id):
        raise ProjectNotEmptyError(project_id)
    # 不依赖数据库的级联删除（SQLite 默认不开外键约束）
    session.query(Term).filter(Term.project_id == project_id).delete()
    session.delete(project)
    session.commit()


def list_projects(
    session: Session, q: str | None = None, page: int = 1, page_size: int = 20
) -> tuple[list[tuple[Project, int, int, int]], int]:
    """返回 ([(项目, 翻译任务数, 未结束的翻译任务数, 项目术语数)], 总数)，按创建时间倒序。"""
    conditions = []
    if q and q.strip():
        q = q.strip()
        conditions.append(or_(
            Project.code.contains(q, autoescape=True),
            Project.name_zh.contains(q, autoescape=True),
            Project.name_en.contains(q, autoescape=True),
        ))
    total = session.scalar(select(func.count()).select_from(Project).where(*conditions)) or 0
    jobs = (
        select(func.count()).select_from(TranslationJob)
        .where(TranslationJob.project_id == Project.id).scalar_subquery()
    )
    active = (
        select(func.count()).select_from(TranslationJob)
        .where(TranslationJob.project_id == Project.id, TranslationJob.status.in_(ACTIVE_STATUSES))
        .scalar_subquery()
    )
    terms = select(func.count()).select_from(Term).where(Term.project_id == Project.id).scalar_subquery()
    stmt = (
        select(Project, jobs, active, terms)
        .where(*conditions)
        .order_by(Project.created_at.desc(), Project.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [(p, j or 0, a or 0, t or 0) for p, j, a, t in session.execute(stmt)], total
