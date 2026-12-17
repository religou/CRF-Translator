import asyncio
import csv
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from backend import termbase
from backend.db import Base, make_engine, make_session_factory
from backend.enums import ApplicableDirection
from backend.jobs import JobRunner, cancel_job, list_jobs, recover_interrupted
from backend.models import TranslationJob, utcnow
from backend.termbase import TermDraft
from helpers import ensure_project


@pytest.fixture
def session_factory(settings):
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
async def start_runner(session_factory, settings):
    runners = []

    async def start(translate_fn):
        runner = JobRunner(session_factory, settings, translate_fn)
        await runner.start()
        runners.append(runner)
        return runner

    yield start
    for runner in runners:
        await runner.stop()


class FakeEngine:
    """每个任务由一个 asyncio.Event 控制何时完成。"""

    def __init__(self):
        self.gates: dict[int, asyncio.Event] = {}
        self.started: list[int] = []
        self.requests = {}
        self.active = 0
        self.max_active = 0

    def gate(self, job_id: int) -> asyncio.Event:
        return self.gates.setdefault(job_id, asyncio.Event())

    async def __call__(self, settings, req):
        job_id = int(req.output_dir.name)
        self.started.append(job_id)
        self.requests[job_id] = req
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            yield {"type": "progress_update", "stage": "Translate Paragraphs", "overall_progress": 10.0}
            await self.gate(job_id).wait()
            req.output_dir.mkdir(parents=True, exist_ok=True)
            dual = req.output_dir / "source.zh.dual.pdf"
            dual.write_bytes(b"%PDF-1.4\n")
            mono = req.output_dir / "source.zh.mono.pdf"
            mono.write_bytes(b"%PDF-1.4\n")
            yield {
                "type": "finish",
                "translate_result": SimpleNamespace(
                    dual_pdf_path=dual,
                    no_watermark_dual_pdf_path=None,
                    mono_pdf_path=mono,
                    no_watermark_mono_pdf_path=None,
                    auto_extracted_glossary_path=None,
                ),
            }
        finally:
            self.active -= 1


def add_job(session_factory, direction="en2zh", filename="crf.pdf") -> int:
    with session_factory() as session:
        job = TranslationJob(
            project_id=ensure_project(session),
            filename=filename,
            direction=direction,
            translate_table_text=True,
            auto_extract_terms=False,
            status="queued",
            progress=0,
            created_at=utcnow(),
        )
        session.add(job)
        session.commit()
        return job.id


def get_job(session_factory, job_id) -> TranslationJob:
    with session_factory() as session:
        return session.get(TranslationJob, job_id)


def running_count(session_factory) -> int:
    with session_factory() as session:
        return session.scalar(
            select(func.count()).select_from(TranslationJob).where(TranslationJob.status == "running")
        )


