"""候选术语接口：待审核列表、通过（含修改后通过）、驳回。"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import candidates
from app.db import get_session
from app.schemas import ApproveRequest, ApproveResult, CandidateOut, Page, RejectRequest

router = APIRouter(prefix="/api/candidates", tags=["候选术语"])


@router.get("", response_model=Page[CandidateOut])
def list_candidates(
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    session: Session = Depends(get_session),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    rows, total = candidates.list_candidates(session, q, page, page_size)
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
def approve(body: ApproveRequest, session: Session = Depends(get_session)):
    return candidates.approve(session, body.items)


@router.post("/reject")
def reject(body: RejectRequest, session: Session = Depends(get_session)):
    return {"rejected": candidates.reject(session, body.ids)}
