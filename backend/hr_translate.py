"""公司的翻译接口（ADR 0007）：先登录拿 token，再一次翻译一段文字。

- 登录：POST {base}/auth/login，body 为 username、password、captchaVerification；token 在 data.accessToken，
  过期时间（毫秒时间戳）在 data.expiresTime，约 30 分钟。过期前 2 分钟、或接口返回未登录时重新登录。
- 翻译：POST {base}/translate/text，头 Authorization: Bearer <token>，译文在 data.content。
- 一次请求失败后重试 3 次，仍失败抛 TranslateApiError，翻译任务随之失败。
账号、密码和 token 都不写日志。
"""

import logging
import threading
import time

import httpx

from backend.config import AppSettings
from backend.enums import TranslationDirection

logger = logging.getLogger(__name__)

RETRIES = 3
REFRESH_BEFORE_SECONDS = 120
UNAUTHORIZED_CODES = {401}


class TranslateApiError(Exception):
    """翻译接口调用失败（含重试后仍失败）。"""


class _Unauthorized(Exception):
    pass


class HrTranslateClient:
    def __init__(self, settings: AppSettings, transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        self._settings = settings
        self._base = settings.hr_translate_base_url.rstrip("/")
        self._client = httpx.Client(timeout=settings.hr_translate_timeout, transport=transport)
        self._sleep = sleep
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _login(self) -> None:
        s = self._settings
        body = {
            "username": s.hr_translate_username,
            "password": s.hr_translate_password.get_secret_value(),
            "captchaVerification": s.hr_translate_captcha_verification.get_secret_value(),
        }
        try:
            resp = self._client.post(f"{self._base}/auth/login", json=body)
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TranslateApiError(f"翻译接口登录失败：{type(exc).__name__}") from exc
        token = (data.get("data") or {}).get("accessToken") if isinstance(data, dict) else None
        if resp.status_code != 200 or data.get("code") != 0 or not token:
            raise TranslateApiError(f"翻译接口登录失败：HTTP {resp.status_code}，code {data.get('code')}，{data.get('msg')}")
        self._token = token
        expires_ms = (data.get("data") or {}).get("expiresTime")
        self._expires_at = expires_ms / 1000 if isinstance(expires_ms, (int, float)) else time.time() + 25 * 60

    def _current_token(self, force: bool = False) -> str:
        with self._lock:
            if force or self._token is None or time.time() >= self._expires_at - REFRESH_BEFORE_SECONDS:
                self._login()
            return self._token

    def _call(self, token: str, body: dict) -> str:
        resp = self._client.post(
            f"{self._base}/translate/text", json=body, headers={"Authorization": f"Bearer {token}"}
        )
        if resp.status_code in UNAUTHORIZED_CODES:
            raise _Unauthorized()
        data = resp.json()
        if data.get("code") in UNAUTHORIZED_CODES:
            raise _Unauthorized()
        content = (data.get("data") or {}).get("content") if isinstance(data, dict) else None
        if resp.status_code != 200 or data.get("code") != 0 or not isinstance(content, str):
            raise TranslateApiError(f"HTTP {resp.status_code}，code {data.get('code')}，{data.get('msg')}")
        return content

    def translate(self, text: str, direction: TranslationDirection) -> str:
        s = self._settings
        body = {
            "from": direction.lang_in, "to": direction.lang_out, "content": text,
            "isCache": s.hr_translate_is_cache, "scene": s.hr_translate_scene, "type": s.hr_translate_type,
            "source": s.hr_translate_source,
        }
        force_login = False
        last: Exception | None = None
        for attempt in range(RETRIES + 1):
            if attempt:
                self._sleep(min(2 ** (attempt - 1), 4))
            try:
                return self._call(self._current_token(force_login), body)
            except _Unauthorized:
                force_login = True
                last = TranslateApiError("翻译接口返回未登录")
            except TranslateApiError as exc:
                if str(exc).startswith("翻译接口登录失败"):
                    raise
                force_login = False
                last = exc
            except (httpx.HTTPError, ValueError) as exc:
                force_login = False
                last = exc
            logger.warning("翻译接口第 %s 次调用失败：%s", attempt + 1, last)
        raise TranslateApiError("翻译接口调用失败") from last
