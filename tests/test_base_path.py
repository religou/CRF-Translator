import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import AppSettings
from backend.db import Base
from backend.main import create_app
from tests.conftest import _unused_translate_fn


@pytest.fixture
def prefixed_client(settings):
    app = create_app(settings.model_copy(update={"base_path": "/translator"}), translate_fn=_unused_translate_fn)
    Base.metadata.create_all(app.state.engine)
    with TestClient(app) as client:
        yield client
    app.state.engine.dispose()


def test_routes_are_served_under_base_path(prefixed_client):
    assert prefixed_client.get("/translator/api/config").json()["max_upload_mb"] == 500
    assert prefixed_client.get("/translator/health").json() == {"status": "ok"}
    assert prefixed_client.get("/translator/api/terms").status_code == 200


def test_paths_outside_base_path_are_not_found(prefixed_client):
    assert prefixed_client.get("/api/config").status_code == 404
    assert prefixed_client.get("/health").status_code == 404
    assert prefixed_client.get("/translatorx/api/config").status_code == 404


def test_base_path_without_slash_redirects(prefixed_client):
    r = prefixed_client.get("/translator?a=1", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "/translator/?a=1"


def test_upload_limit_applies_under_base_path(prefixed_client):
    too_big = str(600 * 1024 * 1024)
    r = prefixed_client.post("/translator/api/projects/1/jobs", headers={"content-length": too_big}, content=b"")
    assert r.status_code == 413


def test_no_base_path_keeps_root_routes(client):
    assert client.get("/api/config").status_code == 200
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(("raw", "expected"), [("", ""), ("/translator", "/translator"), ("/translator/", "/translator")])
def test_base_path_is_normalized(raw, expected):
    s = AppSettings(_env_file=None, database_url="sqlite://", openai_base_url="http://x/v1",
                    openai_api_key="k", openai_model="m", base_path=raw)
    assert s.base_path == expected


def test_base_path_must_start_with_slash():
    with pytest.raises(ValidationError):
        AppSettings(_env_file=None, database_url="sqlite://", openai_base_url="http://x/v1",
                    openai_api_key="k", openai_model="m", base_path="translator")
