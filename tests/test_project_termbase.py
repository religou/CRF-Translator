"""翻译成功后补全项目术语库（ADR 0004）。"""

import asyncio
import csv
from types import SimpleNamespace

import pymupdf
import pytest
from sqlalchemy import select

from backend import termbase
from backend.db import Base, make_engine, make_session_factory
from backend.enums import ApplicableDirection as AD
from backend.jobs import JobRunner, source_pdf_path
from backend.models import Term, TranslationJob, utcnow
from backend.project_termbase import fill_project_termbase
from backend.termbase import TermDraft
from helpers import ensure_project


def write_pdf(path, lines):
    """内容放在第 2 页：第 1 页字号最大的文字会被判为封面标题。"""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Cover", fontsize=30)
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 72 + 20 * i), line)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()
    return path


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def add_job(session, direction="en2zh") -> TranslationJob:
    job = TranslationJob(
        project_id=ensure_project(session), filename="crf.pdf", direction=direction, translate_table_text=True,
        auto_extract_terms=True, status="succeeded", progress=100, created_at=utcnow(),
    )
    session.add(job)
    session.commit()
    return job


def project_terms(session):
    rows = session.scalars(select(Term).where(Term.project_id.is_not(None)).order_by(Term.id))
    return [(t.zh, t.en, t.applicable_direction, t.origin, t.source_job_id) for t in rows]


def test_copies_used_global_terms_and_auto_terms(session, tmp_path):
    pid = ensure_project(session)
    termbase.create_term(session, None, TermDraft("受试者识别号", "Subject ID", AD.both, note="通用"))
    termbase.create_term(session, None, TermDraft("剂量", "Dose", AD.en2zh))
    termbase.create_term(session, None, TermDraft("未用到", "Not Used", AD.both))
    termbase.create_term(session, pid, TermDraft("访视日期（项目）", "Visit Date", AD.both))
    job = add_job(session)
    # 原文里的大小写、空白和术语不同也算用到
    pdf = write_pdf(tmp_path / "src.pdf", ["SUBJECT  ID: ____", "Dose (mg)", "Visit Date", "Start Date"])
    snapshot = write_csv(tmp_path / "snap.csv", ["source", "target", "tgt_lng", "termbase"], [
        ["Visit Date", "访视日期（项目）", "zh", "project"],
        ["Subject ID", "受试者识别号", "zh", "global"],
        ["Dose", "剂量", "zh", "global"],
        ["Not Used", "未用到", "zh", "global"],
    ])
    auto = write_csv(tmp_path / "auto.csv", ["source", "target", "tgt_lng"], [
        ["Subject ID", "受试者编号", ""],   # 原文和用到的全局术语相同：以全局译法为准，跳过
        ["Visit Date", "访视日期", ""],     # 项目术语库已有：不覆盖
        ["Start Date", "开始日期", ""],
    ])
    result = fill_project_termbase(session, job, pdf, snapshot, auto)
    assert (result.from_global, result.auto) == (2, 1)
    assert project_terms(session) == [
        ("访视日期（项目）", "Visit Date", "both", "manual", None),
        ("受试者识别号", "Subject ID", "both", "global", job.id),
        ("剂量", "Dose", "en2zh", "global", job.id),
        ("开始日期", "Start Date", "en2zh", "auto", job.id),
    ]
    copied = session.scalar(select(Term).where(Term.project_id == pid, Term.en == "Subject ID"))
    assert copied.note == "通用"

    # 再翻译一次：已有的原文都不重复写入
    assert fill_project_termbase(session, add_job(session), pdf, snapshot, auto) == type(result)(0, 0)


