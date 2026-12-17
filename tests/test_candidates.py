import asyncio
import csv
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from backend import termbase
from backend.candidates import import_auto_extracted
from backend.db import Base, make_engine, make_session_factory
from backend.enums import ApplicableDirection
from backend.jobs import JobRunner
from backend.models import CandidateTerm, Term, TranslationJob, utcnow
from backend.termbase import TermDraft
from helpers import ensure_project


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["source", "target", "tgt_lng"])
        writer.writerows(rows)
    return path


def make_job(session, direction="en2zh", auto_extract_terms=True, filename="crf.pdf") -> TranslationJob:
    job = TranslationJob(
        project_id=ensure_project(session),
        filename=filename,
        direction=direction,
        translate_table_text=True,
        auto_extract_terms=auto_extract_terms,
        status="succeeded",
        progress=100,
        created_at=utcnow(),
    )
    session.add(job)
    session.commit()
    return job


def add_term(session, zh, en, direction=ApplicableDirection.both, project_id=None) -> Term:
    """project_id 为 None 时加到全局术语库。"""
    return termbase.create_term(session, project_id, TermDraft(zh=zh, en=en, applicable_direction=direction))


def add_candidate(session, zh, en, job=None) -> int:
    candidate = CandidateTerm(
        project_id=ensure_project(session),
        zh=zh,
        en=en,
        zh_key=termbase.normalize_key(zh),
        en_key=termbase.normalize_key(en),
        source_job_id=job.id if job else None,
        created_at=utcnow(),
    )
    session.add(candidate)
    session.commit()
    return candidate.id


def candidate_pairs(session):
    return [(c.zh, c.en) for c in session.scalars(select(CandidateTerm).order_by(CandidateTerm.id))]


def test_import_skips_existing_and_duplicates(session, tmp_path):
    job = make_job(session)
    add_term(session, "不良事件", "Adverse Event")
    add_candidate(session, "受试者", "Subject")
    path = write_csv(
        tmp_path / "auto.csv",
        [
            ["adverse  event", "不良事件", "zh-CN"],  # 已在术语库（大小写/空白差异）
            [" SUBJECT ", "受试者", "zh-CN"],  # 已在待审核列表
            ["Visit", "访视", "zh-CN"],
            ["visit", " 访视 ", "zh-CN"],  # 同文件重复
            ["Visit", "随访", "zh-CN"],  # 组合不同，保留
            ["", "空", "zh-CN"],
            ["Blank", "  ", "zh-CN"],
        ],
    )
    assert import_auto_extracted(session, job, path) == 2
    assert candidate_pairs(session) == [("受试者", "Subject"), ("访视", "Visit"), ("随访", "Visit")]
    imported = session.scalars(select(CandidateTerm).where(CandidateTerm.source_job_id == job.id)).all()
    assert len(imported) == 2


def test_import_zh2en_swaps_columns(session, tmp_path):
    job = make_job(session, direction="zh2en")
    path = write_csv(tmp_path / "auto.csv", [["知情同意书", "Informed Consent Form", "en"]])
    assert import_auto_extracted(session, job, path) == 1
    candidate = session.scalars(select(CandidateTerm)).one()
    assert (candidate.zh, candidate.en, candidate.source_job_id) == ("知情同意书", "Informed Consent Form", job.id)


def test_list_candidates_with_source_filename(client, session):
    job = make_job(session, filename="样例.pdf")
    first = add_candidate(session, "访视", "Visit", job)
    add_candidate(session, "受试者", "Subject")
    body = client.get("/api/projects/1/candidates").json()
    assert body["total"] == 2
    assert [i["id"] for i in body["items"]][0] == first
    assert body["items"][0]["source_filename"] == "样例.pdf"
    assert body["items"][1]["source_filename"] is None
    assert client.get("/api/projects/1/candidates", params={"q": "subj"}).json()["total"] == 1


def test_approve_single_defaults_to_both(client, session):
    cid = add_candidate(session, "访视", "Visit")
    resp = client.post("/api/projects/1/candidates/approve", json={"items": [{"id": cid}]})
    assert resp.status_code == 200
    assert resp.json() == {"approved": [cid], "conflicts": [], "missing": []}
    term = session.scalars(select(Term)).one()
    assert (term.zh, term.en, term.applicable_direction) == ("访视", "Visit", "both")
    assert (term.zh_key, term.en_key) == ("访视", "visit")
    assert session.get(CandidateTerm, cid) is None


def test_approve_with_edited_zh(client, session):
    cid = add_candidate(session, "访问", "Visit")
    resp = client.post(
        "/api/projects/1/candidates/approve",
        json={"items": [{"id": cid, "zh": " 访视 ", "applicable_direction": "en2zh", "note": "CRF"}]},
    )
    assert resp.json()["approved"] == [cid]
    term = session.scalars(select(Term)).one()
    assert (term.zh, term.en, term.applicable_direction, term.note) == ("访视", "Visit", "en2zh", "CRF")


