def create(client, zh, en, direction="both"):
    return client.post("/api/terms", json={"zh": zh, "en": en, "applicable_direction": direction})


def test_config(client):
    resp = client.get("/api/config")
    assert resp.status_code == 200
    assert resp.json() == {"max_upload_mb": 500, "app_version": "CRF Translation V0.0.1"}


def test_crud(client):
    resp = create(client, " 受试者编号 ", " Subject ID ")
    assert resp.status_code == 201
    term = resp.json()
    assert term["zh"] == "受试者编号"
    assert term["en"] == "Subject ID"
    assert term["applicable_direction"] == "both"
    assert term["applicable_direction_label"] == "双向"
    assert "note" not in term
    assert term["updated_at"]

    resp = client.put(
        f"/api/terms/{term['id']}",
        json={"zh": "受试者编号", "en": "Subject Number", "applicable_direction": "en2zh"},
    )
    assert resp.status_code == 200
    assert resp.json()["en"] == "Subject Number"
    assert resp.json()["applicable_direction_label"] == "仅英译中"

    page = client.get("/api/terms").json()
    assert page["total"] == 1
    assert page["items"][0]["en"] == "Subject Number"

    assert client.delete(f"/api/terms/{term['id']}").status_code == 204
    assert client.get("/api/terms").json() == {"items": [], "total": 0}


def test_not_found(client):
    assert client.delete("/api/terms/999").status_code == 404
    resp = client.put("/api/terms/999", json={"zh": "a", "en": "b"})
    assert resp.status_code == 404
    assert resp.json()["detail"] == "术语不存在"


def test_blank_rejected(client):
    assert create(client, "   ", "Subject ID").status_code == 422
    assert create(client, "受试者编号", "").status_code == 422


def test_search_and_filter(client):
    create(client, "受试者编号", "Subject ID")
    create(client, "不良事件", "Adverse Event", "en2zh")
    create(client, "访视日期", "Visit Date", "zh2en")

    def search(**params):
        page = client.get("/api/terms", params=params).json()
        return page["total"], sorted(item["zh"] for item in page["items"])

    assert search(q="Subject") == (1, ["受试者编号"])
    assert search(q="不良") == (1, ["不良事件"])
    assert search(applicable_direction="zh2en") == (1, ["访视日期"])
    assert search(q="e", applicable_direction="both") == (1, ["受试者编号"])
    total, items = search(page=2, page_size=2)
    assert total == 3 and len(items) == 1


def test_create_conflict_returns_details(client):
    existing = create(client, "不良事件", "Adverse Event").json()
    resp = create(client, "不良反应", "adverse  EVENT", "en2zh")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "与全局术语库中已有术语冲突"
    assert detail["conflicts"] == [
        {
            "direction": "en2zh",
            "direction_label": "英译中",
            "source_text": "adverse  EVENT",
            "row": None,
            "term_id": None,
            "conflict_with": {
                "row": None,
                "term_id": existing["id"],
                "zh": "不良事件",
                "en": "Adverse Event",
            },
        }
    ]
    assert client.get("/api/terms").json()["total"] == 1


def test_update_conflict(client):
    create(client, "不良事件", "Adverse Event")
    other = create(client, "访视日期", "Visit Date").json()
    resp = client.put(f"/api/terms/{other['id']}", json={"zh": "不良事件", "en": "Visit Date"})
    assert resp.status_code == 409
    (conflict,) = resp.json()["detail"]["conflicts"]
    assert conflict["direction"] == "zh2en"
    assert conflict["term_id"] == other["id"]


def test_created_at_kept_on_edit_and_move(client):
    """创建时间只在新建时记：编辑和移到全局术语库都不变，修改时间跟着变。"""
    import time

    term = client.post("/api/projects/1/terms", json={"zh": "访视", "en": "Visit"}).json()
    assert term["created_at"] == term["updated_at"]
    time.sleep(0.01)
    edited = client.put(f"/api/projects/1/terms/{term['id']}", json={"zh": "随访", "en": "Visit"}).json()
    assert edited["created_at"] == term["created_at"] and edited["updated_at"] > term["updated_at"]
    time.sleep(0.01)
    (moved,) = client.post(f"/api/projects/1/terms/{term['id']}/move-to-global").json()
    assert moved["created_at"] == term["created_at"] and moved["updated_at"] > edited["updated_at"]


def test_sorting(client, session):
    """默认按修改时间从新到旧；可按英文、中文、创建时间、修改时间排序；按英文排时待补英文放最后。"""
    from datetime import datetime

    from backend.models import Term

    rows = [  # (中文, 英文, 适用方向, 创建时间, 修改时间)
        ("乙", "Beta", "both", datetime(2026, 1, 1), datetime(2026, 1, 5)),
        ("甲", "alpha", "both", datetime(2026, 1, 2), datetime(2026, 1, 3)),
        ("丙", "", "zh2en", datetime(2026, 1, 3), datetime(2026, 1, 4)),   # 待补英文
        ("丁", "Gamma", "both", datetime(2026, 1, 4), datetime(2026, 1, 4)),
    ]
    for zh, en, direction, created, updated in rows:
        session.add(Term(zh=zh, en=en, applicable_direction=direction, zh_key=zh, en_key=en.lower(),
                         category="other", origin="manual", created_at=created, updated_at=updated))
    session.commit()

    def order(**params):
        return [t["zh"] for t in client.get("/api/terms", params=params).json()["items"]]

    assert order() == ["乙", "丙", "丁", "甲"]              # 修改时间从新到旧；同时间按英文（空英文在前）
    assert order(sort="updated_at", order="asc") == ["甲", "丙", "丁", "乙"]
    assert order(sort="created_at") == ["丁", "丙", "甲", "乙"]
    assert order(sort="created_at", order="asc") == ["乙", "甲", "丙", "丁"]
    assert order(sort="en") == ["甲", "乙", "丁", "丙"]      # 不区分大小写，待补英文放最后
    assert order(sort="en", order="desc") == ["丁", "乙", "甲", "丙"]
    assert order(sort="zh", order="asc") == sorted(["甲", "乙", "丙", "丁"])
    assert client.get("/api/terms", params={"sort": "note"}).status_code == 422
    assert client.get("/api/terms", params={"order": "up"}).status_code == 422
