"""项目、项目术语库，以及项目对候选术语和术语快照的影响。默认项目（id=1，SHR-TEST-001）由 conftest 创建。"""

import csv
from io import BytesIO

from openpyxl import Workbook
from sqlalchemy import select

from backend import termbase
from backend.candidates import import_auto_extracted
from backend.enums import ApplicableDirection
from backend.models import CandidateTerm, Term, TranslationJob, utcnow
from backend.termbase import TermDraft
from helpers import ensure_project

P1 = "/api/projects/1"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def add_job(session, project_id=1) -> TranslationJob:
    job = TranslationJob(
        project_id=project_id, filename="crf.pdf", direction="en2zh", translate_table_text=True,
        auto_extract_terms=True, status="succeeded", progress=100, created_at=utcnow(),
    )
    session.add(job)
    session.commit()
    return job


def add_candidate(session, zh, en, project_id=1) -> int:
    c = CandidateTerm(
        project_id=project_id, zh=zh, en=en, zh_key=termbase.normalize_key(zh),
        en_key=termbase.normalize_key(en), source_job_id=None, created_at=utcnow(),
    )
    session.add(c)
    session.commit()
    return c.id


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["中文", "英文", "适用方向", "备注"])
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- 项目 ----------

def test_create_list_update_project(client):
    resp = client.post("/api/projects", json={"code": " SHR-1316-301 ", "name": "一项 III 期研究"})
    assert resp.status_code == 201
    created = resp.json()
    assert (created["code"], created["name"], created["job_count"], created["term_count"]) == (
        "SHR-1316-301", "一项 III 期研究", 0, 0)

    # 方案编号不区分大小写，全系统唯一
    resp = client.post("/api/projects", json={"code": "shr-1316-301"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == "方案编号已被项目 SHR-1316-301 使用"
    assert client.post("/api/projects", json={"code": "  "}).status_code == 422

    page = client.get("/api/projects").json()
    assert page["total"] == 2
    assert [p["code"] for p in page["items"]] == ["SHR-1316-301", "SHR-TEST-001"]
    assert client.get("/api/projects", params={"q": "III"}).json()["total"] == 1

    resp = client.put(f"/api/projects/{created['id']}", json={"code": "SHR-1316-302", "name": ""})
    assert resp.status_code == 200
    assert (resp.json()["code"], resp.json()["name"]) == ("SHR-1316-302", None)
    assert client.put(f"/api/projects/{created['id']}", json={"code": "SHR-TEST-001"}).status_code == 409
    assert client.get("/api/projects/999").status_code == 404


def test_delete_only_empty_project(client, session):
    pid = client.post("/api/projects", json={"code": "SHR-EMPTY"}).json()["id"]
    client.post(f"/api/projects/{pid}/terms", json={"zh": "访视", "en": "Visit"})
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get(f"/api/projects/{pid}").status_code == 404
    assert session.scalars(select(Term)).all() == []

    add_job(session, 1)
    resp = client.delete(f"{P1}")
    assert resp.status_code == 409
    assert resp.json()["detail"] == "项目下已有翻译任务，不能删除"
    assert client.get(P1).json()["job_count"] == 1


def test_unknown_project_is_404(client):
    for path in ("/api/projects/999/terms", "/api/projects/999/jobs", "/api/projects/999/candidates"):
        assert client.get(path).status_code == 404, path


# ---------- 项目术语库 ----------

def test_project_termbase_is_separate_from_global(client):
    assert client.post(f"{P1}/terms", json={"zh": "访视", "en": "Visit"}).status_code == 201
    assert client.get("/api/terms").json()["total"] == 0
    assert client.get(f"{P1}/terms").json()["total"] == 1
    assert client.get(P1).json()["term_count"] == 1
    # 唯一性只在同一个术语库内
    resp = client.post(f"{P1}/terms", json={"zh": "随访", "en": "visit"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "与项目术语库中已有术语冲突"
    other = client.post("/api/projects", json={"code": "SHR-OTHER"}).json()["id"]
    assert client.post(f"/api/projects/{other}/terms", json={"zh": "随访", "en": "visit"}).status_code == 201
    assert client.post("/api/terms", json={"zh": "随访", "en": "Visit"}).status_code == 201


def test_project_term_overrides_global(client):
    g = client.post("/api/terms", json={"zh": "受试者识别号", "en": "Subject ID"}).json()
    resp = client.post(f"{P1}/terms", json={"zh": "受试者编号", "en": "subject id", "applicable_direction": "en2zh"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["same_as_global"] is None
    assert [(t["id"], t["zh"]) for t in body["overrides_global"]] == [(g["id"], "受试者识别号")]
    listed = client.get(f"{P1}/terms").json()["items"][0]
    assert listed["overrides_global"][0]["applicable_direction_label"] == "双向"
    # 全局术语库的列表不带这些字段的内容
    assert client.get("/api/terms").json()["items"][0]["overrides_global"] == []


def test_project_term_same_as_global_is_rejected(client):
    g = client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"}).json()
    resp = client.post(f"{P1}/terms", json={"zh": "不良事件", "en": "adverse  event"})
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "全局术语库已有该术语"
    assert detail["conflicts"][0]["same_as_global"] is True
    assert detail["conflicts"][0]["conflict_with"]["term_id"] == g["id"]
    # 适用方向不同就不算相同
    assert client.post(f"{P1}/terms", json={
        "zh": "不良事件", "en": "Adverse Event", "applicable_direction": "en2zh"}).status_code == 201


def test_global_term_added_later_marks_project_term(client):
    p = client.post(f"{P1}/terms", json={"zh": "访视日期", "en": "Visit Date"}).json()
    assert client.post("/api/terms", json={"zh": "访视日期", "en": "Visit Date"}).status_code == 201
    listed = client.get(f"{P1}/terms").json()["items"][0]
    assert listed["id"] == p["id"]
    assert listed["same_as_global"]["zh"] == "访视日期"
    assert listed["overrides_global"] == []


def test_move_to_global(client):
    t = client.post(f"{P1}/terms", json={"zh": "访视", "en": "Visit", "note": "通用"}).json()
    resp = client.post(f"{P1}/terms/{t['id']}/move-to-global")
    assert resp.status_code == 200
    assert client.get(f"{P1}/terms").json()["total"] == 0
    moved = client.get("/api/terms").json()["items"][0]
    assert (moved["id"], moved["zh"], moved["note"]) == (t["id"], "访视", "通用")
    assert client.post(f"{P1}/terms/{t['id']}/move-to-global").status_code == 404

    # 全局术语库同一翻译方向已有相同原文：报冲突，不移动
    t2 = client.post(f"{P1}/terms", json={"zh": "随访", "en": "visit"}).json()
    resp = client.post(f"{P1}/terms/{t2['id']}/move-to-global")
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == "全局术语库已有相同原文的术语，未移动"
    assert client.get(f"{P1}/terms").json()["total"] == 1


def test_project_term_ids_are_scoped(client):
    g = client.post("/api/terms", json={"zh": "访视", "en": "Visit"}).json()
    assert client.put(f"{P1}/terms/{g['id']}", json={"zh": "访视", "en": "Visit"}).status_code == 404
    assert client.delete(f"{P1}/terms/{g['id']}").status_code == 404
    p = client.post(f"{P1}/terms", json={"zh": "剂量", "en": "Dose"}).json()
    assert client.delete(f"/api/terms/{p['id']}").status_code == 404


def test_project_import_rejects_rows_same_as_global(client):
    client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"})
    data = xlsx([["不良事件", "Adverse Event", "双向", None], ["访视", "Visit", "双向", None]])
    resp = client.post(f"{P1}/terms/import", files={"file": ("t.xlsx", data, XLSX)})
    assert resp.status_code == 409
    conflicts = resp.json()["detail"]["conflicts"]
    assert [(c["row"], c["same_as_global"]) for c in conflicts] == [(2, True)]
    assert client.get(f"{P1}/terms").json()["total"] == 0
    data = xlsx([["不良事件", "AE", "双向", None], ["访视", "Visit", "双向", None]])
    assert client.post(f"{P1}/terms/import", files={"file": ("t.xlsx", data, XLSX)}).json() == {"imported": 2}
    assert client.get(f"{P1}/terms/export").status_code == 200


# ---------- 候选术语 ----------

def test_approved_candidate_goes_to_project_termbase(client, session):
    cid = add_candidate(session, "访视", "Visit")
    assert client.post(f"{P1}/candidates/approve", json={"items": [{"id": cid}]}).json()["approved"] == [cid]
    term = session.scalars(select(Term)).one()
    assert term.project_id == 1
    assert client.get("/api/terms").json()["total"] == 0


def test_candidate_may_override_global_but_not_duplicate_it(client, session):
    client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"})
    same = add_candidate(session, "不良事件", "Adverse Event")
    override = add_candidate(session, "不良反应", "adverse event")
    body = client.post(f"{P1}/candidates/approve", json={"items": [{"id": same}, {"id": override}]}).json()
    assert body["approved"] == [override]
    assert body["conflicts"][0]["id"] == same
    assert body["conflicts"][0]["conflicts"][0]["same_as_global"] is True


def test_candidates_are_scoped_to_project(client, session):
    other = ensure_project(session, "SHR-OTHER")
    mine = add_candidate(session, "访视", "Visit")
    theirs = add_candidate(session, "剂量", "Dose", project_id=other)
    assert [c["id"] for c in client.get(f"{P1}/candidates").json()["items"]] == [mine]
    body = client.post(f"{P1}/candidates/approve", json={"items": [{"id": theirs}]}).json()
    assert body["missing"] == [theirs]
    assert client.post(f"{P1}/candidates/reject", json={"ids": [theirs]}).json() == {"rejected": 0}
    assert session.get(CandidateTerm, theirs) is not None


def test_import_dedups_within_project_only(session, tmp_path):
    other = ensure_project(session, "SHR-OTHER")
    termbase.create_term(session, None, TermDraft("受试者", "Subject", ApplicableDirection.both))
    termbase.create_term(session, 1, TermDraft("剂量", "Dose", ApplicableDirection.both))
    termbase.create_term(session, other, TermDraft("访视", "Visit", ApplicableDirection.both))
    add_candidate(session, "单位", "Unit", project_id=other)
    path = tmp_path / "auto.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["source", "target", "tgt_lng"])
        writer.writerows([["Subject", "受试者", "zh"], ["Dose", "剂量", "zh"], ["Visit", "访视", "zh"], ["Unit", "单位", "zh"]])
    job = add_job(session, 1)
    assert import_auto_extracted(session, job, path) == 2
    rows = session.scalars(select(CandidateTerm).where(CandidateTerm.project_id == 1)).all()
    assert sorted(c.en for c in rows) == ["Unit", "Visit"]
