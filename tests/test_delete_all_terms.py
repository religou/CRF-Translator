"""项目术语库按筛选条件删除全部：不限当前页、要输入方案编号、条数变化时不删、只删本项目。默认项目 id=1，方案编号 SHR-TEST-001。"""

from sqlalchemy import select

from backend.models import Term, TranslationJob, utcnow

P1 = "/api/projects/1"
CODE = "SHR-TEST-001"


def add_terms(session, project_id, rows):
    """rows: (中文, 英文, 来源)。"""
    for zh, en, origin in rows:
        session.add(Term(project_id=project_id, zh=zh, en=en, applicable_direction="both", zh_key=zh.lower(),
                         en_key=en.lower(), origin=origin, updated_at=utcnow()))
    session.commit()


def delete_all(client, expected, code=CODE, **filters):
    return client.post(f"{P1}/terms/delete-all", json={**filters, "expected_count": expected, "confirm_code": code})


def remaining(session, project_id):
    return sorted(t.en for t in session.scalars(select(Term).where(Term.project_id == project_id)))


def test_deletes_matching_terms_across_pages(client, session):
    other = client.post("/api/projects", json={"code": "SHR-OTHER"}).json()["id"]
    add_terms(session, 1, [(f"AI术语{i}", f"AI Term {i:02}", "auto") for i in range(30)])
    add_terms(session, 1, [("访视", "Visit", "manual"), ("剂量", "Dose", "global")])
    add_terms(session, other, [("访视", "Visit", "auto")])
    client.post("/api/terms", json={"zh": "访视", "en": "Visit"})

    # 只删来源为 AI翻译 的，不限当前页（列表每页 20 条）
    assert client.get(f"{P1}/terms", params={"origin": "auto"}).json()["total"] == 30
    resp = delete_all(client, 30, origin="auto")
    assert resp.status_code == 200 and resp.json() == {"deleted": 30}
    assert remaining(session, 1) == ["Dose", "Visit"]
    # 别的项目和全局术语库不受影响
    assert remaining(session, other) == ["Visit"]
    assert client.get("/api/terms").json()["total"] == 1

    # 搜索词和其他筛选条件一起生效；没有筛选条件时删除整个项目术语库
    assert delete_all(client, 1, q="访").json() == {"deleted": 1}
    assert remaining(session, 1) == ["Dose"]
    assert delete_all(client, 1, code=" shr-test-001 ").json() == {"deleted": 1}
    assert remaining(session, 1) == []


def test_wrong_code_or_changed_count_deletes_nothing(client, session):
    add_terms(session, 1, [("访视", "Visit", "auto"), ("剂量", "Dose", "auto")])

    resp = delete_all(client, 2, code="SHR-OTHER")
    assert resp.status_code == 422
    assert resp.json()["detail"] == "方案编号不正确，未删除"

    # 确认之后又补入了术语：条数对不上，一条都不删
    resp = delete_all(client, 1)
    assert resp.status_code == 409
    assert resp.json()["detail"] == "术语库已有变化，请刷新后重试"
    assert remaining(session, 1) == ["Dose", "Visit"]

    assert client.post("/api/projects/999/terms/delete-all", json={"expected_count": 0, "confirm_code": "x"}).status_code == 404
    # 全局术语库没有这个接口
    assert client.post("/api/terms/delete-all", json={"expected_count": 0, "confirm_code": "x"}).status_code in (404, 405)


def test_project_reports_active_jobs(client, session):
    for status in ("queued", "running", "succeeded"):
        session.add(TranslationJob(project_id=1, filename="crf.pdf", direction="en2zh", translate_table_text=True,
                                   auto_extract_terms=True, status=status, progress=0, created_at=utcnow()))
    session.commit()
    assert client.get(P1).json()["active_job_count"] == 2
    listed = client.get("/api/projects").json()["items"][0]
    assert (listed["job_count"], listed["active_job_count"]) == (3, 2)
