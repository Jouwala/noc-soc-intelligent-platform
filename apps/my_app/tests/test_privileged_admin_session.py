# -*- coding: utf-8 -*-
"""`is_privileged` / `require_protected` 的特权边界（2026-12-08 修复）。

背景：2026-12-07 的收紧把「经代理的浏览器请求」判为远程后，`require_protected`
仍只认「本机直连 / X-API-Token」——**已登录的 admin 在页面上点「立即执行任务」也 403**
（实测 `POST /api/tasks/eflow_alarm_rules_collect/run`）。

本测试锁定三条性质：

1. 本机直连、正确 X-API-Token 仍然放行（内部脚本/调度/机器人不受影响）；
2. 浏览器经代理访问时，**已登录 admin 会话**放行；viewer / 未登录仍然 403；
3. 读取会话失败时**失败关闭**（宁可 403，不放行）。

纯离线：不连数据库、不读真实会话，只 monkeypatch `portal_auth.current_user`。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.security import is_privileged, require_protected
from backend.services.portal import portal_auth

LOOPBACK = "127.0.0.1"
PROXY_HEADERS = {"X-Real-IP": LOOPBACK, "X-Forwarded-For": LOOPBACK}


class _Conn:
    def __init__(self, host):
        self.host = host


class _Req:
    def __init__(self, peer, headers=None):
        self.client = _Conn(peer) if peer is not None else None
        self.headers = headers or {}


@pytest.fixture
def fake_session(monkeypatch):
    """把 portal_auth.current_user 换成可配置的假实现。"""
    state = {"user": None, "raises": False}

    def _current_user(_request):
        if state["raises"]:
            raise RuntimeError("session store down")
        return state["user"]

    monkeypatch.setattr(portal_auth, "current_user", _current_user)
    return state


def test_local_direct_is_privileged(fake_session):
    fake_session["user"] = None
    assert is_privileged(_Req(LOOPBACK)) is True


def test_proxied_admin_session_is_privileged(fake_session):
    """浏览器经 nginx（带转发头）访问：admin 登录后必须能触发任务，否则页面按钮全 403。"""
    fake_session["user"] = {"username": "admin", "role": "admin"}
    assert is_privileged(_Req(LOOPBACK, PROXY_HEADERS)) is True
    require_protected(_Req(LOOPBACK, PROXY_HEADERS))  # 不抛 = 放行


def test_remote_admin_session_is_privileged(fake_session):
    """**局域网/外网的 admin** 也必须能运行（不要求在本机）。

    经 nginx 反代时 uvicorn 用 X-Forwarded-For 还原出的对端是真实客户端 IP
    （如 192.168.100.77），`client_is_local` 为 False；但会话角色是 admin，
    require_protected 必须放行 —— 「只要是 admin，不管本机还是远程都能运行」。
    """
    fake_session["user"] = {"username": "admin", "role": "admin"}
    remote = _Req("192.168.100.77", {"X-Real-IP": "192.168.100.77",
                                     "X-Forwarded-For": "192.168.100.77"})
    assert is_privileged(remote) is True
    require_protected(remote)


def test_proxied_viewer_session_is_forbidden(fake_session):
    fake_session["user"] = {"username": "alice", "role": "viewer"}
    req = _Req(LOOPBACK, PROXY_HEADERS)
    assert is_privileged(req) is False
    with pytest.raises(HTTPException) as exc:
        require_protected(req)
    assert exc.value.status_code == 403


def test_proxied_anonymous_is_forbidden(fake_session):
    fake_session["user"] = None
    req = _Req(LOOPBACK, PROXY_HEADERS)
    assert is_privileged(req) is False
    with pytest.raises(HTTPException):
        require_protected(req)


def test_api_token_still_works(fake_session, monkeypatch):
    """机器调用（whatsapp-kb-bot 等）继续走令牌，不依赖会话。"""
    import backend.security as sec
    fake_session["user"] = None
    monkeypatch.setattr(sec, "API_TOKEN", "s3cret")
    assert is_privileged(_Req("10.1.2.3", {"X-API-Token": "s3cret"})) is True
    assert is_privileged(_Req("10.1.2.3", {"X-API-Token": "wrong"})) is False


def test_session_lookup_failure_fails_closed(fake_session):
    fake_session["raises"] = True
    req = _Req(LOOPBACK, PROXY_HEADERS)
    assert is_privileged(req) is False
    with pytest.raises(HTTPException):
        require_protected(req)


def test_role_case_and_whitespace_tolerated(fake_session):
    fake_session["user"] = {"username": "Admin", "role": "  ADMIN  "}
    assert is_privileged(_Req(LOOPBACK, PROXY_HEADERS)) is True
