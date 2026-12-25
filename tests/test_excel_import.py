from io import BytesIO

from openpyxl import Workbook, load_workbook

from backend.excel import EXPORT_HEADERS, HEADERS

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def make_xlsx(rows, headers=HEADERS):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload(client, data):
    return client.post("/api/terms/import", files={"file": ("术语.xlsx", data, XLSX)})


def read_rows(content):
    ws = load_workbook(BytesIO(content)).active
    return [list(r) for r in ws.iter_rows(values_only=True)]


def term_count(client):
    return client.get("/api/terms").json()["total"]


def test_template_headers(client):
    resp = client.get("/api/terms/template")
    assert resp.status_code == 200
    assert "filename*=UTF-8''%E5%85%A8%E5%B1%80%E6%9C%AF%E8%AF%AD%E5%BA%93%E5%AF%BC%E5%85%A5%E6%A8%A1%E6%9D%BF.xlsx" in resp.headers[
        "content-disposition"
    ]
    assert read_rows(resp.content) == [HEADERS]


def test_import_success_and_blank_direction_defaults_to_both(client):
    data = make_xlsx(
        [
            ["受试者编号", "Subject ID", None],
            [None, None, None, None],
            ["不良事件", "Adverse Event", "仅英译中", "选项", "多余列忽略"],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 200
    assert resp.json() == {"imported": 2}
    items = {i["zh"]: i for i in client.get("/api/terms").json()["items"]}
    assert items["受试者编号"]["applicable_direction"] == "both"
    # 分类留空按“其他”
    assert items["受试者编号"]["category"] == "other"
    assert items["不良事件"]["category_label"] == "选项"
    assert "note" not in items["受试者编号"]
    assert items["不良事件"]["applicable_direction"] == "en2zh"


def test_conflict_with_existing_rejects_whole_batch(client):
    client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"})
    data = make_xlsx(
        [
            ["受试者编号", "Subject ID", "双向"],
            ["不良反应", "adverse event", "仅英译中"],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "导入文件存在唯一性冲突，已整批拒绝"
    (conflict,) = detail["conflicts"]
    assert conflict["row"] == 3
    assert conflict["direction"] == "en2zh"
    assert conflict["conflict_with"]["en"] == "Adverse Event"
    assert conflict["conflict_with"]["term_id"] is not None
    assert term_count(client) == 1


def test_conflict_between_rows_in_file(client):
    data = make_xlsx(
        [
            ["受试者编号", "Subject ID", "双向"],
            ["访视日期", "Visit Date", "双向"],
            ["受试者编号", "Subject Number", "仅中译英"],
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 409
    (conflict,) = resp.json()["detail"]["conflicts"]
    assert conflict["row"] == 4
    assert conflict["direction"] == "zh2en"
    assert conflict["conflict_with"] == {
        "row": 2,
        "term_id": None,
        "zh": "受试者编号",
        "en": "Subject ID",
    }
    assert term_count(client) == 0


def test_invalid_rows_rejected_with_row_numbers(client):
    data = make_xlsx(
        [
            ["受试者编号", "Subject ID", "双向"],
            ["  ", "Visit Date", "双向"],
            ["不良事件", "Adverse Event", "英译中"],
            ["访视日期", None, "双向"],  # 全局术语库允许英文为空，但适用方向只能是仅中译英
        ]
    )
    resp = upload(client, data)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["message"] == "导入文件有无效行，已整批拒绝"
    assert detail["invalid_rows"] == [
        {"row": 3, "reason": "中文为空"},
        {"row": 4, "reason": "适用方向无效：英译中"},
        {"row": 5, "reason": "英文为空时，适用方向只能是“仅中译英”"},
    ]
    assert term_count(client) == 0


def test_not_xlsx(client):
    resp = upload(client, b"not an excel file")
    assert resp.status_code == 422
    assert resp.json()["detail"] == "无法读取 Excel 文件"


def test_export_round_trip(client):
    client.post("/api/terms", json={"zh": "受试者编号", "en": "Subject ID"})
    client.post(
        "/api/terms",
        json={"zh": "不良事件", "en": "Adverse Event", "applicable_direction": "zh2en"},
    )
    resp = client.get("/api/terms/export")
    assert resp.status_code == 200
    assert "filename*=UTF-8''%E5%85%A8%E5%B1%80%E6%9C%AF%E8%AF%AD%E5%BA%93.xlsx" in resp.headers["content-disposition"]
    rows = read_rows(resp.content)
    assert rows[0] == EXPORT_HEADERS
    assert [r[:4] for r in rows[1:]] == [
        ["受试者编号", "Subject ID", "双向", "其他"],
        ["不良事件", "Adverse Event", "仅中译英", "其他"],
    ]
    # 创建时间、修改时间：新建时相同
    assert all(isinstance(r[4], str) and len(r[4]) == 19 and r[4] == r[5] for r in rows[1:])


def test_import_category(client):
    data = make_xlsx([
        ["其他", "Other", "双向", "选项"],
        ["其他（请注明）", "Other", "双向", "变量名称"],  # 原文相同、分类不同：允许，译法也可以不同
        ["剂量", "Dose", "双向", "不存在的分类"],
    ])
    resp = upload(client, data)
    assert resp.status_code == 422
    assert resp.json()["detail"]["invalid_rows"] == [{"row": 4, "reason": "分类无效：不存在的分类"}]
    assert upload(client, make_xlsx([
        ["其他", "Other", "双向", "选项"],
        ["其他（请注明）", "Other", "双向", "变量名称"],
    ])).json() == {"imported": 2}
    # 同一分类下原文仍然唯一
    resp = upload(client, make_xlsx([["其它", "other", "双向", "选项"]]))
    assert resp.status_code == 409


def test_old_template_without_category_column(client):
    data = make_xlsx([["受试者编号", "Subject ID", "双向", None, "2026-01-01 00:00:00"]],
                     headers=["中文", "英文", "适用方向", "备注", "最后修改时间"])
    assert upload(client, data).json() == {"imported": 1}
    assert client.get("/api/terms").json()["items"][0]["category"] == "other"


def test_old_files_with_note_column(client):
    """以前的模板和导出文件有“备注”列：按表头找列，备注忽略，照常导入。"""
    old_export = make_xlsx(
        [["受试者编号", "Subject ID", "双向", "首页", "变量名称", "2026-01-01 00:00:00", "人工"]],
        headers=["中文", "英文", "适用方向", "备注", "分类", "最后修改时间", "来源"],
    )
    assert upload(client, old_export).json() == {"imported": 1}
    (item,) = client.get("/api/terms").json()["items"]
    assert (item["zh"], item["en"], item["applicable_direction"], item["category"]) == (
        "受试者编号", "Subject ID", "both", "variable")
    # 列的顺序不同也按表头找
    reordered = make_xlsx([["变量名称", "Visit Date", "访视日期", "仅英译中"]], headers=["分类", "英文", "中文", "适用方向"])
    assert upload(client, reordered).json() == {"imported": 1}
    visit = next(i for i in client.get("/api/terms").json()["items"] if i["en"] == "Visit Date")
    assert (visit["zh"], visit["applicable_direction"], visit["category"]) == ("访视日期", "en2zh", "variable")


def test_file_without_header_names_reads_first_three_columns(client):
    data = make_xlsx([["受试者编号", "Subject ID", "仅中译英"]], headers=["A", "B", "C"])
    assert upload(client, data).json() == {"imported": 1}
    assert client.get("/api/terms").json()["items"][0]["applicable_direction"] == "zh2en"
