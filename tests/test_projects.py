"""项目与项目术语库。默认项目（id=1，SHR-TEST-001）由 conftest 创建。"""

from io import BytesIO

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from backend.models import Term, TranslationJob, utcnow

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


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["中文", "英文", "适用方向"])
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- 项目 ----------

def test_create_list_update_project(client):
    resp = client.post("/api/projects", json={
        "code": " SHR-1316-301 ", "name_zh": " 一项 III 期研究 ", "name_en": "A Phase III Study",
    })
    assert resp.status_code == 201
    created = resp.json()
    assert (created["code"], created["name_zh"], created["name_en"], created["job_count"], created["term_count"]) == (
        "SHR-1316-301", "一项 III 期研究", "A Phase III Study", 0, 0)

    # 方案编号不区分大小写，全系统唯一
    resp = client.post("/api/projects", json={"code": "shr-1316-301"})
    assert resp.status_code == 409
    assert resp.json()["detail"] == "方案编号已被项目 SHR-1316-301 使用"
    assert client.post("/api/projects", json={"code": "  "}).status_code == 422
    assert client.post("/api/projects", json={"code": "SHR-LONG", "name_en": "x" * 501}).status_code == 422

    page = client.get("/api/projects").json()
    assert page["total"] == 2
    assert [p["code"] for p in page["items"]] == ["SHR-1316-301", "SHR-TEST-001"]
    # 方案编号、中文和英文研究名称都参与搜索
    assert client.get("/api/projects", params={"q": "III 期"}).json()["total"] == 1
    assert client.get("/api/projects", params={"q": "Phase III"}).json()["total"] == 1

    resp = client.put(f"/api/projects/{created['id']}", json={"code": "SHR-1316-302", "name_zh": "", "name_en": " "})
    assert resp.status_code == 200
    assert (resp.json()["code"], resp.json()["name_zh"], resp.json()["name_en"]) == ("SHR-1316-302", None, None)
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
    for path in ("/api/projects/999/terms", "/api/projects/999/jobs"):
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


def test_project_term_same_as_global_is_allowed(client):
    g = client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"}).json()
    resp = client.post(f"{P1}/terms", json={"zh": "不良事件", "en": "adverse  event"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["same_as_global"]["id"] == g["id"]
    assert (body["origin"], body["origin_label"], body["source_job_id"]) == ("manual", "人工", None)


def test_global_term_added_later_marks_project_term(client):
    p = client.post(f"{P1}/terms", json={"zh": "访视日期", "en": "Visit Date"}).json()
    assert client.post("/api/terms", json={"zh": "访视日期", "en": "Visit Date"}).status_code == 201
    listed = client.get(f"{P1}/terms").json()["items"][0]
    assert listed["id"] == p["id"]
    assert listed["same_as_global"]["zh"] == "访视日期"
    assert listed["overrides_global"] == []


def test_move_to_global(client):
    t = client.post(f"{P1}/terms", json={"zh": "访视", "en": "Visit", "category": "option"}).json()
    resp = client.post(f"{P1}/terms/{t['id']}/move-to-global")
    assert resp.status_code == 200
    assert client.get(f"{P1}/terms").json()["total"] == 0
    moved = client.get("/api/terms").json()["items"][0]
    assert (moved["id"], moved["zh"], moved["category"]) == (t["id"], "访视", "option")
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


def test_project_import_and_export(client):
    client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"})
    data = xlsx([["不良事件", "Adverse Event", "双向", None], ["访视", "Visit", "双向", None]])
    assert client.post(f"{P1}/terms/import", files={"file": ("t.xlsx", data, XLSX)}).json() == {"imported": 2}
    items = client.get(f"{P1}/terms").json()["items"]
    assert {t["origin"] for t in items} == {"manual"}
    exported = load_workbook(BytesIO(client.get(f"{P1}/terms/export").content)).active
    header = [c.value for c in exported[1]]
    assert header[-1] == "来源"
    assert [c.value for c in exported[2]][-1] == "人工"
    # 全局术语库的导出没有来源列
    header = [c.value for c in load_workbook(BytesIO(client.get("/api/terms/export").content)).active[1]]
    assert "来源" not in header


def test_origin_filter_bulk_delete_and_edit(client, session):
    job = add_job(session)
    session.add_all([
        Term(project_id=1, zh="访视", en="Visit", applicable_direction="en2zh", zh_key="访视", en_key="visit",
             origin="auto", source_job_id=job.id, updated_at=utcnow()),
        Term(project_id=1, zh="剂量", en="Dose", applicable_direction="both", zh_key="剂量", en_key="dose",
             origin="global", source_job_id=job.id, updated_at=utcnow()),
    ])
    session.commit()
    manual = client.post(f"{P1}/terms", json={"zh": "单位", "en": "Unit"}).json()

    auto = client.get(f"{P1}/terms", params={"origin": "auto"}).json()
    assert auto["total"] == 1
    item = auto["items"][0]
    assert (item["origin_label"], item["source_job_id"], item["source_filename"]) == ("AI翻译", job.id, "crf.pdf")

    # 只改分类，来源不变；改了译法，来源改为人工、不再关联任务
    resp = client.put(f"{P1}/terms/{item['id']}", json={"zh": "访视", "en": "Visit", "applicable_direction": "en2zh", "category": "option"})
    assert (resp.json()["origin"], resp.json()["source_job_id"]) == ("auto", job.id)
    resp = client.put(f"{P1}/terms/{item['id']}", json={"zh": "随访", "en": "Visit", "applicable_direction": "en2zh"})
    assert (resp.json()["origin"], resp.json()["source_job_id"]) == ("manual", None)

    g = client.get(f"{P1}/terms", params={"origin": "global"}).json()["items"][0]
    # 批量删除只删本项目的术语
    other = client.post("/api/terms", json={"zh": "频率", "en": "Frequency"}).json()
    resp = client.post(f"{P1}/terms/delete", json={"ids": [g["id"], manual["id"], other["id"], 9999]})
    assert resp.json() == {"deleted": 2}
    assert client.get(f"{P1}/terms").json()["total"] == 1
    assert client.get("/api/terms").json()["total"] == 1
