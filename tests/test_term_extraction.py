"""术语抽取（ADR 0007）：按版面一项一项取，每项一个分类；不拆小词；页面标记、数字、符号和下划线不抽取。"""

import pymupdf

from backend.enums import TermCategory as C
from backend.term_extraction import extract_items

GREEN = (0.56, 0.74, 0.56)


def crf(path):
    """封面（两行标题 + 其他文字）+ 一页表单。"""
    doc = pymupdf.open()
    cover = doc.new_page()
    cover.insert_text((60, 100), "A Phase III Study of X", fontsize=27)
    cover.insert_text((80, 140), "in Patients with Y", fontsize=27)
    cover.insert_text((150, 220), "Blank CRF", fontsize=20)
    cover.insert_text((150, 300), "eCRF Version: V5.0", fontsize=10)

    page = doc.new_page()
    page.insert_text((105, 30), "SHR-TEST-001", fontsize=10)                  # 页眉方案编号：页面标记
    page.draw_rect(pymupdf.Rect(100, 40, 496, 72), color=None, fill=GREEN)     # 表单标题条
    page.insert_text((110, 60), "Vital Signs", fontsize=10)
    page.draw_rect(pymupdf.Rect(100, 72, 496, 400), color=(0, 0, 0))           # 表格外框
    page.insert_text((110, 100), "Pulse Rate", fontsize=10)
    page.insert_text((260, 100), "___", fontsize=10)
    page.insert_text((330, 100), "beats/min", fontsize=10)                     # 字段右边的单位：其他
    page.insert_text((110, 130), "Any Adverse Event?", fontsize=10)
    page.insert_text((260, 130), "○ Yes ○ No ○ Not Done", fontsize=10, fontname="china-s")
    page.insert_text((110, 160), "Number of Lymph Nodes Dissected ___________", fontsize=10)
    # 题目和选项在同一行：从选项符号处切开
    page.insert_text((110, 190), "30.Rate your health? ○ 1 ○ 2 ○ Not Done", fontsize=10,
                     fontname="china-s")
    page.insert_text((110, 220), "Related Adverse Event", fontsize=10)
    page.insert_text((260, 220), "12", fontsize=10)                            # 纯数字：不抽取
    page.insert_text((105, 820), "V5.0", fontsize=10)                          # 页脚版本号、页码：页面标记
    page.insert_text((305, 820), "2/2", fontsize=10)
    page.insert_text((440, 820), "23 Oct 2026", fontsize=10)                   # 页脚日期照常抽取
    doc.save(path)
    doc.close()
    return path


def test_items_and_categories(tmp_path):
    items = extract_items(crf(tmp_path / "crf.pdf"), ("SHR-TEST-001",))
    got = [(i.page, i.text, i.category) for i in items]
    assert got[0] == (1, "A Phase III Study of X in Patients with Y", C.cover)
    by_text = {}
    for page, text, category in got:
        by_text.setdefault(text, set()).add(category)
    assert by_text["Blank CRF"] == {C.other}
    assert by_text["eCRF Version: V5.0"] == {C.other}
    assert by_text["Vital Signs"] == {C.form}
    assert by_text["Pulse Rate"] == {C.variable}
    assert by_text["beats/min"] == {C.other}
    assert by_text["Yes"] == {C.option}
    assert by_text["Not Done"] == {C.option}
    # 下划线填写位不算进字段名；题目和同一行的选项分开
    assert by_text["Number of Lymph Nodes Dissected"] == {C.variable}
    assert by_text["30.Rate your health?"] == {C.variable}
    # 不往下拆成更小的词
    assert "Adverse Event" not in by_text and "Related Adverse Event" in by_text
    assert by_text["23 Oct 2026"] == {C.other}
    texts = [t for _, t, _ in got]
    # 页面标记、纯数字、下划线不抽取
    for absent in ("SHR-TEST-001", "V5.0", "2/2", "12", "1", "2", "___"):
        assert absent not in texts, absent
    # 一项出现几次就有几条记录：Not Done 出现两次
    assert texts.count("Not Done") == 2


def test_single_form_page_has_no_cover_title(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 40, 496, 72), color=None, fill=GREEN)
    page.insert_text((110, 60), "Adebrelimab Administration", fontsize=12)
    page.draw_rect(pymupdf.Rect(100, 72, 496, 330), color=(0, 0, 0))
    page.insert_text((110, 100), "Dose", fontsize=10)
    path = tmp_path / "p61.pdf"
    doc.save(path)
    items = extract_items(path)
    assert [(i.text, i.category) for i in items] == [("Adebrelimab Administration", C.form), ("Dose", C.variable)]
