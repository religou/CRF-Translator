"""按术语翻译的整个翻译任务（ADR 0007）：抽取、定译法、本机翻译服务拼译文、术语清单、补全项目术语库、失败处理。"""

import asyncio
import csv
import json
import time
from io import BytesIO
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from backend import termbase
from backend.db import Base, make_engine, make_session_factory
from backend.enums import ApplicableDirection as AD
from backend.enums import TermCategory as C
from backend.hr_translate import TranslateApiError
from backend.jobs import JobRunner, source_pdf_path
from backend.main import create_app
from backend.models import Term, TranslationJob, utcnow
from backend.termbase import TermDraft
from helpers import ensure_project

GREEN = (0.56, 0.74, 0.56)


def crf_bytes():
    doc = pymupdf.open()
    cover = doc.new_page()
    cover.insert_text((60, 100), "A Phase III Study of X", fontsize=27)
    cover.insert_text((150, 200), "Blank CRF", fontsize=20)
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(100, 40, 496, 72), color=None, fill=GREEN)
    page.insert_text((110, 60), "Laboratory Tests", fontsize=10)
    page.draw_rect(pymupdf.Rect(100, 72, 496, 300), color=(0, 0, 0))
    page.insert_text((110, 100), "Exam Date", fontsize=10)
    page.insert_text((110, 130), "Myoglobin", fontsize=10)
    page.insert_text((110, 160), "Done?", fontsize=10)
    page.insert_text((260, 160), "○ Yes ○ Other", fontsize=10, fontname="china-s")
    data = doc.tobytes()
    doc.close()
    return data


# BabelDOC 会发出的文本块（模拟），其中一块拼不出来：要整段翻译；带公式占位的整段不写进项目术语库
BLOCKS = ["A Phase III Study of X", "Blank CRF", "Laboratory Tests", "Exam Date", "Myoglobin", "Done?",
          "○ Yes ○ Other", "Myoglobin Level", "CPS{v1}"]


class FakeApiClient:
    instances = []

    def __init__(self, fail_on=()):
        self.calls = []
        self.closed = False
        self.fail_on = set(fail_on)
        FakeApiClient.instances.append(self)

    def translate(self, text, direction):
        self.calls.append(text)
        if text in self.fail_on or "*" in self.fail_on:
            raise TranslateApiError("翻译接口调用失败")
        return f"译:{text}"

    def close(self):
        self.closed = True


class FakeEngine:
    """模拟 pdf2zh：把文本块发给本机翻译服务，记下请求参数和译文，再产出 PDF。"""

    def __init__(self):
        self.requests = []
        self.outputs = {}

    async def __call__(self, settings, req):
        self.requests.append(req)
        items = [{"id": i, "input": t, "layout_label": "fallback_line"} for i, t in enumerate(BLOCKS)]
        prompt = "## Here is the input:\n\n" + json.dumps(items)
        resp = await asyncio.to_thread(
            httpx.post, f"{req.engine_base_url}/chat/completions",
            json={"model": "x", "messages": [{"role": "user", "content": prompt}]},
            headers={"Authorization": f"Bearer {req.engine_api_key}"}, timeout=30,
        )
        content = resp.json()["choices"][0]["message"]["content"]
        self.outputs.update({BLOCKS[o["id"]]: o["output"] for o in json.loads(content)})
        req.output_dir.mkdir(parents=True, exist_ok=True)
        dual = req.output_dir / "source.zh.dual.pdf"
        dual.write_bytes(b"%PDF-1.4\n")
        mono = req.output_dir / "source.zh.mono.pdf"
        mono.write_bytes(b"%PDF-1.4\n")
        yield {"type": "finish", "translate_result": SimpleNamespace(
            dual_pdf_path=dual, no_watermark_dual_pdf_path=None, mono_pdf_path=mono,
            no_watermark_mono_pdf_path=None, auto_extracted_glossary_path=None)}


@pytest.fixture
def term_settings(settings):
    settings.translate_mode = "term"
    return settings


@pytest.fixture
def session_factory(term_settings):
    engine = make_engine(term_settings.database_url)
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()


def seed(session_factory):
    with session_factory() as session:
        pid = ensure_project(session)
        termbase.create_term(session, None, TermDraft("检查日期", "Exam Date", AD.both, category=C.variable))
        termbase.create_term(session, pid, TermDraft("是", "Yes", AD.both, category=C.option))
        return pid


