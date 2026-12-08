from datetime import timedelta

from app.cleanup import purge_expired_files
from app.models import TranslationJob, utcnow


def add_job(session, settings, status, age_days):
    job = TranslationJob(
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
