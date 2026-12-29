"""全局术语库只有系统管理员能维护（ADR 0008）。OneLogin 的 /api/userinfo 用假实现代替。"""

import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.config import AppSettings
from backend.db import Base
from backend.main import create_app
from helpers import ensure_project
from tests.conftest import _unused_translate_fn

ADMIN_EMAIL = "Admin.User@example.com"
# 登录 Cookie → OneLogin 认出的员工邮箱
SESSIONS = {"admin-token": ADMIN_EMAIL, "user-token": "someone@example.com"}
TERM = {"zh": "受试者编号", "en": "Subject ID", "applicable_direction": "both"}
# 只有系统管理员能调用的接口
RESTRICTED = [
    ("POST", "/api/terms", {"json": {"zh": "访视日期", "en": "Visit Date"}}),
    ("PUT", "/api/terms/1", {"json": {"zh": "改过", "en": "Changed"}}),
    ("DELETE", "/api/terms/1", {}),
    ("POST", "/api/terms/delete", {"json": {"ids": [1]}}),
    ("POST", "/api/terms/import", {"files": {"file": ("a.xlsx", b"x")}}),
    ("GET", "/api/terms/export", {}),
    ("GET", "/api/terms/template", {}),
    ("POST", "/api/projects/1/terms/2/move-to-global", {}),
    ("GET", "/api/jobs/1/snapshot", {}),
]


def fake_onelogin(request: httpx.Request) -> httpx.Response:
    token = request.headers["cookie"].removeprefix("ol_session=")
    if token == "down-token":
        raise httpx.ConnectError("连接被拒绝", request=request)
    if token == "broken-token":
        return httpx.Response(502)
    email = SESSIONS.get(token)
    return httpx.Response(200, json={"logged_in": True, "email": email} if email else {"logged_in": False})


def cookie(token: str | None) -> dict[str, str]:
    return {"Cookie": f"ol_session={token}"} if token else {}


ADMIN = cookie("admin-token")


def make_client(settings, admin_emails: str):
    app = create_app(
        settings.model_copy(update={"auth_disabled": False, "admin_emails": admin_emails}),
        translate_fn=_unused_translate_fn,
        onelogin_transport=httpx.MockTransport(fake_onelogin),
    )
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        ensure_project(session)
    with TestClient(app) as client:
        yield client
    app.state.engine.dispose()


@pytest.fixture
def auth_client(settings):
    # 名单里大小写和空格与 OneLogin 返回的不一致，照样认得出
    yield from make_client(settings, " admin.user@example.com , other@example.com")


def total(client) -> int:
    return client.get("/api/terms").json()["total"]


@pytest.mark.parametrize(
    ("token", "role"),
    [
        (None, "anonymous"),
        ("expired-token", "anonymous"),
        ("user-token", "user"),
        ("admin-token", "admin"),
        ("down-token", "unavailable"),
        ("broken-token", "unavailable"),
    ],
)
def test_me_reports_role(auth_client, token, role):
    assert auth_client.get("/api/me", headers=cookie(token)).json() == {"role": role}


def test_nobody_is_admin_without_admin_emails(settings):
    for client in make_client(settings, ""):
        assert client.get("/api/me", headers=ADMIN).json() == {"role": "user"}
        assert client.post("/api/terms", json=TERM, headers=ADMIN).status_code == 403


@pytest.mark.parametrize(
    ("token", "status", "detail"),
    [
        (None, 401, "请先登录 CDSC 应用门户"),
        ("expired-token", 401, "请先登录 CDSC 应用门户"),
        ("user-token", 403, "仅系统管理员可以操作"),
        ("down-token", 503, "暂时无法确认身份，请稍后重试"),
    ],
)
def test_others_can_only_view_global_termbase(auth_client, token, status, detail):
    assert auth_client.post("/api/terms", json=TERM, headers=ADMIN).status_code == 201
    project_term = {"zh": "不良事件", "en": "Adverse Event"}
    assert auth_client.post("/api/projects/1/terms", json=project_term).json()["id"] == 2

    for method, path, kwargs in RESTRICTED:
        resp = auth_client.request(method, path, headers=cookie(token), **kwargs)
        assert (resp.status_code, resp.json()["detail"]) == (status, detail), (method, path)

    page = auth_client.get("/api/terms", headers=cookie(token)).json()
    assert [(t["zh"], t["en"]) for t in page["items"]] == [("受试者编号", "Subject ID")]
    assert auth_client.get("/api/projects/1/terms").json()["total"] == 1


