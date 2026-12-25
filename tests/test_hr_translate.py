"""公司翻译接口客户端（ADR 0007）：登录、token 复用和刷新、未登录时重新登录、失败重试 3 次后报错。"""

import json
import logging
import time

import httpx
import pytest
from pydantic import SecretStr

from backend.enums import TranslationDirection as D
from backend.hr_translate import HrTranslateClient, TranslateApiError

BASE = "https://translate.invalid/admin-api/system"


class FakeServer:
    def __init__(self, translate=None, login_ok=True, expires_in=1800):
        self.logins = []
        self.calls = []
        self.translate = translate or (lambda body, n: (200, {"code": 0, "data": {"content": f"译:{body['content']}"}}))
        self.login_ok = login_ok
        self.expires_in = expires_in
        self.token_no = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/auth/login"):
            self.logins.append(body)
            if not self.login_ok:
                return httpx.Response(200, json={"code": 1002, "msg": "账号或密码不正确"})
            self.token_no += 1
            return httpx.Response(200, json={"code": 0, "msg": "", "data": {
                "accessToken": f"token-{self.token_no}",
                "expiresTime": int((time.time() + self.expires_in) * 1000)}})
        self.calls.append((request.headers.get("Authorization"), body))
        status, payload = self.translate(body, len(self.calls))
        return httpx.Response(status, json=payload)


def client(settings, server):
    settings.hr_translate_base_url = BASE
    settings.hr_translate_username = "edc-user"
    settings.hr_translate_password = SecretStr("secret-password")
    settings.hr_translate_captcha_verification = SecretStr("captcha-123")
    return HrTranslateClient(settings, transport=httpx.MockTransport(server), sleep=lambda s: None)


def test_login_and_translate(settings):
    server = FakeServer()
    with client(settings, server) as c:
        assert c.translate("Start Date", D.en2zh) == "译:Start Date"
        assert c.translate("开始日期", D.zh2en) == "译:开始日期"
    assert server.logins == [{"username": "edc-user", "password": "secret-password", "captchaVerification": "captcha-123"}]
    (auth1, body1), (auth2, body2) = server.calls
    assert auth1 == auth2 == "Bearer token-1"
    assert body1 == {"from": "en", "to": "zh", "content": "Start Date", "isCache": True, "scene": 3, "type": 1,
                     "source": "BEeMI2LBTA"}
    assert (body2["from"], body2["to"]) == ("zh", "en")


def test_refresh_before_expiry(settings):
    server = FakeServer(expires_in=60)   # 不到 2 分钟就过期：每次都重新登录
    with client(settings, server) as c:
        c.translate("A", D.en2zh)
        c.translate("B", D.en2zh)
    assert len(server.logins) == 2
    assert [auth for auth, _ in server.calls] == ["Bearer token-1", "Bearer token-2"]


@pytest.mark.parametrize("reply", [(401, {"code": 401, "msg": "账号未登录"}), (200, {"code": 401, "msg": "账号未登录"})])
def test_relogin_when_unauthorized(settings, reply):
    server = FakeServer(translate=lambda body, n: reply if n == 1 else (200, {"code": 0, "data": {"content": "好"}}))
    with client(settings, server) as c:
        assert c.translate("Good", D.en2zh) == "好"
    assert len(server.logins) == 2
    assert [auth for auth, _ in server.calls] == ["Bearer token-1", "Bearer token-2"]


def test_retry_three_times_then_fail(settings, caplog):
    caplog.set_level(logging.WARNING)
    server = FakeServer(translate=lambda body, n: (500, {"code": 500, "msg": "系统异常"}))
    with client(settings, server) as c, pytest.raises(TranslateApiError, match="翻译接口调用失败"):
        c.translate("Good", D.en2zh)
    assert len(server.calls) == 4
    # 重试后成功
    server = FakeServer(translate=lambda body, n: (200, {"code": 0, "data": {"content": "好"}}) if n == 3
                        else (200, {"code": 0, "data": {"content": None}}))
    with client(settings, server) as c:
        assert c.translate("Good", D.en2zh) == "好"
    assert "secret-password" not in caplog.text and "token-1" not in caplog.text


def test_login_failure(settings):
    server = FakeServer(login_ok=False)
    with client(settings, server) as c, pytest.raises(TranslateApiError, match="^翻译接口登录失败") as info:
        c.translate("Good", D.en2zh)
    assert server.calls == [] and len(server.logins) == 1
    assert "secret-password" not in str(info.value)