async def run_job(session_factory, settings, client_factory, engine=None):
    engine = engine or FakeEngine()
    with session_factory() as session:
        job = TranslationJob(project_id=ensure_project(session), filename="crf.pdf", direction="en2zh",
                             translate_table_text=True, auto_extract_terms=False, status="queued", progress=0,
                             created_at=utcnow())
        session.add(job)
        session.commit()
        job_id = job.id
    path = source_pdf_path(settings, job_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(crf_bytes())
    runner = JobRunner(session_factory, settings, engine, client_factory)
    await runner.start()
    try:
        deadline = time.monotonic() + 15
        while True:
            with session_factory() as session:
                job = session.get(TranslationJob, job_id)
                if job.status in ("succeeded", "failed") and runner.current_job_id is None:
                    break
            if time.monotonic() > deadline:
                raise AssertionError("等待超时")
            await asyncio.sleep(0.05)
    finally:
        await runner.stop()
    return job, engine


async def test_term_mode_job(session_factory, term_settings):
    pid = seed(session_factory)
    FakeApiClient.instances.clear()
    job, engine = await run_job(session_factory, term_settings, lambda s: FakeApiClient())
    assert job.status == "succeeded", job.error_message
    (req,) = engine.requests
    assert req.glossary_csv is None and req.auto_extract_terms is False and req.ignore_cache is True
    assert req.engine_base_url.startswith("http://127.0.0.1:")
    # 译文由各项的译法拼成；拼不出来的整段交给翻译接口
    assert engine.outputs == {
        "A Phase III Study of X": "译:A Phase III Study of X", "Blank CRF": "译:Blank CRF",
        "Laboratory Tests": "译:Laboratory Tests", "Exam Date": "检查日期", "Myoglobin": "译:Myoglobin",
        "Done?": "译:Done?", "○ Yes ○ Other": "○ 是 ○ 译:Other", "Myoglobin Level": "译:Myoglobin Level",
        "CPS{v1}": "译:CPS{v1}",
    }
    (client,) = FakeApiClient.instances
    assert sorted(client.calls) == sorted(["A Phase III Study of X", "Blank CRF", "Laboratory Tests", "Myoglobin",
                                           "Done?", "Other", "Myoglobin Level", "CPS{v1}"])
    assert client.closed

    # 术语清单
    with (term_settings.data_dir / job.term_list_path).open(encoding="utf-8-sig", newline="") as f:
        rows = {(r["分类"], r["原文"]): r for r in csv.DictReader(f)}
    assert rows[("变量名称", "Exam Date")]["出处"] == "全局术语库"
    assert rows[("选项", "Yes")]["出处"] == "项目术语库"
    assert (rows[("封面标题", "A Phase III Study of X")]["出处"], rows[("变量名称", "Myoglobin")]["出现页码"]) == (
        "AI翻译", "2")
    assert rows[("其他", "Myoglobin Level")]["说明"] == rows[("其他", "CPS{v1}")]["说明"] == "没能按项切开，整段翻译"

    # 项目术语库：全局复制、AI翻译写入（包括其他类、封面标题、整段翻译的文字），项目里已有的不重复
    with session_factory() as session:
        terms = {(t.en, t.category): (t.zh, t.origin, t.applicable_direction, t.source_job_id)
                 for t in session.scalars(select(Term).where(Term.project_id == pid))}
    assert terms[("Exam Date", "variable")] == ("检查日期", "global", "both", job.id)
    assert terms[("Myoglobin", "variable")] == ("译:Myoglobin", "auto", "en2zh", job.id)
    assert terms[("A Phase III Study of X", "cover")][1] == "auto"
    assert terms[("Blank CRF", "other")][1] == "auto"
    assert terms[("Myoglobin Level", "other")][1] == "auto"
    assert terms[("Yes", "option")][1] == "manual"
    assert len(terms) == 9


async def test_api_failure_fails_job(session_factory, term_settings):
    pid = seed(session_factory)
    job, engine = await run_job(session_factory, term_settings, lambda s: FakeApiClient(fail_on={"*"}))
    assert (job.status, job.error_message) == ("failed", "翻译接口调用失败")
    assert engine.requests == []
    # 定好译法以后、拼文本块时才失败：同样判为失败，不写项目术语库
    job, engine = await run_job(session_factory, term_settings, lambda s: FakeApiClient(fail_on={"Myoglobin Level"}))
    assert (job.status, job.error_message, job.term_list_path) == ("failed", "翻译接口调用失败", None)
    with session_factory() as session:
        assert [t.en for t in session.scalars(select(Term).where(Term.project_id == pid))] == ["Yes"]


async def test_login_failure_message(session_factory, term_settings):
    seed(session_factory)

    class LoginFails(FakeApiClient):
        def translate(self, text, direction):
            raise TranslateApiError("翻译接口登录失败：HTTP 200，code 1002，账号或密码不正确")

    job, _ = await run_job(session_factory, term_settings, lambda s: LoginFails())
    assert (job.status, job.error_message) == ("failed", "翻译接口登录失败，请检查账号配置")


def test_upload_and_download_term_list(term_settings):
    app = create_app(term_settings, translate_fn=FakeEngine(), translate_api_factory=lambda s: FakeApiClient())
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        ensure_project(session)
    with TestClient(app) as client:
        resp = client.post("/api/projects/1/jobs", files={"file": ("crf.pdf", crf_bytes(), "application/pdf")},
                           data={"direction": "en2zh"})
        assert resp.status_code == 201 and resp.json()["auto_extract_terms"] is False
        job_id = resp.json()["id"]
        deadline = time.monotonic() + 15
        # 任务先标为已完成，紧接着才写术语清单：等两者都好了再检查
        while not ((job := client.get(f"/api/jobs/{job_id}").json())["status"] == "succeeded" and job["has_term_list"]):
            assert job["status"] != "failed", job["error_message"]
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert job["has_term_list"] is True
        resp = client.get(f"/api/jobs/{job_id}/term-list")
        assert resp.status_code == 200
        sheet = load_workbook(BytesIO(resp.content)).active
        assert [c.value for c in sheet[1]] == ["分类", "原文", "译文", "出处", "出现次数", "出现页码", "说明"]
        assert client.get("/api/jobs/999/term-list").status_code == 404
    app.state.engine.dispose()