def test_skips_term_conflicting_in_one_direction(session, tmp_path):
    pid = ensure_project(session)
    termbase.create_term(session, None, TermDraft("不良事件", "Adverse Event", AD.both))
    # 项目里已有中译英方向原文相同的术语：双向的全局术语整条跳过，不拆开
    termbase.create_term(session, pid, TermDraft("不良事件", "AE", AD.zh2en))
    job = add_job(session)
    pdf = write_pdf(tmp_path / "src.pdf", ["Adverse Event"])
    snapshot = write_csv(tmp_path / "snap.csv", ["source", "target", "tgt_lng", "termbase"],
                         [["Adverse Event", "不良事件", "zh", "global"]])
    assert fill_project_termbase(session, job, pdf, snapshot, None).from_global == 0
    assert [t[:2] for t in project_terms(session)] == [("不良事件", "AE")]


def test_zh2en_and_old_snapshot_without_termbase_column(session, tmp_path):
    termbase.create_term(session, None, TermDraft("知情同意日期", "Informed Consent Date", AD.zh2en))
    job = add_job(session, direction="zh2en")
    pdf = write_pdf(tmp_path / "src.pdf", ["Informed Consent Date"])
    # 中文原文 PDF 难以用测试字体生成，这里只验证旧快照格式：没有 termbase 列时按全局处理
    snapshot = write_csv(tmp_path / "snap.csv", ["source", "target", "tgt_lng"],
                         [["知情同意日期", "Informed Consent Date", "en"]])
    auto = write_csv(tmp_path / "auto.csv", ["source", "target", "tgt_lng"], [["访视", "Visit", ""]])
    result = fill_project_termbase(session, job, pdf, snapshot, auto)
    # 原文“知情同意日期”不在 PDF 里，不复制；自动抽取术语按中译英写入
    assert (result.from_global, result.auto) == (0, 1)
    assert project_terms(session) == [("访视", "Visit", "zh2en", "auto", job.id)]


@pytest.fixture
def session_factory(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


async def run_job(session_factory, settings, tmp_path, fail=False):
    with session_factory() as session:
        termbase.create_term(session, None, TermDraft("受试者识别号", "Subject ID", AD.both))
        job = TranslationJob(
            project_id=ensure_project(session), filename="crf.pdf", direction="en2zh", translate_table_text=True,
            auto_extract_terms=True, status="queued", progress=0, created_at=utcnow(),
        )
        session.add(job)
        session.commit()
        job_id = job.id
    write_pdf(source_pdf_path(settings, job_id), ["Subject ID: ____", "Visit"])
    auto = write_csv(tmp_path / "auto_extracted.csv", ["source", "target", "tgt_lng"], [["Visit", "访视", "zh-CN"]])

    async def translate(settings, req):
        if fail:
            raise RuntimeError("boom")
        dual = req.output_dir / "source.zh.dual.pdf"
        dual.write_bytes(b"%PDF-1.4\n")
        yield {"type": "finish", "translate_result": SimpleNamespace(
            dual_pdf_path=dual, no_watermark_dual_pdf_path=None, auto_extracted_glossary_path=auto)}

    runner = JobRunner(session_factory, settings, translate)
    await runner.start()
    try:
        deadline = asyncio.get_running_loop().time() + 5
        while True:
            with session_factory() as session:
                if session.get(TranslationJob, job_id).status in ("succeeded", "failed") and runner.current_job_id is None:
                    break
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("等待超时")
            await asyncio.sleep(0.02)
    finally:
        await runner.stop()
    return job_id


async def test_runner_fills_project_termbase_after_success(session_factory, settings, tmp_path):
    job_id = await run_job(session_factory, settings, tmp_path)
    with session_factory() as session:
        assert project_terms(session) == [
            ("受试者识别号", "Subject ID", "both", "global", job_id),
            ("访视", "Visit", "en2zh", "auto", job_id),
        ]
        relative = session.get(TranslationJob, job_id).auto_terms_path
    assert relative == f"snapshots/job-{job_id}-auto-terms.csv"
    assert "Visit,访视" in (settings.data_dir / relative).read_text(encoding="utf-8-sig")


async def test_runner_writes_nothing_when_translation_fails(session_factory, settings, tmp_path):
    job_id = await run_job(session_factory, settings, tmp_path, fail=True)
    with session_factory() as session:
        assert session.get(TranslationJob, job_id).status == "failed"
        assert project_terms(session) == []
