# -*- coding: utf-8 -*-
"""Open WebUI → whatsapp-kb-bot 服务间网关的无网络回归。

锁住的安全性质：
- 没有/错误专用令牌、真实来源 IP 不在白名单、令牌未配置 → 拒绝且不碰上游；
- 来源 IP 走 uvicorn `ProxyHeadersMiddleware` 还原后的对端地址：经本机 nginx
  才采信 X-Forwarded-For；局域网主机直连并伪造 X-Real-IP / X-Forwarded-For 仍 403；
- 无论请求体夹带什么，转发给 bot 的 `privileged` 永远是 False；
- 成功响应原样透传（供 Open WebUI Pipe 取 answer/channel/tool）；
- bot 未就绪 → 503（不抛裸异常），上游 5xx → 502 + 脱敏后的 detail。
"""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend.routers import owu_bot_gateway as gw

TOKEN = "t" * 64
GOOD_IP = "192.168.100.27"


def _headers(token=TOKEN, ip=GOOD_IP, header_name=None, xff=None):
    # 真实 nginx 两个头都会写；uvicorn ProxyHeadersMiddleware 只读取 XFF。
    h = {"X-Real-IP": ip, "X-Forwarded-For": ip if xff is None else xff}
    if token is not None:
        h[header_name or gw.TOKEN_HEADER] = token
    return h


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setenv(gw.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(gw.ALLOW_IPS_ENV, GOOD_IP)

    state = {"ensure": 0, "payload": None, "ensure_result": {"status": "running"}}

    def fake_ensure():
        state["ensure"] += 1
        return state["ensure_result"]

    def fake_call(payload):
        state["payload"] = payload
        return httpx.Response(
            200,
            json={
                "ok": True,
                "answer": "告警码 99933 → SITE DOWN DUE TO POWER OFF",
                "answered": True,
                "channel": "lookup",
                "tool": "lookup_alarm_code",
                "via": "rule",
                "model": "qwen2.5:7b-instruct",
                "ms": 718,
            },
        )

    monkeypatch.setattr(gw.portal_qa_ctl, "ensure_service", fake_ensure)
    monkeypatch.setattr(gw, "_call_bot", fake_call)
    app = FastAPI()
    app.include_router(gw.router)
    # 模拟生产 uvicorn --proxy-headers --forwarded-allow-ips 127.0.0.1 的栈：
    # 原始 TCP 对端是 TestClient 的回环地址，只有它被信任时转发头才会改写 client。
    wrapped = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")
    state["app"] = wrapped
    return TestClient(wrapped, client=("127.0.0.1", 50000)), state


def _ask(client, body, headers=None):
    return client.post(
        gw.ASK_PATH,
        json=body,
        headers=_headers() if headers is None else headers,
    )


def test_route_is_post_and_path_is_exact():
    assert gw.ASK_PATH == "/api/integrations/openwebui-bot/ask"
    assert "openwebui-bot" in gw.ASK_PATH


def test_missing_token_is_rejected_without_touching_upstream(gateway):
    client, state = gateway
    r = _ask(client, {"question": "hi"}, _headers(token=None))
    assert r.status_code == 403
    assert state["ensure"] == 0 and state["payload"] is None


def test_wrong_token_is_rejected_without_touching_upstream(gateway):
    client, state = gateway
    r = _ask(client, {"question": "hi"}, _headers(token="x" * 64))
    assert r.status_code == 403
    assert state["ensure"] == 0 and state["payload"] is None


def test_disallowed_source_ip_is_rejected_even_with_valid_token(gateway):
    client, state = gateway
    r = _ask(client, {"question": "hi"}, _headers(ip="192.168.100.99"))
    assert r.status_code == 403
    assert state["ensure"] == 0 and state["payload"] is None


def test_direct_lan_peer_cannot_spoof_external_headers(gateway):
    """局域网主机直连后端并伪造 X-Real-IP/XFF=.27，有正确令牌也必须 403。"""
    _, state = gateway
    client = TestClient(state["app"], client=("192.168.100.99", 50000))
    r = _ask(client, {"question": "kakata city"})
    assert r.status_code == 403
    assert state["ensure"] == 0 and state["payload"] is None


def test_proxy_chain_uses_real_rightmost_untrusted_client_not_spoofed_left(gateway):
    """经 nginx 时客户端可在 XFF 左端塞假 .27；真实来源 .99 追加在最右端，应拒绝。"""
    client, state = gateway
    forged = _headers(
        ip=GOOD_IP,
        xff=f"{GOOD_IP}, 192.168.100.99",
    )
    r = _ask(client, {"question": "kakata city"}, forged)
    assert r.status_code == 403
    assert state["ensure"] == 0 and state["payload"] is None


def test_allowed_peer_direct_request_with_valid_token_and_no_proxy_headers(gateway):
    """白名单对端本身（可不经 nginx）带正确令牌仍可通过。"""
    client, state = gateway
    r = client.post(
        gw.ASK_PATH,
        json={"question": "kakata city"},
        headers={gw.TOKEN_HEADER: TOKEN},
    )
    # 原始对端是回环且没有转发头：client 仍是 127.0.0.1，不在白名单 → 403。
    assert r.status_code == 403
    direct_allowed = TestClient(state["app"], client=(GOOD_IP, 50000))
    r2 = direct_allowed.post(
        gw.ASK_PATH,
        json={"question": "kakata city"},
        headers={gw.TOKEN_HEADER: TOKEN},
    )
    assert r2.status_code == 200


def test_unconfigured_token_fails_closed_with_503(gateway, monkeypatch):
    client, state = gateway
    monkeypatch.delenv(gw.TOKEN_ENV, raising=False)
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 503
    assert state["ensure"] == 0 and state["payload"] is None


def test_short_token_is_not_accepted_as_configured(gateway, monkeypatch):
    client, _ = gateway
    short = "short"
    monkeypatch.setenv(gw.TOKEN_ENV, short)
    r = _ask(client, {"question": "hi"}, _headers(token=short))
    assert r.status_code == 503


def test_success_forwards_body_and_never_privileged(gateway):
    client, state = gateway
    r = _ask(
        client,
        {
            "question": "  告警码 99933 是什么意思？  ",
            "lang": "zh",
            "clientId": "owu:bb2d2d26:chat-1",
            "user": "jouwalamiaoyin@gmail.com",
            # 恶意夹带：模型默认忽略额外字段；即使将来允许 extra，也必须被覆盖成 False
            "privileged": True,
        },
    )
    assert r.status_code == 200
    assert state["ensure"] == 1
    assert state["payload"] == {
        "question": "告警码 99933 是什么意思？",
        "clientId": "owu:bb2d2d26:chat-1",
        "user": "jouwalamiaoyin@gmail.com",
        "privileged": False,
        "lang": "zh",
    }
    data = r.json()
    assert data["answered"] is True
    assert data["answer"].startswith("告警码 99933")
    assert data["channel"] == "lookup"
    assert data["tool"] == "lookup_alarm_code"


def test_client_id_is_namespaced_and_identity_trimmed(gateway):
    client, state = gateway
    r = _ask(
        client,
        {"question": "hi", "clientId": "chat-abc", "user": "  admin  "},
        _headers(),
    )
    assert r.status_code == 200
    assert state["payload"]["clientId"] == "owu:chat-abc"
    assert state["payload"]["user"] == "admin"
    assert state["payload"]["privileged"] is False


def test_empty_client_id_falls_back_to_user_namespace(gateway):
    client, state = gateway
    r = _ask(client, {"question": "hi", "user": "alice"})
    assert r.status_code == 200
    assert state["payload"]["clientId"] == "owu:alice"


def test_lang_is_auto_when_omitted(gateway):
    client, state = gateway
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 200
    assert "lang" not in state["payload"]


def test_blank_question_is_400(gateway):
    client, state = gateway
    r = _ask(client, {"question": "   "})
    assert r.status_code == 400
    assert state["ensure"] == 0


def test_question_over_limit_is_422(gateway):
    client, state = gateway
    r = _ask(client, {"question": "x" * (gw.MAX_QUESTION_CHARS + 1)})
    assert r.status_code == 422
    assert state["ensure"] == 0


def test_service_missing_returns_503(gateway):
    client, state = gateway
    state["ensure_result"] = {"status": "missing", "error": "not installed"}
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 503
    assert state["payload"] is None


def test_upstream_connection_error_returns_503(gateway, monkeypatch):
    client, _ = gateway

    def boom(payload):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(gw, "_call_bot", boom)
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 503


def test_upstream_500_becomes_502_with_detail(gateway, monkeypatch):
    client, _ = gateway
    monkeypatch.setattr(
        gw,
        "_call_bot",
        lambda payload: httpx.Response(500, json={"ok": False, "error": "模型不可用"}),
    )
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 502
    assert r.json()["detail"] == "模型不可用"


def test_upstream_400_passthrough_as_400(gateway, monkeypatch):
    client, _ = gateway
    monkeypatch.setattr(
        gw,
        "_call_bot",
        lambda payload: httpx.Response(400, json={"ok": False, "error": "问题不能为空"}),
    )
    r = _ask(client, {"question": "hi"})
    assert r.status_code == 400
    assert r.json()["detail"] == "问题不能为空"


def test_admin_source_ip_can_be_configured_by_env(gateway, monkeypatch):
    client, _ = gateway
    monkeypatch.setenv(gw.ALLOW_IPS_ENV, f"192.168.100.99, {GOOD_IP}")
    r = _ask(client, {"question": "hi"}, _headers(ip="192.168.100.99"))
    assert r.status_code == 200