def test_approve_conflict_keeps_candidate(client, session):
    existing = add_term(session, "不良事件", "Adverse Event", project_id=ensure_project(session))
    cid = add_candidate(session, "不良反应", "adverse event")
    body = client.post("/api/projects/1/candidates/approve", json={"items": [{"id": cid}]}).json()
    assert body["approved"] == []
    assert len(body["conflicts"]) == 1
    entry = body["conflicts"][0]
    assert entry["id"] == cid
    assert entry["conflicts"][0]["direction"] == "en2zh"
    assert entry["conflicts"][0]["conflict_with"]["term_id"] == existing.id
    session.expire_all()
    assert session.get(CandidateTerm, cid) is not None
    assert len(session.scalars(select(Term)).all()) == 1


def test_batch_one_conflict_others_approved(client, session):
    add_term(session, "不良事件", "Adverse Event", project_id=ensure_project(session))
    ok1 = add_candidate(session, "访视", "Visit")
    bad = add_candidate(session, "不良反应", "Adverse Event")
    ok2 = add_candidate(session, "受试者", "Subject")
    body = client.post(
        "/api/projects/1/candidates/approve", json={"items": [{"id": ok1}, {"id": bad}, {"id": ok2}, {"id": 9999}]}
    ).json()
    assert body["approved"] == [ok1, ok2]
    assert [c["id"] for c in body["conflicts"]] == [bad]
    assert body["missing"] == [9999]


def test_batch_second_with_same_en_conflicts(client, session):
    first = add_candidate(session, "访视", "Visit")
    second = add_candidate(session, "随访", "visit")
    body = client.post("/api/projects/1/candidates/approve", json={"items": [{"id": first}, {"id": second}]}).json()
    assert body["approved"] == [first]
    assert [c["id"] for c in body["conflicts"]] == [second]
    assert body["conflicts"][0]["conflicts"][0]["conflict_with"]["en"] == "Visit"


def test_reject_deletes_candidates(client, session):
    a = add_candidate(session, "访视", "Visit")
    b = add_candidate(session, "受试者", "Subject")
    assert client.post("/api/projects/1/candidates/reject", json={"ids": [a, 9999]}).json() == {"rejected": 1}
    session.expire_all()
    assert session.get(CandidateTerm, a) is None
    assert session.get(CandidateTerm, b) is not None


@pytest.fixture
def session_factory(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


def queue_job(session_factory, auto_extract_terms) -> int:
    with session_factory() as session:
        job = TranslationJob(
            project_id=ensure_project(session),
            filename="crf.pdf",
            direction="en2zh",
            translate_table_text=True,
            auto_extract_terms=auto_extract_terms,
            status="queued",
            progress=0,
            created_at=utcnow(),
        )
        session.add(job)
        session.commit()
        return job.id


def fake_engine_with_glossary(tmp_path):
    glossary = write_csv(tmp_path / "auto_extracted.csv", [["Visit", "访视", "zh-CN"]])

    async def translate(settings, req):
        req.output_dir.mkdir(parents=True, exist_ok=True)
        dual = req.output_dir / "source.zh.dual.pdf"
        dual.write_bytes(b"%PDF-1.4\n")
        yield {
            "type": "finish",
            "translate_result": SimpleNamespace(
                dual_pdf_path=dual,
                no_watermark_dual_pdf_path=None,
                auto_extracted_glossary_path=glossary,
            ),
        }

    return translate


async def run_one(session_factory, settings, tmp_path, auto_extract_terms):
    job_id = queue_job(session_factory, auto_extract_terms)
    runner = JobRunner(session_factory, settings, fake_engine_with_glossary(tmp_path))
    await runner.start()
    try:
        deadline = asyncio.get_running_loop().time() + 5
        while True:
            with session_factory() as session:
                if session.get(TranslationJob, job_id).status == "succeeded" and runner.current_job_id is None:
                    break
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("等待超时")
            await asyncio.sleep(0.02)
    finally:
        await runner.stop()
    with session_factory() as session:
        return job_id, list(session.scalars(select(CandidateTerm)))


async def test_runner_imports_candidates_when_enabled(session_factory, settings, tmp_path):
    job_id, candidates = await run_one(session_factory, settings, tmp_path, True)
    assert [(c.zh, c.en, c.source_job_id) for c in candidates] == [("访视", "Visit", job_id)]
    # 自动抽取的术语表随任务存档在快照目录，不随保留期清理
    with session_factory() as session:
        relative = session.get(TranslationJob, job_id).auto_terms_path
    assert relative == f"snapshots/job-{job_id}-auto-terms.csv"
    assert "Visit,访视" in (settings.data_dir / relative).read_text(encoding="utf-8-sig")


async def test_runner_skips_import_when_disabled(session_factory, settings, tmp_path):
    _, candidates = await run_one(session_factory, settings, tmp_path, False)
    assert candidates == []
