"""术语分类（ADR 0005）：按版面分类、按分类存多条记录、快照取值顺序、译法不一致、整组移到全局。"""

import pymupdf
from sqlalchemy import select

from backend.enums import TermCategory as C
from backend.enums import TranslationDirection
from backend.models import Term, TranslationJob, utcnow
from backend.project_termbase import fill_project_termbase
from backend.snapshot import snapshot_rows
from backend.term_category import categories_for, classify_lines
from helpers import ensure_project

P1 = "/api/projects/1"
GREEN = (0.56, 0.74, 0.56)
GRAY = (0.75, 0.75, 0.75)


def crf_pdf(path):
    """仿照 CRF 版面：封面 + 一页表单。"""
    doc = pymupdf.open()
    cover = doc.new_page()
    cover.insert_text((72, 100), "A Phase III Study of X", fontsize=27)
    cover.insert_text((72, 140), "Blank CRF", fontsize=24)
    cover.insert_text((72, 300), "eCRF Version: V4.0", fontsize=10)

    page = doc.new_page()
    page.insert_text((105, 30), "SHR-TEST-001", fontsize=10)               # 页眉，在表格外
    page.draw_rect(pymupdf.Rect(100, 40, 496, 72), color=None, fill=GREEN)  # 横跨表格的标题条
    page.insert_text((110, 60), "Prior Cancer Surgery", fontsize=10)
    page.draw_rect(pymupdf.Rect(100, 72, 496, 330), color=(0, 0, 0))        # 表格外框
    page.insert_text((110, 100), "Treatment Setting", fontsize=10)
    page.insert_text((260, 95), "○ Curative ○ Other", fontsize=10, fontname="china-s")  # 默认字体没有 ○
    page.insert_text((260, 108), "Neoadjuvant Therapy", fontsize=10)        # 折到下一行的选项文字
    page.insert_text((110, 150), "Start Date", fontsize=10)
    page.insert_text((260, 150), "___________", fontsize=10)
    page.draw_rect(pymupdf.Rect(100, 200, 200, 230), color=None, fill=GRAY)  # 只占一格的列标题
    page.insert_text((110, 220), "End Date", fontsize=10)
    page.insert_text((110, 260), "1", fontsize=10)
    page.insert_text((140, 260), "Other Location, Specify", fontsize=10)
    page.insert_text((105, 360), "Please record Start Date of every therapy", fontsize=10)  # 表格外的说明
    doc.save(path)
    doc.close()
    return path


def test_classify_lines(tmp_path):
    lines = classify_lines(crf_pdf(tmp_path / "crf.pdf"))
    by_text = {line.text.strip(): line.category for line in lines}
    assert by_text["A Phase III Study of X"] is C.cover
    assert by_text["Blank CRF"] is C.other
    assert by_text["SHR-TEST-001"] is C.other
    assert by_text["Prior Cancer Surgery"] is C.form
    assert by_text["Treatment Setting"] is C.variable
    assert by_text["○ Curative ○ Other"] is C.option
    assert by_text["Neoadjuvant Therapy"] is C.option
    assert by_text["Start Date"] is C.variable
    assert by_text["End Date"] is C.variable
    assert by_text["1"] is C.other
    assert by_text["Other Location, Specify"] is C.variable
    # 一个原文出现在几种位置就有几个分类；只是一行的一部分也算
    assert categories_for("start date", lines) == [C.variable, C.other]
    assert categories_for("Other", lines) == [C.variable, C.option]
    assert categories_for("Not In Document", lines) == []


def test_fill_writes_one_record_per_category(session, tmp_path):
    pid = ensure_project(session)
    job = TranslationJob(project_id=pid, filename="crf.pdf", direction="en2zh", translate_table_text=True,
                         auto_extract_terms=True, status="succeeded", progress=100, created_at=utcnow())
    session.add(job)
    session.commit()
    pdf = crf_pdf(tmp_path / "crf.pdf")
    auto = tmp_path / "auto.csv"
    auto.write_text("source,target,tgt_lng\nStart Date,开始日期,\nOther,其他,\nUnknown Thing,未知,\n", encoding="utf-8")
    fill_project_termbase(session, job, pdf, None, auto)
    rows = [(t.en, t.zh, t.category) for t in session.scalars(select(Term).order_by(Term.id))]
    assert rows == [
        ("Start Date", "开始日期", "variable"),
        ("Start Date", "开始日期", "other"),
        ("Other", "其他", "variable"),
        ("Other", "其他", "option"),
        ("Unknown Thing", "未知", "other"),   # 原文里找不到：一条“其他”
    ]

    # 项目里已有某原文时，新分类沿用已有的译法
    session.query(Term).filter(Term.en == "Start Date").delete()
    session.add(Term(project_id=pid, zh="起始日期", en="Start Date", applicable_direction="both", category="option",
                     zh_key="起始日期", en_key="start date", origin="manual", updated_at=utcnow()))
    session.commit()
    fill_project_termbase(session, job, pdf, None, auto)
    rows = sorted((t.zh, t.category) for t in session.scalars(select(Term).where(Term.en == "Start Date")))
    assert rows == [("起始日期", "option"), ("起始日期", "other"), ("起始日期", "variable")]


