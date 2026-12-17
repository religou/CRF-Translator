import os
import time
from datetime import timedelta

from backend.cleanup import purge_expired_files, purge_stale_uploads
from backend.models import TranslationJob, utcnow
from helpers import ensure_project


def add_job(session, settings, status, age_days):
    job = TranslationJob(
        project_id=ensure_project(session),
        filename="crf.pdf",
        direction="en2zh",
        translate_table_text=True,
        auto_extract_terms=False,
        status=status,
        progress=0,
        created_at=utcnow() - timedelta(days=age_days),
    )
    session.add(job)
    session.commit()
    job_dir = settings.data_dir / "jobs" / str(job.id)
    job_dir.mkdir(parents=True)
    (job_dir / "source.pdf").write_bytes(b"%PDF-1.4\n")
    snapshot = settings.data_dir / "snapshots" / f"job-{job.id}.csv"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text("source,target,tgt_lng\n", encoding="utf-8-sig")
    return job, job_dir, snapshot


def test_purge_expired_files(session, settings):
    expired, expired_dir, expired_snapshot = add_job(session, settings, "succeeded", 31)
    queued, queued_dir, _ = add_job(session, settings, "queued", 40)
    running, running_dir, _ = add_job(session, settings, "running", 40)
    recent, recent_dir, _ = add_job(session, settings, "failed", 29)

    now = utcnow()
    assert purge_expired_files(session, settings, now) == 1

    assert not expired_dir.exists()
    assert expired_snapshot.exists()
    session.refresh(expired)
    assert expired.files_purged_at == now
    for job, job_dir in ((queued, queued_dir), (running, running_dir), (recent, recent_dir)):
        assert job_dir.exists()
        session.refresh(job)
        assert job.files_purged_at is None

    assert purge_expired_files(session, settings, now) == 0


def test_purge_stale_uploads(settings):
    tmp = settings.data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    now = time.time()
    stale, fresh, other = tmp / "old.part", tmp / "new.part", tmp / "keep.txt"
    for path in (stale, fresh, other):
        path.write_bytes(b"x")
    two_days_ago = now - 2 * 24 * 3600
    os.utime(stale, (two_days_ago, two_days_ago))
    os.utime(other, (two_days_ago, two_days_ago))

    assert purge_stale_uploads(settings, now) == 1
    assert not stale.exists()
    assert fresh.exists() and other.exists()