async def wait_until(predicate, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("等待超时")
        await asyncio.sleep(0.02)


def status_is(session_factory, job_id, status):
    return lambda: get_job(session_factory, job_id).status == status


async def test_fifo_single_running(session_factory, start_runner):
    ids = [add_job(session_factory) for _ in range(3)]
    engine = FakeEngine()
    await start_runner(engine)

    await wait_until(lambda: engine.started == ids[:1])
    await wait_until(lambda: get_job(session_factory, ids[0]).progress == 10.0)
    first = get_job(session_factory, ids[0])
    assert first.status == "running" and first.stage == "Translate Paragraphs"
    with session_factory() as session:
        items, total = list_jobs(session, ensure_project(session))
    assert total == 3
    assert {job.id: pos for job, pos in items} == {ids[0]: None, ids[1]: 1, ids[2]: 2}
    assert running_count(session_factory) == 1

    for index, job_id in enumerate(ids):
        engine.gate(job_id).set()
        await wait_until(status_is(session_factory, job_id, "succeeded"))
        if index + 1 < len(ids):
            await wait_until(lambda: len(engine.started) == index + 2)
            assert running_count(session_factory) == 1

    assert engine.started == ids
    assert engine.max_active == 1
    done = get_job(session_factory, ids[0])
    assert done.progress == 100
    assert done.dual_pdf_path == f"jobs/{ids[0]}/source.zh.dual.pdf"
    assert done.mono_pdf_path == f"jobs/{ids[0]}/source.zh.mono.pdf"
    assert done.finished_at is not None


async def test_queue_survives_database_error(session_factory, settings, monkeypatch):
    monkeypatch.setattr("backend.jobs.LOOP_ERROR_BACKOFF_SECONDS", 0.01)
    job_id = add_job(session_factory)
    engine = FakeEngine()
    engine.gate(job_id).set()
    runner = JobRunner(session_factory, settings, engine)
    real_claim = runner._claim_next
    failures = []

    def flaky_claim():
        if not failures:
            failures.append(1)
            raise OperationalError("SELECT 1", {}, Exception("MySQL server has gone away"))
        return real_claim()

    runner._claim_next = flaky_claim
    await runner.start()
    try:
        await wait_until(status_is(session_factory, job_id, "succeeded"))
        assert failures == [1]
    finally:
        await runner.stop()


async def test_cancel_queued_job_never_runs(session_factory, start_runner):
    first, second = add_job(session_factory), add_job(session_factory)
    engine = FakeEngine()
    runner = await start_runner(engine)
    await wait_until(lambda: engine.started == [first])

    with session_factory() as session:
        assert cancel_job(session, runner, second).status == "cancelled"
    engine.gate(first).set()
    await wait_until(status_is(session_factory, first, "succeeded"))
    await asyncio.sleep(0.2)

    assert engine.started == [first]
    cancelled = get_job(session_factory, second)
    assert cancelled.status == "cancelled"
    assert cancelled.started_at is None and cancelled.finished_at is not None


async def test_cancel_running_job_then_next_starts(session_factory, start_runner):
    first, second = add_job(session_factory), add_job(session_factory)
    engine = FakeEngine()
    runner = await start_runner(engine)
    await wait_until(lambda: engine.started == [first])

    with session_factory() as session:
        assert cancel_job(session, runner, first).status == "running"
    await wait_until(status_is(session_factory, first, "cancelled"))
    await wait_until(lambda: engine.started == [first, second])
    assert engine.active == 1

    engine.gate(second).set()
    await wait_until(status_is(session_factory, second, "succeeded"))
    with session_factory() as session, pytest.raises(HTTPException) as info:
        cancel_job(session, runner, first)
    assert info.value.status_code == 409
    assert info.value.detail == "翻译任务已结束，无法取消"


async def test_stop_keeps_running_then_recover_marks_failed(session_factory, start_runner):
    first, second = add_job(session_factory), add_job(session_factory)
    engine = FakeEngine()
    runner = await start_runner(engine)
    await wait_until(lambda: engine.started == [first])

    await runner.stop()
    assert engine.active == 0
    assert get_job(session_factory, first).status == "running"
    assert get_job(session_factory, second).status == "queued"

    with session_factory() as session:
        assert recover_interrupted(session) == 1
    failed = get_job(session_factory, first)
    assert failed.status == "failed"
    assert failed.error_message == "服务重启中断"
    assert failed.finished_at is not None
    assert get_job(session_factory, second).status == "queued"


async def test_scanned_pdf_reason(session_factory, start_runner):
    job_id = add_job(session_factory)

    async def scanned(settings, req):
        yield {
            "type": "error",
            "error": "Babeldoc translation error: ScannedPDFError",
            "error_type": "BabeldocError",
            "details": "ScannedPDFError",
        }
        raise RuntimeError("Babeldoc translation error")

    await start_runner(scanned)
    await wait_until(status_is(session_factory, job_id, "failed"))
    assert get_job(session_factory, job_id).error_message == "该文件为扫描件，暂不支持"


async def test_snapshot_taken_at_start(session_factory, start_runner, settings):
    with session_factory() as session:
        subject = termbase.create_term(
            session, None, TermDraft("受试者识别号", "Subject ID", ApplicableDirection.both)
        )
        termbase.create_term(session, None, TermDraft("不良事件", "Adverse Event", ApplicableDirection.en2zh))
        termbase.create_term(session, None, TermDraft("访视日期", "Visit Date", ApplicableDirection.zh2en))
    en_job = add_job(session_factory, "en2zh")
    engine = FakeEngine()
    await start_runner(engine)
    await wait_until(lambda: engine.started == [en_job])

    path = settings.data_dir / "snapshots" / f"job-{en_job}.csv"
    expected = [
        ["source", "target", "tgt_lng", "termbase"],
        ["Subject ID", "受试者识别号", "zh", "global"],
        ["Adverse Event", "不良事件", "zh", "global"],
    ]
    with path.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == expected
    assert get_job(session_factory, en_job).snapshot_path == f"snapshots/job-{en_job}.csv"
    assert engine.requests[en_job].glossary_csv == path

    with session_factory() as session:
        termbase.update_term(
            session, None, subject.id, TermDraft("受试者编号", "Subject Number", ApplicableDirection.both)
        )
    with path.open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.reader(f)) == expected
    engine.gate(en_job).set()
    await wait_until(status_is(session_factory, en_job, "succeeded"))


async def test_empty_snapshot_passes_no_glossary(session_factory, start_runner, settings):
    job_id = add_job(session_factory, "zh2en")
    engine = FakeEngine()
    await start_runner(engine)
    await wait_until(lambda: engine.started == [job_id])

    path = settings.data_dir / "snapshots" / f"job-{job_id}.csv"
    assert path.read_text(encoding="utf-8-sig").splitlines() == ["source,target,tgt_lng,termbase"]
    assert engine.requests[job_id].glossary_csv is None
    engine.gate(job_id).set()
    await wait_until(status_is(session_factory, job_id, "succeeded"))
