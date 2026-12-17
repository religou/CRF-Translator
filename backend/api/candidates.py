"""候选术语接口（按项目）：待审核列表、通过（含修改后通过，进入项目术语库）、驳回，以及 Excel 导出与线下审核导入。"""

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from backend import candidates, excel, termbase
from backend.api.terms import XLSX_MEDIA_TYPE, existing_project_id
from backend.db import get_session
from backend.schemas import ApproveRequest, ApproveResult, CandidateOut, ConflictOut, Page, RejectRequest

router = APIRouter(prefix="/api/projects/{project_id}/candidates", tags=["候选术语"])


@router.get("", response_model=Page[CandidateOut])
def list_candidates(
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    project_id: int = Depends(existing_project_id),
    session: Session = Depends(get_session),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    rows, total = candidates.list_candidates(session, project_id, q, page, page_size)
    return Page[CandidateOut](
        items=[
            CandidateOut(
                id=c.id,
                zh=c.zh,
                en=c.en,
                source_job_id=c.source_job_id,
                source_filename=filename,
                created_at=c.created_at,
            )
            for c, filename in rows
        ],
        total=total,
    )


@router.post("/approve", response_model=ApproveResult)
def approve(
    body: ApproveRequest, project_id: int = Depends(existing_project_id), session: Session = Depends(get_session)
):
    return candidates.approve(session, project_id, body.items)


@router.post("/reject")
def reject(
    body: RejectRequest, project_id: int = Depends(existing_project_id), session: Session = Depends(get_session)
):
    return {"rejected": candidates.reject(session, project_id, body.ids)}


@router.get("/export")
def export_candidates(
    q: str | None = None, project_id: int = Depends(existing_project_id), session: Session = Depends(get_session)
):
    data = excel.export_candidates(candidates.all_candidates(session, project_id, q))
    disposition = f"attachment; filename=\"candidates.xlsx\"; filename*=UTF-8''{quote('候选术语.xlsx')}"
    return Response(content=data, media_type=XLSX_MEDIA_TYPE, headers={"Content-Disposition": disposition})


def _invalid_rows_http(invalid_rows: list[excel.InvalidRow]) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={
            "message": "导入文件有无效行，已整批拒绝",
            "invalid_rows": [{"row": r.row, "reason": r.reason} for r in invalid_rows],
        },
    )


@router.post("/import")
def import_review(
    file: UploadFile, project_id: int = Depends(existing_project_id), session: Session = Depends(get_session)
):
    """导入线下审核结果：整批处理，任何无效行或唯一性冲突都不做任何修改。"""
    try:
        rows, invalid_rows = excel.parse_candidate_review(file.file.read())
    except excel.ExcelReadError as exc:
        raise HTTPException(status_code=422, detail="无法读取 Excel 文件") from exc
    if invalid_rows:
        raise _invalid_rows_http(invalid_rows)
    try:
        result = candidates.apply_review(session, project_id, rows)
    except candidates.ReviewInvalidError as exc:
        raise _invalid_rows_http(exc.invalid_rows) from exc
    except termbase.TermConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "导入文件存在唯一性冲突，已整批拒绝",
                "conflicts": [ConflictOut.from_conflict(c, row=c.ref).model_dump() for c in exc.conflicts],
            },
        ) from exc
    return {"approved": result.approved, "rejected": result.rejected, "updated": result.updated}
