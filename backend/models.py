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
    # 研究名称：中文、英文各一个，都可以不填。封面标题按它翻译（ADR 0006）
    name_zh: Mapped[str | None] = mapped_column(String(500), nullable=True)
    name_en: Mapped[str | None] = mapped_column(String(500), nullable=True)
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
    zh_key: Mapped[str] = mapped_column(String(500), index=True)
    en_key: Mapped[str] = mapped_column(String(500), index=True)
    # 术语分类（TermCategory）。同一组中英文出现在几种位置就存几条记录（ADR 0005）
    category: Mapped[str] = mapped_column(String(20), default="other")
    # 术语来源（TermOrigin）：只对项目术语有意义，全局术语一律为 manual
    origin: Mapped[str] = mapped_column(String(20), default="manual")
    # 写入这条项目术语的翻译任务；人工新增、导入或改过译法的为空
    source_job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("translation_jobs.id", ondelete="SET NULL"), nullable=True
    )
    # 创建时间：没有显式给出时和修改时间相同（新建的那一刻）
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda ctx: ctx.get_current_parameters()["updated_at"])
    updated_at: Mapped[datetime] = mapped_column(DateTime)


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
    # 按术语翻译时的术语清单（每一项用的译法和出处，ADR 0007），和术语快照一样永久保留
    term_list_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    dual_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    mono_pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 封面标题没有按研究名称翻译的原因（CoverTitleIssue），任务开始时判断；文档没有封面标题或会按研究名称翻译时为空
    cover_title_issue: Mapped[str | None] = mapped_column(String(20), nullable=True)
    retry_of_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    files_purged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
