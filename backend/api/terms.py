"""全局术语库与项目术语库接口：增删改查、批量删除、Excel 模板、导出与导入；项目术语还能移到全局术语库，
或按筛选条件删除全部。

两个术语库的接口相同，由 build_router 生成：全局术语库在 /api/terms，
项目术语库在 /api/projects/{project_id}/terms。

全局术语库只有查看不限身份；改动、导出、下载模板和移到全局术语库只有系统管理员能做，改动写日志（ADR 0008）。
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import excel, projects, termbase
from backend.auth import require_admin
from backend.db import get_session
from backend.enums import ApplicableDirection, TermCategory, TermOrigin
from backend.models import Term, TranslationJob
from backend.schemas import ConflictOut, DeleteAllTermsRequest, DeleteTermsRequest, Page, TermIn, TermOut

logger = logging.getLogger(__name__)

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx_response(data: bytes, filename: str) -> Response:
    disposition = f"attachment; filename=\"termbase.xlsx\"; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": disposition},
    )


def conflict_http(message: str, conflicts: list[ConflictOut]) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"message": message, "conflicts": [c.model_dump() for c in conflicts]},
    )


def existing_project_id(project_id: int, session: Session = Depends(get_session)) -> int:
    """路径中的 project_id，项目不存在时 404。"""
    try:
        projects.get_project(session, project_id)
    except projects.ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="项目不存在") from exc
    return project_id


def _global_termbase() -> None:
    return None


def _anyone() -> None:
    """项目术语库所有人都能操作，没有操作人。"""
    return None


def _describe(term) -> str:
    """日志里的术语内容。term 是 Term 或 TermDraft。"""
    direction = getattr(term.applicable_direction, "value", term.applicable_direction)
    category = getattr(term.category, "value", term.category)
    text = f"中文={term.zh!r} 英文={term.en!r} 适用方向={direction} 分类={category}"
    term_id = getattr(term, "id", None)
    return text if term_id is None else f"id={term_id} {text}"


def _log_global_change(operator: str, action: str, contents: list[str]) -> None:
    """全局术语库对所有项目生效，每次改动记下操作人和内容。"""
    for content in contents:
        logger.info("全局术语库%s：操作人=%s %s", action, operator or "未校验身份", content)


def _global_contents(session: Session, ids: list[int]) -> list[str]:
    """改动或删除之前的全局术语内容，用于写日志。"""
    terms = session.scalars(select(Term).where(termbase.in_termbase(None), Term.id.in_(ids)).order_by(Term.id))
    contents = [_describe(term) for term in terms]
    # 结束这次读取的事务：否则 MySQL（可重复读）会让随后加锁做的唯一性校验看不到别人刚写入的术语
    session.rollback()
    return contents


def build_router(prefix: str, scope, label: str, tag: str, guard=_anyone) -> APIRouter:
    """scope 是解析术语库的依赖：返回 None 表示全局术语库，返回项目 id 表示该项目的项目术语库。

    guard 是限制谁能改动和导出这个术语库的依赖：返回操作人邮箱；返回 None 表示不限制，也不记操作日志。
    """
    router = APIRouter(prefix=prefix, tags=[tag])

    def outs(session: Session, project_id: int | None, terms: list) -> list[TermOut]:
        inconsistent = termbase.inconsistent_ids(session, project_id, terms)
        if project_id is None:
            return [TermOut.from_term(t, inconsistent=t.id in inconsistent) for t in terms]
        relations = termbase.global_relations(session, terms)
        job_ids = {t.source_job_id for t in terms if t.source_job_id is not None}
        rows = (
            session.execute(select(TranslationJob.id, TranslationJob.filename).where(TranslationJob.id.in_(job_ids)))
            if job_ids else []
        )
        filenames = {job_id: filename for job_id, filename in rows}
        return [
            TermOut.from_term(t, relations.get(t.id), filenames.get(t.source_job_id), t.id in inconsistent)
            for t in terms
        ]

    def out(session: Session, project_id: int | None, term) -> TermOut:
        return outs(session, project_id, [term])[0]

    @router.get("", response_model=Page[TermOut])
    def list_terms(
        q: str | None = None,
        applicable_direction: ApplicableDirection | None = None,
        origin: TermOrigin | None = None,
        category: TermCategory | None = None,
        pending_en: bool | None = None,
        sort: termbase.TermSort | None = None,
        order: termbase.SortOrder | None = None,
        page: int = 1,
        page_size: int = 20,
        project_id: int | None = Depends(scope),
        session: Session = Depends(get_session),
    ):
        page = max(page, 1)
        page_size = min(max(page_size, 1), 200)
        terms, total = termbase.list_terms(
            session, project_id, q, applicable_direction, page, page_size, origin=origin, category=category,
            pending_en=pending_en, sort=sort, order=order,
        )
        return Page[TermOut](items=outs(session, project_id, terms), total=total)

    @router.post("", response_model=TermOut, status_code=201)
    def create_term(
        body: TermIn,
        project_id: int | None = Depends(scope),
        operator: str | None = Depends(guard),
        session: Session = Depends(get_session),
    ):
        try:
            term = termbase.create_term(session, project_id, body.to_draft())
        except termbase.TermInvalidError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except termbase.TermConflictError as exc:
            raise conflict_http(
                f"与{label}中已有术语冲突", [ConflictOut.from_conflict(c) for c in exc.conflicts]
            ) from exc
        if operator is not None:
            _log_global_change(operator, "新增", [_describe(term)])
        return out(session, project_id, term)

    @router.get("/template", dependencies=[Depends(guard)])
    def download_template(project_id: int | None = Depends(scope)):
        return xlsx_response(excel.build_template(), f"{label}导入模板.xlsx")

    @router.get("/export", dependencies=[Depends(guard)])
    def export_terms(project_id: int | None = Depends(scope), session: Session = Depends(get_session)):
        data = excel.export_terms(termbase.all_terms(session, project_id), with_origin=project_id is not None)
        return xlsx_response(data, f"{label}.xlsx")

    @router.post("/delete")
    def delete_terms(
        body: DeleteTermsRequest,
        project_id: int | None = Depends(scope),
        operator: str | None = Depends(guard),
        session: Session = Depends(get_session),
    ):
        contents = [] if operator is None else _global_contents(session, body.ids)
        deleted = termbase.delete_terms(session, project_id, body.ids)
        if operator is not None:
            _log_global_change(operator, "删除", contents)
        return {"deleted": deleted}

    @router.post("/import")
    def import_terms(
        file: UploadFile,
        project_id: int | None = Depends(scope),
        operator: str | None = Depends(guard),
        session: Session = Depends(get_session),
    ):
        try:
            drafts, invalid_rows = excel.parse_import(file.file.read(), allow_empty_en=project_id is None)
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
            imported = termbase.bulk_insert(session, project_id, drafts)
        except termbase.TermConflictError as exc:
            raise conflict_http(
                "导入文件存在唯一性冲突，已整批拒绝",
                [ConflictOut.from_conflict(c, row=c.ref) for c in exc.conflicts],
            ) from exc
        if operator is not None:
            _log_global_change(operator, f"导入 {file.filename!r}", [_describe(draft) for draft in drafts])
        return {"imported": imported}

    @router.put("/{term_id}", response_model=TermOut)
    def update_term(
        term_id: int,
        body: TermIn,
        project_id: int | None = Depends(scope),
        operator: str | None = Depends(guard),
        session: Session = Depends(get_session),
    ):
        before = [] if operator is None else _global_contents(session, [term_id])
        try:
            term = termbase.update_term(session, project_id, term_id, body.to_draft(ref=term_id))
        except termbase.TermNotFoundError as exc:
            raise HTTPException(status_code=404, detail="术语不存在") from exc
        except termbase.TermInvalidError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except termbase.TermConflictError as exc:
            raise conflict_http(
                f"与{label}中已有术语冲突",
                [ConflictOut.from_conflict(c, term_id=term_id) for c in exc.conflicts],
            ) from exc
        if operator is not None:
            _log_global_change(operator, "修改", [f"修改前 {before[0]}；修改后 {_describe(term)}"])
        return out(session, project_id, term)

    @router.delete("/{term_id}", status_code=204)
    def delete_term(
        term_id: int,
        project_id: int | None = Depends(scope),
        operator: str | None = Depends(guard),
        session: Session = Depends(get_session),
    ):
        contents = [] if operator is None else _global_contents(session, [term_id])
        try:
            termbase.delete_term(session, project_id, term_id)
        except termbase.TermNotFoundError as exc:
            raise HTTPException(status_code=404, detail="术语不存在") from exc
        if operator is not None:
            _log_global_change(operator, "删除", contents)
        return Response(status_code=204)

    return router


router = build_router("/api/terms", _global_termbase, "全局术语库", "全局术语库", guard=require_admin)
project_router = build_router(
    "/api/projects/{project_id}/terms", existing_project_id, "项目术语库", "项目术语库"
)


@project_router.post("/delete-all")
def delete_all_terms(
    body: DeleteAllTermsRequest,
    project_id: int = Depends(existing_project_id),
    session: Session = Depends(get_session),
):
    """删除项目术语库里符合筛选条件的全部术语（不限当前页）。要输入本项目方案编号，条数和确认时看到的一致才删。"""
    project = projects.get_project(session, project_id)
    if projects.code_key(body.confirm_code) != project.code_key:
        raise HTTPException(status_code=422, detail="方案编号不正确，未删除")
    term_filter = termbase.TermFilter(body.q, body.applicable_direction, body.origin, body.category)
    try:
        deleted = termbase.delete_matching(session, project_id, term_filter, body.expected_count)
    except termbase.TermbaseChangedError as exc:
        raise HTTPException(status_code=409, detail="术语库已有变化，请刷新后重试") from exc
    logger.info("项目 %s 按条件删除项目术语 %s 条，筛选条件：%s", project.code, deleted, term_filter)
    return {"deleted": deleted}


@project_router.post("/{term_id}/move-to-global", response_model=list[TermOut])
def move_to_global(
    term_id: int,
    operator: str = Depends(require_admin),
    project_id: int = Depends(existing_project_id),
    session: Session = Depends(get_session),
):
    try:
        moved = termbase.move_to_global(session, project_id, term_id)
    except termbase.TermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="术语不存在") from exc
    except termbase.TermConflictError as exc:
        raise conflict_http(
            "全局术语库已有相同原文的术语，未移动",
            [ConflictOut.from_conflict(c, term_id=term_id) for c in exc.conflicts],
        ) from exc
    _log_global_change(operator, f"从项目 {project_id} 移入", [_describe(term) for term in moved])
    return [TermOut.from_term(t) for t in moved]
