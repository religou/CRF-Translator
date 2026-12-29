"""应用工厂。用 `uvicorn backend.main:create_app --factory` 启动，模块导入时不读取 .env。"""

import asyncio
import contextlib
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.api import jobs as jobs_api
from backend.api import projects as projects_api
from backend.api import terms
from backend.auth import SESSION_COOKIE, AdminCheck
from backend.cleanup import cleanup_loop
from backend.config import AppSettings, get_settings
from backend.db import make_engine, make_session_factory
from backend.jobs import JobRunner, recover_interrupted
from backend.translation import pdf2zh_translate

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# multipart 边界与表单字段的余量：请求体比文件本身略大。
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
# 上传 PDF 的接口：POST /api/projects/{project_id}/jobs
UPLOAD_PATH = re.compile(r"/api/projects/\d+/jobs")


def route_path(scope) -> str:
    """去掉 root_path 前缀后的路径，与 Starlette 路由匹配时用的一致。"""
    path, root = scope["path"], scope.get("root_path", "")
    return path[len(root):] if root and path.startswith(root + "/") else path


class UploadSizeLimitMiddleware:
    """按 Content-Length 提前拒绝超限的上传。

    Starlette 会在调用端点之前把整个请求体写到系统临时目录，端点里的大小检查来不及阻止超大文件占用磁盘。
    没有 Content-Length 的请求（分块传输）仍由端点检查，并依赖网关的请求体上限。
    """

    def __init__(self, app, settings: AppSettings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and UPLOAD_PATH.fullmatch(route_path(scope)):
            length = dict(scope["headers"]).get(b"content-length", b"")
            limit_mb = self.settings.max_upload_mb
            if length.isdigit() and int(length) > limit_mb * 1024 * 1024 + MULTIPART_OVERHEAD_BYTES:
                response = JSONResponse({"detail": f"文件超过 {limit_mb} MB 上限"}, status_code=413)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class BasePathMiddleware:
    """部署在子路径（如 /translator）下时使用。

    反向代理带着前缀原样转发，这里把前缀记为 root_path、路径保持不变，Starlette 路由会去掉前缀再匹配。
    不带前缀的请求返回 404；访问前缀本身时跳转到带 / 的地址，让前端的相对路径资源能正确解析。
    """

    def __init__(self, app, base_path: str):
        self.app = app
        self.base_path = base_path

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path.startswith(self.base_path + "/"):
            await self.app(dict(scope, root_path=self.base_path), receive, send)
            return
        if path == self.base_path and scope["type"] == "http":
            query = scope.get("query_string", b"").decode("latin-1")
            target = self.base_path + "/" + (f"?{query}" if query else "")
            response = RedirectResponse(target, status_code=307)
        else:
            response = JSONResponse({"detail": "Not Found"}, status_code=404)
        await response(scope, receive, send)


def create_app(
    settings: AppSettings | None = None, translate_fn=None, translate_api_factory=None, onelogin_transport=None
) -> FastAPI:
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
        runner = JobRunner(session_factory, settings, translate_fn, translate_api_factory)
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
    app.state.admin_check = AdminCheck(settings, onelogin_transport)
    if settings.auth_disabled:
        logging.warning("AUTH_DISABLED 已开启：不校验身份，所有人都能维护全局术语库")
    elif not settings.admin_email_set:
        logging.warning("ADMIN_EMAILS 为空：没有人能维护全局术语库")
    app.add_middleware(UploadSizeLimitMiddleware, settings=settings)
    if settings.base_path:
        # 后添加的中间件在最外层，先处理前缀，内层看到的已经是设好 root_path 的请求。
        app.add_middleware(BasePathMiddleware, base_path=settings.base_path)

    app.include_router(projects_api.router)
    app.include_router(terms.router)
    app.include_router(terms.project_router)
    app.include_router(jobs_api.router)
    app.include_router(jobs_api.project_router)

    @app.get("/api/config")
    def get_config():
        return {"max_upload_mb": settings.max_upload_mb, "app_version": settings.app_version}

    @app.get("/api/me")
    def get_me(request: Request, response: Response):
        """页面据此决定是否显示维护全局术语库的按钮；接口本身另行校验。"""
        response.headers["Cache-Control"] = "no-store"
        return {"role": app.state.admin_check.identify(request.cookies.get(SESSION_COOKIE)).role}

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
