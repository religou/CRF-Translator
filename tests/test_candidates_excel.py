"""候选术语 Excel 导出与线下审核导入。"""

from io import BytesIO

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from backend import termbase
from backend.enums import ApplicableDirection
from backend.excel import CANDIDATE_HEADERS
from backend.models import CandidateTerm, Term, TranslationJob, utcnow
from backend.termbase import TermDraft
from helpers import ensure_project

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def add_candidate(session, zh, en, job_id=None) -> int:
    candidate = CandidateTerm(
        project_id=ensure_project(session),
        zh=zh,
        en=en,
        zh_key=termbase.normalize_key(zh),
        en_key=termbase.normalize_key(en),
        source_job_id=job_id,
        created_at=utcnow(),
    )
    session.add(candidate)
    session.commit()
    return candidate.id


def add_job(session, filename="crf.pdf") -> int:
    job = TranslationJob(
        project_id=ensure_project(session),
        filename=filename,
        direction="en2zh",
        translate_table_text=True,
        auto_extract_terms=True,
        status="succeeded",
        progress=100,
        created_at=utcnow(),
    )
    session.add(job)
    session.commit()
    return job.id


def make_xlsx(rows, headers=CANDIDATE_HEADERS):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_rows(content):
    ws = load_workbook(BytesIO(content)).active
    return [list(r) for r in ws.iter_rows(values_only=True)]


def upload(client, data):
    return client.post("/api/projects/1/candidates/import", files={"file": ("候选术语.xlsx", data, XLSX)})


def candidates_in_db(session):
    session.expire_all()
    return [(c.id, c.zh, c.en) for c in session.scalars(select(CandidateTerm).order_by(CandidateTerm.id))]


def terms_in_db(session):
    session.expire_all()
    return {(t.zh, t.en, t.applicable_direction, t.note) for t in session.scalars(select(Term))}


def test_export_all_and_by_search(client, session):
    job_id = add_job(session, "样例 CRF.pdf")
    a = add_candidate(session, "受试者", "Subject", job_id)
    b = add_candidate(session, "访视", "Visit")

    resp = client.get("/api/projects/1/candidates/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == XLSX
    assert "filename*=UTF-8''%E5%80%99%E9%80%89%E6%9C%AF%E8%AF%AD.xlsx" in resp.headers["content-disposition"]
    assert read_rows(resp.content) == [
        CANDIDATE_HEADERS,
        [a, "受试者", "Subject", "双向", None, "样例 CRF.pdf", None],
        [b, "访视", "Visit", "双向", None, None, None],
    ]

    rows = read_rows(client.get("/api/projects/1/candidates/export", params={"q": "visit"}).content)
    assert rows[1:] == [[b, "访视", "Visit", "双向", None, None, None]]


def test_export_then_import_roundtrip(client, session):
    """导出的文件原样导入：没有审核结果，什么都不改变。"""
    add_candidate(session, "受试者", "Subject")
    before = candidates_in_db(session)
    resp = upload(client, client.get("/api/projects/1/candidates/export").content)
    assert resp.status_code == 200
    assert resp.json() == {"approved": 0, "rejected": 0, "updated": 0}
    assert candidates_in_db(session) == before


def test_import_applies_decisions(client, session):
    approve_id = add_candidate(session, "不良事件", "Adverse Event")
    reject_id = add_candidate(session, "草稿", "Draft")
    keep_id = add_candidate(session, "访视", "Visit")
    untouched_id = add_candidate(session, "单位", "Unit")  # 不在文件中，保持原样

    data = make_xlsx(
        [
            [approve_id, "不良事件", "AE", "仅英译中", "缩写", None, "通过"],
            [reject_id, "草稿", "Draft", "双向", None, None, "驳回"],
            [keep_id, "访视期", "Visit", "双向", "备注不保存", None, None],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 200, resp.json()
    assert resp.json() == {"approved": 1, "rejected": 1, "updated": 1}
    assert terms_in_db(session) == {("不良事件", "AE", "en2zh", "缩写")}
    assert candidates_in_db(session) == [(keep_id, "访视期", "Visit"), (untouched_id, "单位", "Unit")]


def test_invalid_rows_reject_whole_batch(client, session):
    a = add_candidate(session, "受试者", "Subject")
    b = add_candidate(session, "访视", "Visit")
    data = make_xlsx(
        [
            [a, "受试者", "Subject", "双向", None, None, "通过"],
            [b, "", "Visit", "单向", None, None, "同意"],
            [a, "受试者", "Subject", "双向", None, None, None],
            ["abc", "单位", "Unit", None, None, None, None],
            [None, None, None, None, None, None, None],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["message"] == "导入文件有无效行，已整批拒绝"
    assert detail["invalid_rows"] == [
        {"row": 3, "reason": "中文为空；适用方向无效：单向；审核结果无效：同意（只能填“通过”“驳回”或留空）"},
        {"row": 4, "reason": f"编号 {a} 与第 2 行重复"},
        {"row": 5, "reason": "编号为空或无效"},
    ]
    assert terms_in_db(session) == set()
    assert len(candidates_in_db(session)) == 2


def test_missing_candidate_rejects_whole_batch(client, session):
    a = add_candidate(session, "受试者", "Subject")
    data = make_xlsx(
        [
            [a, "受试者", "Subject", "双向", None, None, "通过"],
            [9999, "访视", "Visit", "双向", None, None, "驳回"],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 422
    assert resp.json()["detail"]["invalid_rows"] == [
        {"row": 3, "reason": "编号 9999 的候选术语不存在（可能已被审核或驳回）"}
    ]
    assert terms_in_db(session) == set()
    assert candidates_in_db(session) == [(a, "受试者", "Subject")]


def test_conflicts_reject_whole_batch(client, session):
    termbase.create_term(session, ensure_project(session), TermDraft(zh="不良事件", en="Adverse Event", applicable_direction=ApplicableDirection.both))
    a = add_candidate(session, "不良事件", "adverse  event")  # 与项目术语库冲突（大小写、空白差异）
    b = add_candidate(session, "访视", "Visit")
    c = add_candidate(session, "访视", "Visits")  # 与同批的 b 在中译英方向冲突
    d = add_candidate(session, "草稿", "Draft")
    data = make_xlsx(
        [
            [a, "不良事件", "adverse  event", "仅英译中", None, None, "通过"],
            [b, "访视", "Visit", "双向", None, None, "通过"],
            [c, "访视", "Visits", "双向", None, None, "通过"],
            [d, "草稿", "Draft", "双向", None, None, "驳回"],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "导入文件存在唯一性冲突，已整批拒绝"
    conflicts = [(x["row"], x["direction"], x["conflict_with"]["row"], x["conflict_with"]["term_id"]) for x in detail["conflicts"]]
    assert (2, "en2zh", None, 1) in conflicts
    assert (4, "zh2en", 3, None) in conflicts
    assert terms_in_db(session) == {("不良事件", "Adverse Event", "both", None)}
    assert len(candidates_in_db(session)) == 4


def test_unreadable_file(client):
    resp = upload(client, b"not an xlsx")
    assert resp.status_code == 422
    assert resp.json()["detail"] == "无法读取 Excel 文件"
