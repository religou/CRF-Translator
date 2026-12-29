"""系统管理员身份（ADR 0008）。

身份沿用 CDSC 应用门户（OneLogin）的登录：本应用和 OneLogin 部署在同一个域名下，浏览器会带上 OneLogin 的
登录 Cookie，后端把它转给 OneLogin 的 /api/userinfo 取得员工邮箱，再和配置的管理员邮箱名单比对。
登录 Cookie 不写进日志。
"""

import logging
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request

from backend.config import AppSettings

SESSION_COOKIE = "ol_session"
USERINFO_TIMEOUT_SECONDS = 5
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

logger = logging.getLogger(__name__)

# admin 系统管理员；user 已登录的其他员工；anonymous 未登录；unavailable 问不到 OneLogin
Role = Literal["admin", "user", "anonymous", "unavailable"]


@dataclass(frozen=True)
class Identity:
    role: Role
    email: str = ""


class AdminCheck:
    def __init__(self, settings: AppSettings, transport: httpx.BaseTransport | None = None):
        self._settings = settings
        self._transport = transport

    def identify(self, session_token: str | None) -> Identity:
        """按浏览器带来的 OneLogin 登录 Cookie 判断当前是谁。"""
        if self._settings.auth_disabled:
            return Identity("admin")
        if not session_token:
            return Identity("anonymous")
        url = self._settings.onelogin_userinfo_url
        try:
            # 每次新建客户端：共用的客户端会保存响应里的 Cookie，串到别人的请求上。
            # trust_env=False：登录 Cookie 只发给配置的地址，不经过环境变量里的代理。
            with httpx.Client(transport=self._transport, timeout=USERINFO_TIMEOUT_SECONDS, trust_env=False) as client:
                response = client.get(url, headers={"Cookie": f"{SESSION_COOKIE}={session_token}"})
            response.raise_for_status()
            body = response.json()
            if not body["logged_in"]:
                return Identity("anonymous")
            email = body["email"].strip()
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
            # 只记异常类型：有的异常信息里带着请求头，也就是登录 Cookie
            logger.warning("向 OneLogin（%s）查询身份失败：%s", url, type(exc).__name__)
            return Identity("unavailable")
        return Identity("admin" if email.casefold() in self._settings.admin_email_set else "user", email)


def is_cross_origin(request: Request) -> bool:
    """浏览器从别的网页发来的请求。

    同属 hengrui.com 的其他网页发来的请求也会带上登录 Cookie，只看 Cookie 挡不住。
    优先看浏览器填写的 Sec-Fetch-Site（网页无法伪造，也不受反向代理改写 Host 影响），
    旧浏览器没有这个头时比较 Origin 和 Host。
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site not in ("same-origin", "none")
    origin = request.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != request.headers.get("host")


def require_admin(request: Request) -> str:
    """只给系统管理员调用的接口依赖它。返回操作人邮箱（AUTH_DISABLED 时为空字符串），用于写日志。"""
    if request.method not in SAFE_METHODS and is_cross_origin(request):
        raise HTTPException(status_code=403, detail="请求来自其他网页，已拒绝")
    identity = request.app.state.admin_check.identify(request.cookies.get(SESSION_COOKIE))
    if identity.role == "anonymous":
        raise HTTPException(status_code=401, detail="请先登录 CDSC 应用门户")
    if identity.role == "unavailable":
        raise HTTPException(status_code=503, detail="暂时无法确认身份，请稍后重试")
    if identity.role != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员可以操作")
    return identity.email
