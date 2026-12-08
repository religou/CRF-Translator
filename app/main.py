"""应用工厂。用 `uvicorn app.main:create_app --factory` 启动，模块导入时不读取 .env。"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import candidates as candidates_api
from app.api import jobs as jobs_api
from app.api import terms
from app.cleanup import cleanup_loop
from app.config import AppSettings, get_settings
from app.db import make_engine, make_session_factory
from app.jobs import JobRunner, recover_interrupted
from app.translation import pdf2zh_translate

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def create_app(settings: AppSettings | None = None, translate_fn=None) -> FastAPI:
    # 只在未配置日志时设置；任何地方都不记录 settings 或 API Key。
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    settings = settings or get_settings()
    translate_fn = translate_fn or pdf2zh_translate

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for sub in ("tmp", "jobs", "snapshots"):
            (settings.data_dir / sub).mkdir(parents=True, exist_ok=True)
        session_factory = app.state.session_factory

        def _recover() -> None:
            with session_factory() as session:
                recover_interrupted(session)

        await asyncio.to_thread(_recover)
        runner = JobRunner(session_factory, settings, translate_fn)
        app.state.runner = runner
        await runner.start()
        cleanup_task = asyncio.create_task(cleanup_loop(session_factory, settings))
        try:
            yield
        finally:
            await runner.stop()
            cleanup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cleanup_task

    app = FastAPI(title="PDF 术语翻译", lifespan=lifespan)
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.translate_fn = translate_fn

    app.include_router(terms.router)
    app.include_router(jobs_api.router)
    app.include_router(candidates_api.router)

    @app.get("/api/config")
    def get_config():
        return {"max_upload_mb": settings.max_upload_mb}

    # 前端静态文件必须在所有 /api 路由之后挂载，否则会遮住接口。
    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    else:
        logging.warning("未找到前端构建产物 frontend/dist")

    return app
