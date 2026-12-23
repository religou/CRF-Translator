"""项目接口：列表、新建、详情、修改、删除（只能删除没有翻译任务的项目）。"""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend import projects
from backend.db import get_session
from backend.models import Term
from backend.schemas import Page, ProjectIn, ProjectOut

router = APIRouter(prefix="/api/projects", tags=["项目"])


def _out(session: Session, project) -> ProjectOut:
    terms = session.scalar(select(func.count()).select_from(Term).where(Term.project_id == project.id)) or 0
    return ProjectOut.from_project(
        project, projects.job_count(session, project.id), projects.active_job_count(session, project.id), terms
    )


def _get_or_404(session: Session, project_id: int):
    try:
        return projects.get_project(session, project_id)
    except projects.ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc


def _code_taken_http(exc: projects.ProjectCodeTakenError) -> HTTPException:
    return HTTPException(status_code=409, detail=f"方案编号已被项目 {exc.other.code} 使用")


@router.get("", response_model=Page[ProjectOut])
def list_projects(
    q: str | None = None, page: int = 1, page_size: int = 20, session: Session = Depends(get_session)
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    rows, total = projects.list_projects(session, q, page, page_size)
    return Page[ProjectOut](items=[ProjectOut.from_project(p, j, a, t) for p, j, a, t in rows], total=total)


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, session: Session = Depends(get_session)):
    try:
        project = projects.create_project(session, body.code, body.name_zh, body.name_en)
    except projects.ProjectCodeTakenError as exc:
        raise _code_taken_http(exc) from exc
    return _out(session, project)


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, session: Session = Depends(get_session)):
    return _out(session, _get_or_404(session, project_id))


@router.put("/{project_id}", response_model=ProjectOut)
def update_project(project_id: int, body: ProjectIn, session: Session = Depends(get_session)):
    _get_or_404(session, project_id)
    try:
        project = projects.update_project(session, project_id, body.code, body.name_zh, body.name_en)
    except projects.ProjectCodeTakenError as exc:
        raise _code_taken_http(exc) from exc
    return _out(session, project)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: int, session: Session = Depends(get_session)):
    _get_or_404(session, project_id)
    try:
        projects.delete_project(session, project_id)
    except projects.ProjectNotEmptyError as exc:
        raise HTTPException(status_code=409, detail="项目下已有翻译任务，不能删除") from exc
    return Response(status_code=204)
