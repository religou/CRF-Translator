import pytest
from fastapi.testclient import TestClient

from backend.config import AppSettings
from backend.db import Base
from backend.main import create_app


async def _unused_translate_fn(*args, **kwargs):
    raise AssertionError("本测试不应调用翻译引擎")
    yield  # pragma: no cover  使其成为异步生成器，与 do_translate_async_stream 形态一致


@pytest.fixture
def settings(tmp_path):
    return AppSettings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path}/test.db",
        openai_base_url="http://llm.invalid/v1",
        openai_api_key="test-key",
        openai_model="test-model",
        data_dir=tmp_path / "data",
        # 显式指定，不受开发机上 BASE_PATH 环境变量的影响
        base_path="",
    )


@pytest.fixture
def app(settings):
    app = create_app(settings, translate_fn=_unused_translate_fn)
    Base.metadata.create_all(app.state.engine)
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def session(app):
    with app.state.session_factory() as session:
        yield session
