import pytest
from fastapi.testclient import TestClient

from backend.config import AppSettings
from backend.db import Base
from backend.main import create_app
from helpers import ensure_project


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
        # 已有测试覆盖原来的翻译方式；按术语翻译（ADR 0007）在 test_term_mode.py 等里单独测
        translate_mode="llm",
        # 已有测试不带登录身份；系统管理员的限制在 test_admin_auth.py 里单独测
        auth_disabled=True,
    )


@pytest.fixture
def app(settings):
    app = create_app(settings, translate_fn=_unused_translate_fn)
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        # 默认项目，id 为 1：翻译任务、项目术语库、候选术语接口的测试都在这个项目下
        ensure_project(session)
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
