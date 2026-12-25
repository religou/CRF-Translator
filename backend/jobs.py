"""翻译任务：上传建任务、查询、取消，以及进程内单任务 FIFO 队列 JobRunner。

translation_jobs 表本身就是队列，按自增 id 先进先出。领取任务与取消排队任务都用带
status 条件的 UPDATE，两者互斥。应用只有一个进程，同一时刻只运行一个翻译任务。
"""
import asyncio
import contextlib
import dataclasses
import logging
import shutil
import time
import uuid
from collections import Counter
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from backend import term_list
from backend.config import AppSettings
from backend.enums import JobStatus, TranslationDirection
from backend.hr_translate import HrTranslateClient, TranslateApiError
from backend.models import Project, TranslationJob, utcnow
from backend.project_termbase import fill_from_term_list, fill_project_termbase
from backend.snapshot import snapshot_rows, write_snapshot_csv
from backend.study_name import cover_title_issue, study_name_pair
from backend.term_category import cover_title
from backend.term_extraction import extract_items
from backend.term_service import TermTranslationService
from backend.term_translation import Resolved, TermLookup, block_table, resolve_items
from backend.termbase import all_terms
from backend.translation import TranslateRequest, describe_error

logger = logging.getLogger(__name__)

# 按术语翻译时，BabelDOC 发给本机翻译服务的请求：本机响应快，QPS 放宽；
# 拼不出来的文本块要在请求里调用翻译接口（含重试），超时放长。
TERM_ENGINE_QPS = 32
TERM_ENGINE_TIMEOUT = 600.0


@dataclasses.dataclass
class _TermRun:
    """按术语翻译的一次运行：各项的译法、本机翻译服务和翻译接口客户端。"""

    resolved: list[Resolved]
    service: TermTranslationService
    client: object

CHUNK_SIZE = 1024 * 1024
PROGRESS_WRITE_INTERVAL = 1.0
LOOP_ERROR_BACKOFF_SECONDS = 5.0
ENDED_STATUSES = (JobStatus.succeeded.value, JobStatus.failed.value, JobStatus.cancelled.value)


def job_dir(settings: AppSettings, job_id: int) -> Path:
    return settings.data_dir / "jobs" / str(job_id)


def source_pdf_path(settings: AppSettings, job_id: int) -> Path:
    return job_dir(settings, job_id) / "source.pdf"


def get_job_or_404(session: Session, job_id: int) -> TranslationJob:
    job = session.get(TranslationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="翻译任务不存在")
    return job


def _new_job(
    project_id: int,
    filename: str,
    direction: TranslationDirection,
    translate_table_text: bool,
    auto_extract_terms: bool,
) -> TranslationJob:
    return TranslationJob(
        project_id=project_id,
        filename=filename,
        direction=direction.value,
        translate_table_text=translate_table_text,
        auto_extract_terms=auto_extract_terms,
        status=JobStatus.queued.value,
        progress=0,
        created_at=utcnow(),
    )


def create_job_from_upload(
    session: Session,
    settings: AppSettings,
    project_id: int,
    upload: UploadFile,
    direction: TranslationDirection,
    translate_table_text: bool,
) -> TranslationJob:
    """自动术语抽取只在原来的翻译方式（TRANSLATE_MODE=llm）下开启，结果在翻译成功后写进项目术语库（ADR 0004）；
    按术语翻译时不抽取（ADR 0007）。"""
    filename = Path(upload.filename or "").name[:255]
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="只接受 PDF 文件")

    tmp_dir = settings.data_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"{uuid.uuid4().hex}.part"
    limit = settings.max_upload_mb * 1024 * 1024
    try:
        size = 0
        head = b""
        with tmp_path.open("wb") as out:
            while chunk := upload.file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status_code=413, detail=f"文件超过 {settings.max_upload_mb} MB 上限"
                    )
                if len(head) < 5:
                    head += chunk[: 5 - len(head)]
                out.write(chunk)
        if head != b"%PDF-":
            raise HTTPException(status_code=415, detail="只接受 PDF 文件")

        job = _new_job(
            project_id, filename, direction, translate_table_text,
            auto_extract_terms=settings.translate_mode == "llm",
        )
        session.add(job)
        session.flush()
        target = source_pdf_path(settings, job.id)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(tmp_path, target)
        session.commit()
        return job
    except BaseException:
        session.rollback()
        tmp_path.unlink(missing_ok=True)
        raise


