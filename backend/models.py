"""ORM 模型。时间统一存 UTC naive，由代码赋值。"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base

TABLE_ARGS = {"mysql_charset": "utf8mb4"}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Project(Base):
    """项目：一个临床研究，以方案编号标识。"""

    __tablename__ = "projects"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(100))
    # 方案编号的规范化形式（去首尾空白、小写），用于唯一性校验
    code_key: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class Term(Base):
    """术语。project_id 为空时属于全局术语库，否则属于该项目的项目术语库。"""

    __tablename__ = "terms"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    zh: Mapped[str] = mapped_column(String(500))
    en: Mapped[str] = mapped_column(String(500))
    applicable_direction: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    zh_key: Mapped[str] = mapped_column(String(500), index=True)
    en_key: Mapped[str] = mapped_column(String(500), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class CandidateTerm(Base):
    """候选术语，属于来源翻译任务所在的项目。"""

    __tablename__ = "candidate_terms"
    __table_args__ = TABLE_ARGS

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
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
    project_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    direction: Mapped[str] = mapped_column(String(10))
    translate_table_text: Mapped[bool] = mapped_column(Boolean)
    auto_extract_terms: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20), index=True)
    progress: Mapped[float] = mapped_column(Float, default=0)
    stage: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    snapshot_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # BabelDOC 输出的自动抽取术语表存档，和术语快照一样永久保留
    auto_terms_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    dual_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mono_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    retry_of_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    files_purged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
