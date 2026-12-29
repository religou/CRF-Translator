"""翻译任务接口：在项目里上传和列出任务；按任务 id 查看详情、取消、下载双语对照 PDF、纯译文 PDF 与术语快照
（术语快照只给系统管理员下载）。"""

from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend import jobs, term_list
from backend.api.terms import existing_project_id, xlsx_response
from backend.auth import require_admin
from backend.db import get_session
from backend.enums import JobStatus, TranslationDirection
from backend.schemas import JobOut, Page

router = APIRouter(prefix="/api/jobs", tags=["翻译任务"])
project_router = APIRouter(prefix="/api/projects/{project_id}/jobs", tags=["翻译任务"])


def _job_out(session: Session, job) -> JobOut:
    return JobOut.from_job(job, jobs.queue_position(session, job))


@project_router.post("", response_model=JobOut, status_code=201)
def create_job(
    request: Request,
    file: UploadFile,
    project_id: int = Depends(existing_project_id),
    direction: TranslationDirection = Form(),
    translate_table_text: bool = Form(True),
    session: Session = Depends(get_session),
):
    job = jobs.create_job_from_upload(
        session,
        request.app.state.settings,
        project_id,
        file,
        direction,
        translate_table_text,
    )
    request.app.state.runner.notify()
    return _job_out(session, job)


@project_router.get("", response_model=Page[JobOut])
def list_jobs(
    project_id: int = Depends(existing_project_id),
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    session: Session = Depends(get_session),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    items, total = jobs.list_jobs(session, project_id, q, page, page_size)
    return Page[JobOut](items=[JobOut.from_job(job, pos) for job, pos in items], total=total)


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: int, session: Session = Depends(get_session)):
    return _job_out(session, jobs.get_job_or_404(session, job_id))


@router.post("/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: int, request: Request, session: Session = Depends(get_session)):
    job = jobs.cancel_job(session, request.app.state.runner, job_id)
    return _job_out(session, job)


def _download_pdf(request: Request, job, relative_path: str | None, label: str) -> FileResponse:
    if job.files_purged_at is not None:
        raise HTTPException(status_code=410, detail="文件已超过保留期限被清理")
    path = request.app.state.settings.data_dir / (relative_path or "")
    if job.status != JobStatus.succeeded.value or not relative_path or not path.is_file():
        raise HTTPException(status_code=404, detail=f"{label} PDF 尚未生成")
    return FileResponse(
        path, media_type="application/pdf", filename=f"{Path(job.filename).stem}-{label}.pdf"
    )


@router.get("/{job_id}/dual")
def download_dual(job_id: int, request: Request, session: Session = Depends(get_session)):
    job = jobs.get_job_or_404(session, job_id)
    return _download_pdf(request, job, job.dual_pdf_path, "双语对照")


@router.get("/{job_id}/mono")
def download_mono(job_id: int, request: Request, session: Session = Depends(get_session)):
    job = jobs.get_job_or_404(session, job_id)
    return _download_pdf(request, job, job.mono_pdf_path, "纯译文")


@router.get("/{job_id}/snapshot", dependencies=[Depends(require_admin)])
def download_snapshot(job_id: int, request: Request, session: Session = Depends(get_session)):
    """术语快照包含全局术语库的内容，只给系统管理员下载（ADR 0008）。"""
    job = jobs.get_job_or_404(session, job_id)
    path = request.app.state.settings.data_dir / (job.snapshot_path or "")
    if not job.snapshot_path or not path.is_file():
        raise HTTPException(status_code=404, detail="翻译任务尚未开始，暂无术语快照")
    return FileResponse(
        path, media_type="text/csv", filename=f"{Path(job.filename).stem}-术语快照.csv"
    )


@router.get("/{job_id}/term-list")
def download_term_list(job_id: int, request: Request, session: Session = Depends(get_session)):
    """术语清单（ADR 0007）：每一项用的译法和出处，下载为 Excel。"""
    job = jobs.get_job_or_404(session, job_id)
    path = request.app.state.settings.data_dir / (job.term_list_path or "")
    if not job.term_list_path or not path.is_file():
        raise HTTPException(status_code=404, detail="这个翻译任务没有术语清单")
    return xlsx_response(term_list.to_xlsx(path), f"{Path(job.filename).stem}-术语清单.xlsx")
