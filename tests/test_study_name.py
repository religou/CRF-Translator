"""封面标题按研究名称翻译（ADR 0006）：识别封面标题、只出现在封面标题里的术语不写进项目术语库、研究名称对照与提示。"""

import csv

import pymupdf
from sqlalchemy import select

from backend import termbase
from backend.enums import ApplicableDirection as AD
from backend.enums import CoverTitleIssue as Issue
from backend.enums import TermCategory as C
from backend.enums import TranslationDirection as D
from backend.models import Project, Term, TranslationJob, utcnow
from backend.project_termbase import fill_project_termbase
from backend.study_name import cover_title_issue, study_name_pair
from backend.term_category import categories_for, classify_lines, cover_title
from backend.termbase import TermDraft
from helpers import ensure_project

GREEN = (0.56, 0.74, 0.56)
TITLE = "A randomized, open-label study of SHR-A2102 for injection in patients with bladder cancer"


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def crf_with_cover(path):
    """封面标题居中排成三行（各行左边不对齐），第 2 页是表单。"""
    doc = pymupdf.open()
    cover = doc.new_page()
    cover.insert_text((60, 100), "A randomized, open-label", fontsize=27)
    cover.insert_text((90, 140), "study of SHR-A2102 for injection", fontsize=27)
    cover.insert_text((80, 180), "in patients with bladder cancer", fontsize=27)
    cover.insert_text((150, 260), "Blank CRF", fontsize=24)

    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 40, 496, 330), color=(0, 0, 0))   # 表格外框
    page.insert_text((110, 100), "Bladder", fontsize=10)
    page.insert_text((110, 150), "SHR-A2102 Dose", fontsize=10)
    doc.save(path)
    doc.close()
    return path


def single_form_page(path):
    """单页表单：第 1 页字号最大的是底色条上的表单名称。"""
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 40, 496, 72), color=None, fill=GREEN)
    page.insert_text((110, 60), "Adebrelimab Administration", fontsize=12)
    page.draw_rect(pymupdf.Rect(100, 72, 496, 330), color=(0, 0, 0))
    page.insert_text((110, 100), "Dose", fontsize=10)
    doc.save(path)
    doc.close()
    return path


def test_cover_title_lines_are_joined(tmp_path):
    pdf = crf_with_cover(tmp_path / "crf.pdf")
    assert cover_title(pdf) == TITLE
    lines = classify_lines(pdf)
    by_text = {line.text.strip(): line.category for line in lines}
    assert by_text["A randomized, open-label"] is C.cover
    assert by_text["Blank CRF"] is C.other
    # 跨行的术语在合成的一整段里也能找到；整词匹配照旧
    assert categories_for("open-label study of SHR-A2102", lines) == [C.cover]
    assert categories_for("Bladder", lines) == [C.variable, C.cover]
    assert categories_for("label study of SHR-A", lines) == []


def test_largest_text_on_band_is_not_cover_title(tmp_path):
    pdf = single_form_page(tmp_path / "p61.pdf")
    assert cover_title(pdf) is None
    by_text = {line.text.strip(): line.category for line in classify_lines(pdf)}
    assert by_text["Adebrelimab Administration"] is C.form


def test_fill_skips_terms_only_in_cover_title(session, tmp_path):
    pid = ensure_project(session)
    termbase.create_term(session, None, TermDraft("膀胱", "Bladder", AD.both))
    termbase.create_term(session, None, TermDraft("注射用", "injection", AD.both))
    job = TranslationJob(project_id=pid, filename="crf.pdf", direction="en2zh", translate_table_text=True,
                         auto_extract_terms=True, status="succeeded", progress=100, created_at=utcnow())
    session.add(job)
    session.commit()
    pdf = crf_with_cover(tmp_path / "crf.pdf")
    snapshot = write_csv(tmp_path / "snap.csv", ["source", "target", "tgt_lng", "termbase"], [
        [TITLE, "一项研究", "zh", "study_name"],
        ["Bladder", "膀胱", "zh", "global"],
        ["injection", "注射用", "zh", "global"],     # 只出现在封面标题里：不复制
    ])
    auto = write_csv(tmp_path / "auto.csv", ["source", "target", "tgt_lng"], [
        ["Bladder Cancer", "膀胱癌", ""],                         # 只出现在封面标题里
        ["open-label study of SHR-A2102", "SHR-A2102 开放标签研究", ""],  # 跨行，也只在封面标题里
        ["SHR-A2102", "SHR-A2102", ""],                           # 封面标题和表单里都有：只按表单里的位置分类
        ["Visit Date", "访视日期", ""],                           # 原文里找不到：照旧写一条“其他”
    ])
    result = fill_project_termbase(session, job, pdf, snapshot, auto)
    assert (result.from_global, result.auto) == (1, 2)
    rows = [(t.en, t.category, t.origin) for t in session.scalars(select(Term).where(Term.project_id == pid))]
    assert rows == [
        ("Bladder", "variable", "global"),
        ("SHR-A2102", "variable", "auto"),
        ("Visit Date", "other", "auto"),
    ]


def project(zh=None, en=None):
    return Project(code="SHR-X", code_key="shr-x", name_zh=zh, name_en=en)


def test_study_name_pair():
    p = project("一项研究", "A Study")
    assert study_name_pair(p, D.en2zh) == ("A Study", "一项研究")
    assert study_name_pair(p, D.zh2en) == ("一项研究", "A Study")
    assert study_name_pair(project("一项研究", "  "), D.en2zh) is None
    assert study_name_pair(None, D.zh2en) is None


def test_cover_title_issue():
    full = project("一项研究", TITLE)
    assert cover_title_issue(full, D.en2zh, None) is None
    # 大小写、空白不同也算对得上
    assert cover_title_issue(project("一项研究", TITLE.upper().replace(" ", "  ")), D.en2zh, TITLE) is None
    assert cover_title_issue(project("一项研究", "A randomized study"), D.en2zh, TITLE) is Issue.mismatch
    assert cover_title_issue(project(), D.en2zh, TITLE) is Issue.missing_both
    assert cover_title_issue(project(en=TITLE), D.en2zh, TITLE) is Issue.missing_zh
    assert cover_title_issue(project(zh="一项研究"), D.en2zh, TITLE) is Issue.missing_en
    zh_title = "注射用SHR-A2102 治疗膀胱癌的随机研究"
    assert cover_title_issue(project("注射用SHR-A2102治疗膀胱癌的随机研究", "A Study"), D.zh2en, zh_title) is None
    assert cover_title_issue(project("另一项研究", "A Study"), D.zh2en, zh_title) is Issue.mismatch


def test_notice_text():
    assert Issue.mismatch.notice(D.en2zh) == "封面标题未按研究名称翻译：英文研究名称与封面标题不一致"
    assert Issue.mismatch.notice(D.zh2en) == "封面标题未按研究名称翻译：中文研究名称与封面标题不一致"
    assert Issue.missing_en.notice(D.zh2en) == "封面标题未按研究名称翻译：未填写英文研究名称"
    assert Issue.missing_both.notice(D.en2zh) == "封面标题未按研究名称翻译：未填写中文和英文研究名称"
