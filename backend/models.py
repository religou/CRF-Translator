"""ORM 模型。时间统一存 UTC naive，由代码赋值。"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base

TABLE_ARGS = {"mysql_charset": "utf8mb4"}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Term(Base):
    """术语。"""

    __tablename__ = "terms"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    zh: Mapped[str] = mapped_column(String(500))
    en: Mapped[str] = mapped_column(String(500))
    applicable_direction: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    zh_key: Mapped[str] = mapped_column(String(500), index=True)
    en_key: Mapped[str] = mapped_column(String(500), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class CandidateTerm(Base):
    """候选术语。"""

    __tablename__ = "candidate_terms"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    zh: Mapped[str] = mapped_column(String(500))
    en: Mapped[str] = mapped_column(String(500))
    zh_key: Mapped[str] = mapped_column(String(500), index=True)
    en_key: Mapped[str] = mapped_column(String(500), index=True)
    source_job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("translation_jobs.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime)


class TranslationJob(Base):
    """翻译任务。表本身即 FIFO 队列（按自增 id）。"""

    __tablename__ = "translation_jobs"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(String(255))
    direction: Mapped[str] = mapped_column(String(10))
    translate_table_text: Mapped[bool] = mapped_column(Boolean)
    auto_extract_terms: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20), index=True)
    progress: Mapped[float] = mapped_column(Float, default=0)
    stage: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    snapshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    dual_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mono_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    retry_of_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    files_purged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
