import shutil
import time
from types import SimpleNamespace
from urllib.parse import quote

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.db import Base
from backend.main import UploadSizeLimitMiddleware, create_app
from backend.models import TranslationJob, utcnow
from helpers import ensure_project

JOBS = "/api/projects/1/jobs"


async def instant_translate(settings, req):
    req.output_dir.mkdir(parents=True, exist_ok=True)
    dual = req.output_dir / "source.zh.dual.pdf"
    dual.write_bytes(req.input_pdf.read_bytes())
    mono = req.output_dir / "source.zh.mono.pdf"
    mono.write_bytes(b"%PDF-1.4 mono\n")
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


@pytest.fixture
def app(settings):
    app = create_app(settings, translate_fn=instant_translate)
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        ensure_project(session)
    yield app
    app.state.engine.dispose()


@pytest.fixture
def pdf_bytes():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Subject ID: ____")
    data = doc.tobytes()
    doc.close()
    return data


def upload(client, data, filename="crf.pdf", direction="en2zh", **form):
    return client.post(
        JOBS,
        files={"file": (filename, data, "application/pdf")},
        data={"direction": direction, **form},
    )


def wait_status(client, job_id, status, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] == status:
            return job
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 未变为 {status}")


def test_rejects_non_pdf(client, settings, pdf_bytes):
    resp = upload(client, b"hello", filename="notes.txt")
    assert resp.status_code == 415
    assert resp.json()["detail"] == "只接受 PDF 文件"
    assert upload(client, b"hello, not a pdf", filename="fake.pdf").status_code == 415
    assert list((settings.data_dir / "tmp").iterdir()) == []
    assert client.get(JOBS).json()["total"] == 0


def test_rejects_too_large(client, settings):
    settings.max_upload_mb = 1
    resp = upload(client, b"%PDF-" + b"0" * (2 * 1024 * 1024))
    assert resp.status_code == 413
    assert resp.json()["detail"] == "文件超过 1 MB 上限"
    assert list((settings.data_dir / "tmp").iterdir()) == []


async def test_size_limit_middleware_rejects_before_reading_body(settings):
    settings.max_upload_mb = 1
    reached = []

    async def endpoint(scope, receive, send):
        reached.append(scope["path"])

    middleware = UploadSizeLimitMiddleware(endpoint, settings)
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        raise AssertionError("不应读取请求体")

    def scope(path, length):
        headers = [(b"content-length", str(length).encode())]
        return {"type": "http", "method": "POST", "path": path, "headers": headers}

    too_large = 3 * 1024 * 1024
    await middleware(scope(JOBS, too_large), receive, send)
    assert reached == []
    assert sent[0]["status"] == 413
    assert "文件超过 1 MB 上限".encode() in sent[1]["body"]

    await middleware(scope(JOBS, 1024), receive, send)
    await middleware(scope("/api/terms/import", too_large), receive, send)
    assert reached == [JOBS, "/api/terms/import"]


def test_direction_required(client, pdf_bytes):
    resp = client.post(JOBS, files={"file": ("crf.pdf", pdf_bytes, "application/pdf")})
    assert resp.status_code == 422


def test_upload_translate_and_download(client, settings, pdf_bytes):
    client.post("/api/terms", json={"zh": "受试者识别号", "en": "Subject ID"})
    resp = upload(client, pdf_bytes, filename="样例 CRF.pdf", translate_table_text="false")
    assert resp.status_code == 201
    created = resp.json()
    assert created["status"] == "queued"
    assert created["status_label"] == "排队中"
    assert created["direction_label"] == "英译中"
    assert created["translate_table_text"] is False
    assert created["auto_extract_terms"] is False
    assert (settings.data_dir / "jobs" / str(created["id"]) / "source.pdf").read_bytes() == pdf_bytes

    job = wait_status(client, created["id"], "succeeded")
    assert job["progress"] == 100
    assert job["has_dual_pdf"] is True and job["has_snapshot"] is True
    assert job["has_mono_pdf"] is True
    assert job["files_purged"] is False

    dual = client.get(f"/api/jobs/{job['id']}/dual")
    assert dual.status_code == 200
    assert dual.headers["content-type"] == "application/pdf"
    assert quote("样例 CRF-双语对照.pdf") in dual.headers["content-disposition"]
    assert dual.content == pdf_bytes

    mono = client.get(f"/api/jobs/{job['id']}/mono")
    assert mono.status_code == 200
    assert mono.headers["content-type"] == "application/pdf"
    assert quote("样例 CRF-纯译文.pdf") in mono.headers["content-disposition"]
    assert mono.content == b"%PDF-1.4 mono\n"

    snapshot = client.get(f"/api/jobs/{job['id']}/snapshot")
    assert snapshot.status_code == 200
    assert snapshot.headers["content-type"].startswith("text/csv")
    assert quote("样例 CRF-术语快照.csv") in snapshot.headers["content-disposition"]
    assert snapshot.content.decode("utf-8-sig").splitlines() == [
        "source,target,tgt_lng,termbase",
        "Subject ID,受试者识别号,zh,global",
    ]