def test_admin_maintains_global_termbase_and_changes_are_logged(auth_client, caplog):
    caplog.set_level(logging.INFO)

    def logged(action: str) -> list[str]:
        prefix = f"全局术语库{action}：操作人={ADMIN_EMAIL} "
        return [r.getMessage().removeprefix(prefix) for r in caplog.records if r.getMessage().startswith(prefix)]

    term_id = auth_client.post("/api/terms", json=TERM, headers=ADMIN).json()["id"]
    assert logged("新增") == [f"id={term_id} 中文='受试者编号' 英文='Subject ID' 适用方向=both 分类=other"]

    changed = TERM | {"en": "Subject Number"}
    assert auth_client.put(f"/api/terms/{term_id}", json=changed, headers=ADMIN).status_code == 200
    [line] = logged("修改")
    assert line.startswith(f"修改前 id={term_id} ") and "英文='Subject ID'" in line
    assert "英文='Subject Number'" in line.split("修改后")[1]

    exported = auth_client.get("/api/terms/export", headers=ADMIN)
    assert exported.status_code == 200
    assert auth_client.get("/api/terms/template", headers=ADMIN).status_code == 200

    assert auth_client.delete(f"/api/terms/{term_id}", headers=ADMIN).status_code == 204
    [line] = logged("删除")
    assert "英文='Subject Number'" in line

    resp = auth_client.post("/api/terms/import", files={"file": ("terms.xlsx", exported.content)}, headers=ADMIN)
    assert resp.json() == {"imported": 1}
    assert logged("导入 'terms.xlsx'") == ["中文='受试者编号' 英文='Subject Number' 适用方向=both 分类=other"]

    imported_id = auth_client.get("/api/terms").json()["items"][0]["id"]
    resp = auth_client.post("/api/terms/delete", json={"ids": [imported_id]}, headers=ADMIN)
    assert resp.json() == {"deleted": 1}
    assert len(logged("删除")) == 2 and total(auth_client) == 0

    project_term = auth_client.post("/api/projects/1/terms", json={"zh": "不良事件", "en": "Adverse Event"}).json()
    resp = auth_client.post(f"/api/projects/1/terms/{project_term['id']}/move-to-global", headers=ADMIN)
    assert resp.status_code == 200 and total(auth_client) == 1
    [line] = logged("从项目 1 移入")
    assert "英文='Adverse Event'" in line

    # 快照接口放行管理员（这里任务不存在）
    assert auth_client.get("/api/jobs/999/snapshot", headers=ADMIN).status_code == 404
    assert "admin-token" not in caplog.text


def test_failed_identity_lookup_does_not_log_the_cookie(auth_client, caplog):
    caplog.set_level(logging.INFO)
    auth_client.get("/api/me", headers=cookie("down-token"))
    assert "查询身份失败" in caplog.text
    assert "down-token" not in caplog.text


def test_project_termbase_stays_open_to_everyone(auth_client, caplog):
    caplog.set_level(logging.INFO)
    base = "/api/projects/1/terms"
    term_id = auth_client.post(base, json=TERM).json()["id"]
    assert auth_client.put(f"{base}/{term_id}", json=TERM | {"en": "Subject No."}).status_code == 200
    exported = auth_client.get(f"{base}/export")
    assert exported.status_code == 200
    assert auth_client.get(f"{base}/template").status_code == 200
    assert auth_client.delete(f"{base}/{term_id}").status_code == 204
    resp = auth_client.post(f"{base}/import", files={"file": ("terms.xlsx", exported.content)})
    assert resp.json() == {"imported": 1}
    ids = [t["id"] for t in auth_client.get(base).json()["items"]]
    assert auth_client.post(f"{base}/delete", json={"ids": ids}).json() == {"deleted": 1}
    assert "全局术语库" not in caplog.text


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Sec-Fetch-Site": "same-origin"}, 201),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        # 反向代理可能改写 Host：有 Sec-Fetch-Site 时以它为准
        ({"Sec-Fetch-Site": "same-origin", "Origin": "https://onelogin.hengrui.com"}, 201),
        # 旧浏览器没有 Sec-Fetch-Site
        ({"Origin": "http://testserver"}, 201),
        ({"Origin": "https://other.hengrui.com"}, 403),
        ({"Origin": "null"}, 403),
    ],
)
def test_writes_from_other_pages_are_rejected(auth_client, headers, status):
    resp = auth_client.post("/api/terms", json=TERM, headers=ADMIN | headers)
    assert resp.status_code == status
    assert total(auth_client) == (1 if status == 201 else 0)


def test_auth_disabled_treats_everyone_as_admin(client):
    assert client.get("/api/me").json() == {"role": "admin"}
    assert client.post("/api/terms", json=TERM).status_code == 201


def test_auth_is_enabled_by_default(monkeypatch):
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    s = AppSettings(_env_file=None, database_url="sqlite://", openai_base_url="http://x/v1",
                    openai_api_key="k", openai_model="m")
    assert s.auth_disabled is False
    assert s.admin_email_set == frozenset()