def queue_position(session: Session, job: TranslationJob) -> int | None:
    if job.status != JobStatus.queued.value:
        return None
    ahead = session.scalar(
        select(func.count())
        .select_from(TranslationJob)
        .where(TranslationJob.status == JobStatus.queued.value, TranslationJob.id < job.id)
    )
    return (ahead or 0) + 1


def list_jobs(
    session: Session, project_id: int, q: str | None = None, page: int = 1, page_size: int = 20
) -> tuple[list[tuple[TranslationJob, int | None]], int]:
    """返回项目内的 ([(任务, 排队位置)], 总数)，id 倒序。"""
    conditions = [TranslationJob.project_id == project_id]
    if q and q.strip():
        conditions.append(TranslationJob.filename.contains(q.strip(), autoescape=True))
    total = session.scalar(select(func.count()).select_from(TranslationJob).where(*conditions)) or 0
    stmt = (
        select(TranslationJob)
        .where(*conditions)
        .order_by(TranslationJob.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    jobs = list(session.scalars(stmt))
    return [(job, queue_position(session, job)) for job in jobs], total


def cancel_job(session: Session, runner: "JobRunner", job_id: int) -> TranslationJob:
    job = get_job_or_404(session, job_id)
    result = session.execute(
        update(TranslationJob)
        .where(TranslationJob.id == job_id, TranslationJob.status == JobStatus.queued.value)
        .values(status=JobStatus.cancelled.value, finished_at=utcnow())
    )
    session.commit()
    session.refresh(job)
    if result.rowcount == 1:
        return job
    if job.status == JobStatus.running.value:
        runner.request_cancel(job_id)
        return job
    raise HTTPException(status_code=409, detail="翻译任务已结束，无法取消")


def recover_interrupted(session: Session) -> int:
    """服务启动时调用：上次运行中断的任务标记为失败。"""
    result = session.execute(
        update(TranslationJob)
        .where(TranslationJob.status == JobStatus.running.value)
        .values(status=JobStatus.failed.value, error_message="服务重启中断", finished_at=utcnow())
    )
    session.commit()
    return result.rowcount


def _relative_to_data_dir(settings: AppSettings, path: Path) -> str:
    path = Path(path).resolve()
    try:
        return path.relative_to(settings.data_dir.resolve()).as_posix()
    except ValueError:
        return str(path)


class JobRunner:
    """进程内后台任务：按 id 顺序逐个领取排队中的翻译任务并运行。

    translate_api_factory：按术语翻译时创建翻译接口客户端（有 translate(text, direction) 和 close()），测试时替换。
    """

    def __init__(
        self, session_factory: sessionmaker[Session], settings: AppSettings, translate_fn, translate_api_factory=None
    ):
        self._session_factory = session_factory
        self._settings = settings
        self._translate_api_factory = translate_api_factory or HrTranslateClient
        self._translate_fn = translate_fn
        self._loop: asyncio.AbstractEventLoop | None = None
        self._main_task: asyncio.Task | None = None
        self._current_task: asyncio.Task | None = None
        self._wakeup = asyncio.Event()
        self._stopping = False
        self._cancel_requested: set[int] = set()
        self.current_job_id: int | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._main_task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stopping = True
        tasks = [t for t in (self._main_task, self._current_task) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def notify(self) -> None:
        """有新任务入队时调用，可在任意线程调用。"""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wakeup.set)

    def request_cancel(self, job_id: int) -> None:
        """请求取消运行中的任务，可在任意线程调用。"""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._cancel_in_loop, job_id)

    def _cancel_in_loop(self, job_id: int) -> None:
        if self.current_job_id == job_id and self._current_task is not None:
            self._current_task.cancel()
        else:
            # 任务刚被领取、尚未开始运行：开始时再取消。
            self._cancel_requested.add(job_id)

    async def _run_loop(self) -> None:
        while True:
            try:
                job = await asyncio.to_thread(self._claim_next)
                if job is None:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wakeup.wait(), 2)
                    self._wakeup.clear()
                    continue
                await self._run(job)
            except Exception:
                # 数据库短暂不可用等异常不能让队列停转：记日志，退避后继续。
                logger.exception("翻译任务队列出错，%s 秒后重试", LOOP_ERROR_BACKOFF_SECONDS)
                await asyncio.sleep(LOOP_ERROR_BACKOFF_SECONDS)

    def _claim_next(self) -> TranslationJob | None:
        with self._session_factory() as session:
            while True:
                job_id = session.scalar(
                    select(TranslationJob.id)
                    .where(TranslationJob.status == JobStatus.queued.value)
                    .order_by(TranslationJob.id)
                    .limit(1)
                )
                if job_id is None:
                    return None
                result = session.execute(
                    update(TranslationJob)
                    .where(
                        TranslationJob.id == job_id,
                        TranslationJob.status == JobStatus.queued.value,
                    )
                    .values(status=JobStatus.running.value, started_at=utcnow())
                )
                session.commit()
                if result.rowcount == 1:
                    return session.get(TranslationJob, job_id)

    async def _run(self, job: TranslationJob) -> None:
        job_id = job.id
        self.current_job_id = job_id
        self._current_task = asyncio.create_task(self._execute(job))
        if job_id in self._cancel_requested:
            self._current_task.cancel()
        try:
            await self._current_task
        except asyncio.CancelledError:
            if self._stopping:
                # 正常停机不改状态，下次启动由 recover_interrupted 标记为“服务重启中断”。
                raise
            await asyncio.to_thread(self._mark_cancelled, job_id)
        finally:
            self._cancel_requested.discard(job_id)
            self.current_job_id = None
            self._current_task = None

    def _update(self, job_id: int, **values) -> None:
        with self._session_factory() as session:
            session.execute(update(TranslationJob).where(TranslationJob.id == job_id).values(**values))
            session.commit()

    def _mark_cancelled(self, job_id: int) -> None:
        with self._session_factory() as session:
            session.execute(
                update(TranslationJob)
                .where(TranslationJob.id == job_id, TranslationJob.status == JobStatus.running.value)
                .values(status=JobStatus.cancelled.value, finished_at=utcnow())
            )
            session.commit()

    def _write_snapshot(self, job: TranslationJob) -> Path | None:
        """按研究名称、项目术语库、全局术语库生成术语快照并写 snapshot_path；该方向没有生效术语时返回 None（不传术语表）。"""
        direction = TranslationDirection(job.direction)
        with self._session_factory() as session:
            study_name = study_name_pair(session.get(Project, job.project_id), direction)
            rows = snapshot_rows(
                all_terms(session, None), all_terms(session, job.project_id), direction, study_name
            )
        relative = f"snapshots/job-{job.id}.csv"
        path = self._settings.data_dir / relative
        write_snapshot_csv(path, rows)
        self._update(job.id, snapshot_path=relative)
        return path if rows else None

    def _check_cover_title(self, job: TranslationJob, page_mark_texts: tuple[str, ...]) -> None:
        """和术语快照同时判断封面标题会不会按研究名称翻译，不会时记下原因（ADR 0006）。"""
        pdf = source_pdf_path(self._settings, job.id)
        title = cover_title(pdf, page_mark_texts) if pdf.is_file() else None
        with self._session_factory() as session:
            issue = cover_title_issue(
                session.get(Project, job.project_id), TranslationDirection(job.direction), title
            )
        self._update(job.id, cover_title_issue=issue.value if issue else None)

    def _project_code(self, job: TranslationJob) -> str:
        with self._session_factory() as session:
            project = session.get(Project, job.project_id)
            return project.code if project is not None else ""

    def _prepare_term_run(self, job: TranslationJob, page_mark_texts: tuple[str, ...]) -> _TermRun:
        """按术语翻译（ADR 0007）：术语抽取，给每一项定译法（查不到的调翻译接口），再启动本机翻译服务。"""
        direction = TranslationDirection(job.direction)
        items = extract_items(source_pdf_path(self._settings, job.id), page_mark_texts)
        with self._session_factory() as session:
            project = session.get(Project, job.project_id)
            lookup = TermLookup(all_terms(session, job.project_id), all_terms(session, None), direction)
            study_name = study_name_pair(project, direction)
        client = self._translate_api_factory(self._settings)
        try:
            def translate(text: str) -> str:
                return client.translate(text, direction)

            concurrency = self._settings.hr_translate_concurrency
            resolved = resolve_items(items, lookup, study_name, translate, concurrency)
            origins = Counter(r.origin for r in resolved)
            logger.info("翻译任务 %s 术语抽取 %s 处、%s 项，译法出处：%s", job.id, len(items), len(resolved), dict(origins))
            service = TermTranslationService(block_table(resolved), lookup, translate, concurrency)
            service.start()
        except BaseException:
            client.close()
            raise
        return _TermRun(resolved, service, client)

    async def _execute(self, job: TranslationJob) -> None:
        job_id = job.id
        last_error: dict | None = None
        term_run: _TermRun | None = None
        try:
            glossary_csv = await asyncio.to_thread(self._write_snapshot, job)
            project_code = await asyncio.to_thread(self._project_code, job)
            page_mark_texts = (project_code,) if project_code else ()
            try:
                await asyncio.to_thread(self._check_cover_title, job, page_mark_texts)
            except Exception:
                # 只影响任务列表里的提示，不影响翻译
                logger.exception("翻译任务 %s 检查封面标题失败", job_id)
            req = TranslateRequest(
                input_pdf=source_pdf_path(self._settings, job_id),
                output_dir=job_dir(self._settings, job_id),
                direction=TranslationDirection(job.direction),
                glossary_csv=glossary_csv,
                translate_table_text=job.translate_table_text,
                auto_extract_terms=job.auto_extract_terms,
                page_mark_texts=page_mark_texts,
            )
            if self._settings.translate_mode == "term":
                await asyncio.to_thread(self._update, job_id, stage="Resolve Terms")
                term_run = await asyncio.to_thread(self._prepare_term_run, job, page_mark_texts)
                # 译文全部来自各项的译法：不传术语表、不自动抽取、不用翻译缓存
                req = dataclasses.replace(
                    req, glossary_csv=None, auto_extract_terms=False, ignore_cache=True,
                    engine_base_url=term_run.service.base_url, engine_api_key=term_run.service.token,
                    engine_qps=TERM_ENGINE_QPS, engine_timeout=TERM_ENGINE_TIMEOUT,
                )
            result = None
            last_write = 0.0
            async with contextlib.aclosing(self._translate_fn(self._settings, req)) as events:
                async for event in events:
                    kind = event.get("type")
                    if kind in ("progress_start", "progress_update", "progress_end"):
                        now = time.monotonic()
                        if now - last_write >= PROGRESS_WRITE_INTERVAL:
                            last_write = now
                            values = {"stage": (event.get("stage") or "")[:100] or None}
                            if event.get("overall_progress") is not None:
                                values["progress"] = float(event["overall_progress"])
                            await asyncio.to_thread(self._update, job_id, **values)
                    elif kind == "error":
                        last_error = event
                        logger.error("翻译任务 %s 引擎报错：%s", job_id, event)
                    elif kind == "finish":
                        result = event.get("translate_result")
                        break
            if term_run is not None and term_run.service.failures:
                # 本机翻译服务里调用翻译接口失败：不出半成品
                raise TranslateApiError(f"翻译接口调用失败：{term_run.service.failures[0]}")
        except Exception as exc:
            logger.exception("翻译任务 %s 失败", job_id)
            await asyncio.to_thread(
                self._update,
                job_id,
                status=JobStatus.failed.value,
                error_message=describe_error(last_error, exc)[:500],
                finished_at=utcnow(),
            )
            return
        finally:
            if term_run is not None:
                term_run.service.stop()
                term_run.client.close()

        dual = mono = None
        if result is not None:
            dual = getattr(result, "dual_pdf_path", None) or getattr(
                result, "no_watermark_dual_pdf_path", None
            )
            mono = getattr(result, "mono_pdf_path", None) or getattr(
                result, "no_watermark_mono_pdf_path", None
            )
        if dual is None:
            message = describe_error(last_error, None) if last_error else "翻译未产出结果"
            await asyncio.to_thread(
                self._update,
                job_id,
                status=JobStatus.failed.value,
                error_message=message,
                finished_at=utcnow(),
            )
            return

        await asyncio.to_thread(
            self._update,
            job_id,
            status=JobStatus.succeeded.value,
            progress=100,
            dual_pdf_path=_relative_to_data_dir(self._settings, Path(dual)),
            mono_pdf_path=_relative_to_data_dir(self._settings, Path(mono)) if mono else None,
            finished_at=utcnow(),
        )
        try:
            if term_run is not None:
                await asyncio.to_thread(self._after_term_success, job_id, term_run)
            else:
                await self._after_success(job_id, result)
        except Exception:
            logger.exception("翻译任务 %s 完成后的处理失败", job_id)

    def _after_term_success(self, job_id: int, term_run: _TermRun) -> None:
        """按术语翻译成功后：存档术语清单，并把项目术语库还没有的项补进去。异常只记录，不改任务状态。"""
        rows = term_list.entries(term_run.resolved, term_run.service.whole_blocks.values())
        relative = f"snapshots/job-{job_id}-term-list.csv"
        term_list.write_csv(self._settings.data_dir / relative, rows)
        self._update(job_id, term_list_path=relative)
        with self._session_factory() as session:
            job = session.get(TranslationJob, job_id)
            filled = fill_from_term_list(session, job, rows)
        logger.info(
            "翻译任务 %s 写入项目术语库：全局术语 %s 条，AI翻译 %s 条；整段翻译的文字 %s 处",
            job_id, filled.from_global, filled.auto, len(term_run.service.whole_blocks),
        )

    async def _after_success(self, job_id: int, result) -> None:
        """翻译成功后：存档自动抽取术语表，并补全项目术语库。异常只记录，不改任务状态。"""
        auto_terms: Path | None = None
        path = getattr(result, "auto_extracted_glossary_path", None)
        if path is not None and Path(path).is_file():
            auto_terms = Path(path)
            try:
                await asyncio.to_thread(self._archive_auto_terms, job_id, auto_terms)
            except Exception:
                logger.exception("翻译任务 %s 存档自动抽取术语表失败", job_id)
        try:
            filled = await asyncio.to_thread(self._fill_project_termbase, job_id, auto_terms)
            if filled is not None:
                logger.info(
                    "翻译任务 %s 写入项目术语库：全局术语 %s 条，自动抽取术语 %s 条",
                    job_id, filled.from_global, filled.auto,
                )
        except Exception:
            logger.exception("翻译任务 %s 写入项目术语库失败", job_id)

    def _archive_auto_terms(self, job_id: int, path: Path) -> None:
        """自动抽取的术语在翻译时生效，但不在术语快照里；存档一份，和术语快照一样不随保留期清理。"""
        relative = f"snapshots/job-{job_id}-auto-terms.csv"
        target = self._settings.data_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        self._update(job_id, auto_terms_path=relative)

    def _fill_project_termbase(self, job_id: int, auto_terms: Path | None):
        with self._session_factory() as session:
            job = session.get(TranslationJob, job_id)
            if job is None:
                return None
            snapshot = self._settings.data_dir / job.snapshot_path if job.snapshot_path else None
            return fill_project_termbase(
                session, job, source_pdf_path(self._settings, job_id), snapshot, auto_terms
            )
