"""文件保留期清理：删除超过保留期限的翻译任务文件（原文件与双语对照 PDF）。术语快照永久保留。"""
import asyncio
import logging
import shutil
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppSettings
from app.enums import JobStatus
from app.jobs import job_dir
from app.models import TranslationJob, utcnow

logger = logging.getLogger(__name__)

CLEANUP_INTERVAL_SECONDS = 3600


def purge_expired_files(session: Session, settings: AppSettings, now: datetime) -> int:
    cutoff = now - timedelta(days=settings.file_retention_days)
    jobs = session.scalars(
        select(TranslationJob).where(
            TranslationJob.created_at < cutoff,
            TranslationJob.status.not_in([JobStatus.queued.value, JobStatus.running.value]),
            TranslationJob.files_purged_at.is_(None),
        )
    ).all()
    for job in jobs:
        shutil.rmtree(job_dir(settings, job.id), ignore_errors=True)
        job.files_purged_at = now
    session.commit()
    return len(jobs)


async def cleanup_loop(session_factory: sessionmaker[Session], settings: AppSettings) -> None:
    """启动时先清理一次，之后每小时一次。"""
    while True:
        try:
            count = await asyncio.to_thread(_purge_once, session_factory, settings)
            if count:
                logger.info("已清理 %s 个过期翻译任务的文件", count)
        except Exception:
            logger.exception("清理过期文件失败")
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)


def _purge_once(session_factory: sessionmaker[Session], settings: AppSettings) -> int:
    with session_factory() as session:
        return purge_expired_files(session, settings, utcnow())
