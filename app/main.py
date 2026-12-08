"""应用工厂。用 `uvicorn app.main:create_app --factory` 启动，模块导入时不读取 .env。"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import terms
from app.config import AppSettings, get_settings
from app.db import make_engine, make_session_factory


def create_app(settings: AppSettings | None = None, translate_fn=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        yield

    app = FastAPI(title="PDF 术语翻译", lifespan=lifespan)
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.translate_fn = translate_fn

    app.include_router(terms.router)

    @app.get("/api/config")
    def get_config():
        return {"max_upload_mb": settings.max_upload_mb}

    return app