def test_snapshot_merges_project_termbase(client, pdf_bytes):
    client.post("/api/terms", json={"zh": "受试者识别号", "en": "Subject ID"})
    client.post("/api/terms", json={"zh": "不良事件", "en": "Adverse Event"})
    client.post("/api/projects/1/terms", json={"zh": "受试者编号", "en": "Subject ID"})
    job = upload(client, pdf_bytes).json()
    wait_status(client, job["id"], "succeeded")
    snapshot = client.get(f"/api/jobs/{job['id']}/snapshot")
    assert snapshot.content.decode("utf-8-sig").splitlines() == [
        "source,target,tgt_lng,termbase",
        "Subject ID,受试者编号,zh,project",
        "Adverse Event,不良事件,zh,global",
    ]


def test_jobs_are_listed_per_project(client, pdf_bytes):
    other = client.post("/api/projects", json={"code": "SHR-OTHER"}).json()["id"]
    upload(client, pdf_bytes, filename="mine.pdf")
    resp = client.post(
        f"/api/projects/{other}/jobs",
        files={"file": ("theirs.pdf", pdf_bytes, "application/pdf")},
        data={"direction": "en2zh"},
    )
    assert resp.status_code == 201 and resp.json()["project_id"] == other
    assert [j["filename"] for j in client.get(JOBS).json()["items"]] == ["mine.pdf"]
    assert client.post(
        "/api/projects/999/jobs", files={"file": ("x.pdf", pdf_bytes, "application/pdf")}, data={"direction": "en2zh"}
    ).status_code == 404


def test_search_by_filename(client, pdf_bytes):
    upload(client, pdf_bytes, filename="alpha.pdf")
    upload(client, pdf_bytes, filename="beta.pdf")
    page = client.get(JOBS, params={"q": "alph"}).json()
    assert page["total"] == 1
    assert page["items"][0]["filename"] == "alpha.pdf"
    assert [item["filename"] for item in client.get(JOBS).json()["items"]] == [
        "beta.pdf",
        "alpha.pdf",
    ]


def test_not_found(client):
    assert client.get("/api/jobs/999").status_code == 404
    assert client.post("/api/jobs/999/cancel").status_code == 404
    assert client.get("/api/jobs/999/dual").status_code == 404
    assert client.get("/api/jobs/999/mono").status_code == 404


def test_retry_and_purged(client, app, settings, pdf_bytes):
    original = upload(client, pdf_bytes, direction="zh2en", auto_extract_terms="true").json()
    wait_status(client, original["id"], "succeeded")

    resp = client.post(f"/api/jobs/{original['id']}/retry")
    assert resp.status_code == 201
    retried = resp.json()
    assert retried["id"] != original["id"]
    assert retried["direction"] == "zh2en" and retried["auto_extract_terms"] is True
    assert (settings.data_dir / "jobs" / str(retried["id"]) / "source.pdf").read_bytes() == pdf_bytes
    with app.state.session_factory() as session:
        assert session.get(TranslationJob, retried["id"]).retry_of_job_id == original["id"]
    wait_status(client, retried["id"], "succeeded")

    shutil.rmtree(settings.data_dir / "jobs" / str(original["id"]))
    with app.state.session_factory() as session:
        session.get(TranslationJob, original["id"]).files_purged_at = utcnow()
        session.commit()
    resp = client.post(f"/api/jobs/{original['id']}/retry")
    assert resp.status_code == 410
    assert resp.json()["detail"] == "原文件已超过保留期限被清理，请重新上传"
    resp = client.get(f"/api/jobs/{original['id']}/dual")
    assert resp.status_code == 410
    assert resp.json()["detail"] == "文件已超过保留期限被清理"
    assert client.get(f"/api/jobs/{original['id']}/mono").status_code == 410
    assert client.get(f"/api/jobs/{original['id']}/snapshot").status_code == 200
    assert client.post(f"/api/jobs/{original['id']}/cancel").status_code == 409
