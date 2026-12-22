"""待补英文：全局术语的英文可以暂时为空，这时不参与翻译，补上英文后生效。"""

from backend.enums import TranslationDirection
from backend.models import Term
from backend.snapshot import snapshot_rows
from test_excel_import import XLSX, make_xlsx

P1 = "/api/projects/1"


def test_create_pending_global_term(client):
    resp = client.post("/api/terms", json={"zh": "经胸超声心动图明细", "applicable_direction": "zh2en"})
    assert resp.status_code == 201
    body = resp.json()
    assert (body["en"], body["pending_en"], body["applicable_direction"]) == ("", True, "zh2en")
    # 方向不是仅中译英不行；项目术语不行
    resp = client.post("/api/terms", json={"zh": "DXA检查明细", "en": " "})
    assert resp.status_code == 422
    assert resp.json()["detail"] == "英文为空（待补英文）时，适用方向只能是“仅中译英”"
    resp = client.post(f"{P1}/terms", json={"zh": "DXA检查明细", "applicable_direction": "zh2en"})
    assert (resp.status_code, resp.json()["detail"]) == (422, "项目术语的英文不能为空")
    # 同一分类下中文仍然唯一；多条待补英文的术语之间不会因为英文都为空而冲突
    assert client.post("/api/terms", json={"zh": "经胸超声心动图明细", "applicable_direction": "zh2en"}).status_code == 409
    assert client.post("/api/terms", json={"zh": "DXA检查明细", "applicable_direction": "zh2en"}).status_code == 201

    assert client.get("/api/terms", params={"pending_en": True}).json()["total"] == 2
    assert client.get("/api/terms", params={"pending_en": False}).json()["total"] == 0

    # 补上英文后生效
    term_id = body["id"]
    resp = client.put(f"/api/terms/{term_id}", json={
        "zh": "经胸超声心动图明细", "en": "Transthoracic Echocardiography Detail", "applicable_direction": "both"})
    assert resp.status_code == 200 and resp.json()["pending_en"] is False


def test_pending_terms_are_left_out_of_translation(client):
    client.post("/api/terms", json={"zh": "访视日期", "en": "Visit Date"})
    client.post("/api/terms", json={"zh": "待补", "applicable_direction": "zh2en"})
    client.post(f"{P1}/terms", json={"zh": "访视日期（项目）", "en": "Visit Date"})
    terms = client.get(f"{P1}/terms").json()["items"]
    assert terms[0]["overrides_global"][0]["en"] == "Visit Date"
    rows = snapshot_rows(
        [Term(id=1, zh="待补", en="", applicable_direction="zh2en", category="other"),
         Term(id=2, zh="访视日期", en="Visit Date", applicable_direction="both", category="other")],
        [], TranslationDirection.zh2en)
    assert rows == [("访视日期", "Visit Date", "en", "global")]


def test_import_pending_rows(client):
    data = make_xlsx([["经胸超声心动图明细", None, "仅中译英", None, "表单名称"],
                      ["DXA检查明细", None, None, None, "表单名称"]])  # 方向留空按仅中译英
    assert client.post("/api/terms/import", files={"file": ("t.xlsx", data, XLSX)}).json() == {"imported": 2}
    # 项目术语库导入仍然要求英文
    resp = client.post(f"{P1}/terms/import", files={"file": ("t.xlsx", data, XLSX)})
    assert resp.status_code == 422
    assert resp.json()["detail"]["invalid_rows"][0]["reason"] == "英文为空"
