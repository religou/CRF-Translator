"""应用工厂。用 `uvicorn backend.main:create_app --factory` 启动，模块导入时不读取 .env。"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api import candidates as candidates_api
from backend.api import jobs as jobs_api
from backend.api import terms
from backend.cleanup import cleanup_loop
from backend.config import AppSettings, get_settings
from backend.db import make_engine, make_session_factory
from backend.jobs import JobRunner, recover_interrupted
from backend.translation import pdf2zh_translate

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# multipart 边界与表单字段的余量：请求体比文件本身略大。
MULTIPART_OVERHEAD_BYTES = 1024 * 1024


class UploadSizeLimitMiddleware:
    """按 Content-Length 提前拒绝超限的上传。

    Starlette 会在调用端点之前把整个请求体写到系统临时目录，端点里的大小检查来不及阻止超大文件占用磁盘。
    没有 Content-Length 的请求（分块传输）仍由端点检查，并依赖网关的请求体上限。
    """

    def __init__(self, app, settings: AppSettings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/api/jobs":
            length = dict(scope["headers"]).get(b"content-length", b"")
            limit_mb = self.settings.max_upload_mb
            if length.isdigit() and int(length) > limit_mb * 1024 * 1024 + MULTIPART_OVERHEAD_BYTES:
                response = JSONResponse({"detail": f"文件超过 {limit_mb} MB 上限"}, status_code=413)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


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
    app.add_middleware(UploadSizeLimitMiddleware, settings=settings)

    app.include_router(terms.router)
    app.include_router(jobs_api.router)
    app.include_router(candidates_api.router)

    @app.get("/api/config")
    def get_config():
        return {"max_upload_mb": settings.max_upload_mb, "app_version": settings.app_version}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # 前端静态文件必须在所有 /api 路由之后挂载，否则会遮住接口。
    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    else:
        logging.warning("未找到前端构建产物 frontend/dist")

    return app