def term(id, zh, en, category, project_id=None):
    return Term(id=id, zh=zh, en=en, applicable_direction="both", category=category, project_id=project_id)


def test_snapshot_takes_first_record_by_category_order():
    project = [term(10, "其他（请注明）", "Other", "other", 1), term(11, "其他", "Other", "option", 1)]
    glob = [term(1, "受试者编号", "Subject ID", "other"), term(2, "受试者识别号", "Subject ID", "variable"),
            term(3, "全局其他", "Other", "form")]
    assert snapshot_rows(glob, project, TranslationDirection.en2zh) == [
        ("Other", "其他", "zh", "project"),
        ("Subject ID", "受试者识别号", "zh", "global"),
    ]


def test_same_source_by_category_list_and_inconsistent_flag(client):
    a = client.post(f"{P1}/terms", json={"zh": "其他", "en": "Other", "category": "option"}).json()
    b = client.post(f"{P1}/terms", json={"zh": "其他", "en": "Other", "category": "variable"}).json()
    client.post(f"{P1}/terms", json={"zh": "剂量", "en": "Dose"})
    assert client.post(f"{P1}/terms", json={"zh": "其它", "en": "other", "category": "option"}).status_code == 409

    page = client.get(f"{P1}/terms").json()
    # 按原文排列，同一原文组内按分类顺序
    assert [(t["en"], t["category_label"]) for t in page["items"]] == [
        ("Dose", "其他"), ("Other", "变量名称"), ("Other", "选项"),
    ]
    assert not any(t["inconsistent"] for t in page["items"])
    assert client.get(f"{P1}/terms", params={"category": "option"}).json()["total"] == 1

    # 人工改一条的译法不受限制，改出不一致后两条都标出
    resp = client.put(f"{P1}/terms/{b['id']}", json={"zh": "其他（请注明）", "en": "Other", "category": "variable"})
    assert resp.status_code == 200
    flags = {t["id"]: t["inconsistent"] for t in client.get(f"{P1}/terms").json()["items"]}
    assert flags[a["id"]] and flags[b["id"]]

    # 改分类不算改译法，来源不变
    resp = client.put(f"{P1}/terms/{a['id']}", json={"zh": "其他", "en": "Other", "category": "form"})
    assert (resp.json()["category"], resp.json()["origin"]) == ("form", "manual")


def test_move_to_global_moves_whole_group(client):
    a = client.post(f"{P1}/terms", json={"zh": "其他", "en": "Other", "category": "option"}).json()
    client.post(f"{P1}/terms", json={"zh": "其他", "en": "Other", "category": "variable"})
    resp = client.post(f"{P1}/terms/{a['id']}/move-to-global")
    assert resp.status_code == 200
    assert sorted(t["category"] for t in resp.json()) == ["option", "variable"]
    assert client.get(f"{P1}/terms").json()["total"] == 0
    assert client.get("/api/terms").json()["total"] == 2

    # 全局在同一方向已有这个原文（不看分类）：整组不移
    c = client.post(f"{P1}/terms", json={"zh": "其它", "en": "Other", "category": "cover"}).json()
    client.post(f"{P1}/terms", json={"zh": "剂量", "en": "Dose"})
    resp = client.post(f"{P1}/terms/{c['id']}/move-to-global")
    assert resp.status_code == 409
    assert client.get(f"{P1}/terms").json()["total"] == 2


def test_page_marks_are_ignored(tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Cover", fontsize=27)
    page = doc.new_page()
    page.insert_text((105, 30), "SHR-TEST-001", fontsize=10)              # 页眉方案编号
    page.draw_rect(pymupdf.Rect(100, 40, 496, 700), color=(0, 0, 0))       # 表格外框
    page.insert_text((110, 100), "Study ID", fontsize=10)
    page.insert_text((260, 100), "SHR-TEST-001", fontsize=10)             # 表格里的同一文字照常参与
    page.insert_text((105, 820), "V5.0", fontsize=10)                     # 页脚版本号
    page.insert_text((305, 820), "2/144", fontsize=10)                    # 页脚页码
    page.insert_text((440, 820), "23 Oct 2026", fontsize=10)              # 页脚日期照常参与
    path = tmp_path / "marks.pdf"
    doc.save(path)
    lines = classify_lines(path, ("shr-test-001",))
    texts = [line.text.strip() for line in lines]
    assert "V5.0" not in texts and "2/144" not in texts
    assert texts.count("SHR-TEST-001") == 1
    assert categories_for("SHR-TEST-001", lines) == [C.other]  # 表格里 Study ID 右边的值
    assert categories_for("23 Oct 2026", lines) == [C.other]
    # 不传方案编号时，页眉上的方案编号照常参与
    assert texts.count("SHR-TEST-001") < [line.text.strip() for line in classify_lines(path)].count("SHR-TEST-001")
