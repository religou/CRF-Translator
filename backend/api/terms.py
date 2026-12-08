"""术语库接口：增删改查、Excel 模板、导出与导入。"""

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from backend import excel, termbase
from backend.db import get_session
from backend.enums import ApplicableDirection
from backend.schemas import ConflictOut, Page, TermIn, TermOut

router = APIRouter(prefix="/api/terms", tags=["术语库"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx_response(data: bytes, filename: str) -> Response:
    disposition = f"attachment; filename=\"termbase.xlsx\"; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": disposition},
    )


def _conflict_http(
    message: str, conflicts: list[ConflictOut]
) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"message": message, "conflicts": [c.model_dump() for c in conflicts]},
    )


@router.get("", response_model=Page[TermOut])
def list_terms(
    q: str | None = None,
    applicable_direction: ApplicableDirection | None = None,
    page: int = 1,
    page_size: int = 20,
    session: Session = Depends(get_session),
):
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    terms, total = termbase.list_terms(session, q, applicable_direction, page, page_size)
    return Page[TermOut](items=[TermOut.from_term(t) for t in terms], total=total)


@router.post("", response_model=TermOut, status_code=201)
def create_term(body: TermIn, session: Session = Depends(get_session)):
    try:
        term = termbase.create_term(session, body.to_draft())
    except termbase.TermConflictError as exc:
        raise _conflict_http(
            "与术语库中已有术语冲突", [ConflictOut.from_conflict(c) for c in exc.conflicts]
        ) from exc
    return TermOut.from_term(term)


@router.get("/template")
def download_template():
    return _xlsx_response(excel.build_template(), "术语库导入模板.xlsx")


@router.get("/export")
def export_terms(session: Session = Depends(get_session)):
    return _xlsx_response(excel.export_terms(termbase.all_terms(session)), "术语库.xlsx")


@router.post("/import")
def import_terms(file: UploadFile, session: Session = Depends(get_session)):
    try:
        drafts, invalid_rows = excel.parse_import(file.file.read())
    except excel.ExcelReadError as exc:
        raise HTTPException(status_code=422, detail="无法读取 Excel 文件") from exc
    if invalid_rows:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "导入文件有无效行，已整批拒绝",
                "invalid_rows": [{"row": r.row, "reason": r.reason} for r in invalid_rows],
            },
        )
    try:
        imported = termbase.bulk_insert(session, drafts)
    except termbase.TermConflictError as exc:
        raise _conflict_http(
            "导入文件存在唯一性冲突，已整批拒绝",
            [ConflictOut.from_conflict(c, row=c.ref) for c in exc.conflicts],
        ) from exc
    return {"imported": imported}


@router.put("/{term_id}", response_model=TermOut)
def update_term(term_id: int, body: TermIn, session: Session = Depends(get_session)):
    try:
        term = termbase.update_term(session, term_id, body.to_draft(ref=term_id))
    except termbase.TermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="术语不存在") from exc
    except termbase.TermConflictError as exc:
        raise _conflict_http(
            "与术语库中已有术语冲突",
            [ConflictOut.from_conflict(c, term_id=term_id) for c in exc.conflicts],
        ) from exc
    return TermOut.from_term(term)


@router.delete("/{term_id}", status_code=204)
def delete_term(term_id: int, session: Session = Depends(get_session)):
    try:
        termbase.delete_term(session, term_id)
    except termbase.TermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="术语不存在") from exc
    return Response(status_code=204)
