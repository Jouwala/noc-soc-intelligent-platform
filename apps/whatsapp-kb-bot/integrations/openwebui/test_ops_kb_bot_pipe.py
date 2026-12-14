# -*- coding: utf-8 -*-
"""Open WebUI KB Bot Pipe 的无网络单测（不依赖 Open WebUI 运行环境）。"""

import asyncio
import importlib.util
import ssl
from pathlib import Path

import httpx
import pytest


def _load():
    path = Path(__file__).with_name("ops_kb_bot_pipe.py")
    spec = importlib.util.spec_from_file_location("ops_kb_bot_pipe_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = _load()


def test_last_user_question_prefers_unwrapped_prompt():
    body = {"messages": [{"role": "user", "content": "<source>noise</source> real question"}]}
    assert mod._last_user_question(body, {"base_user_prompt": "real question"}) == "real question"
    assert mod._last_user_question({"messages": [{"role": "user", "content": "plain"}]}, None) == "plain"
    multi = {"messages": [{"role": "user", "content": [{"type": "text", "text": "part1"}, {"type": "image"}]}]}
    assert mod._last_user_question(multi, {}) == "part1"


def test_identity_sanitizes_id_and_uses_email_for_bot_acl():
    uid, who = mod._identity({"id": "user id/1", "email": "alice@example.com", "name": "Alice"})
    assert uid == "user_id_1"
    assert who == "alice@example.com"
    assert mod._identity(None) == ("anonymous", "")


class _FakeClient:
    captured = {}
    response = None

    def __init__(self, **kwargs):
        _FakeClient.captured["client_kwargs"] = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        _FakeClient.captured.update(url=url, json=json, headers=headers)
        return _FakeClient.response


def _run_pipe(monkeypatch, response, valves=None, user=None, chat_id="chat-1"):
    _FakeClient.response = response
    _FakeClient.captured.clear()
    monkeypatch.setattr(mod.httpx, "AsyncClient", _FakeClient)
    p = mod.Pipe()
    p.valves.BOT_TOKEN = "unit-test-token"
    if valves:
        for k, v in valves.items():
            setattr(p.valves, k, v)
    events = []

    async def emit(ev):
        events.append(ev)

    async def main():
        body = {"messages": [{"role": "user", "content": "告警码 99933 是什么意思？"}]}
        return await p.pipe(
            body,
            __user__=user or {"id": "u-1", "email": "noc@noc.example"},
            __event_emitter__=emit,
            __chat_id__=chat_id,
            __metadata__={},
        )

    result = asyncio.run(main())
    return result, events


def _ok(answer="告警码 99933 → SITE DOWN DUE TO POWER OFF"):
    return httpx.Response(
        200,
        json={"ok": True, "answer": answer, "answered": True, "channel": "lookup", "tool": "lookup_alarm_code"},
    )


def test_pipe_sends_trusted_identity_and_never_privileged(monkeypatch):
    result, events = _run_pipe(monkeypatch, _ok())
    cap = _FakeClient.captured
    assert result.startswith("告警码 99933")
    assert cap["url"] == mod.Pipe().valves.ASK_URL
    assert cap["json"] == {
        "question": "告警码 99933 是什么意思？",
        "clientId": "owu:u-1:chat-1",
        "user": "noc@noc.example",
    }
    assert "privileged" not in cap["json"]
    assert cap["headers"][mod.TOKEN_HEADER] == "unit-test-token"
    assert events[0]["data"]["done"] is False
    assert events[-1]["data"]["done"] is True
    assert "lookup" in events[-1]["data"]["description"]


def test_pipe_uses_internal_ca_context_when_ca_pem_is_set(monkeypatch):
    ca = (Path(__file__).resolve().parents[2] / "certs" / "liberia-noc-ca.pem").read_text(encoding="utf-8")
    _run_pipe(monkeypatch, _ok(), valves={"CA_PEM": ca})
    verify = _FakeClient.captured["client_kwargs"]["verify"]
    assert isinstance(verify, ssl.SSLContext)
    assert _FakeClient.captured["client_kwargs"]["timeout"].read == mod.ASK_TIMEOUT_SECONDS


def test_pipe_verify_false_only_when_explicitly_configured(monkeypatch):
    _run_pipe(monkeypatch, _ok(), valves={"VERIFY_TLS": False, "CA_PEM": "ignored"})
    assert _FakeClient.captured["client_kwargs"]["verify"] is False


def test_pipe_truncates_question_to_gateway_limit(monkeypatch):
    monkeypatch.setattr(
        mod, "_last_user_question", lambda body, meta: "x" * (mod.MAX_QUESTION_CHARS + 100)
    )
    _run_pipe(monkeypatch, _ok())
    assert len(_FakeClient.captured["json"]["question"]) == mod.MAX_QUESTION_CHARS


def test_pipe_requires_token(monkeypatch):
    with pytest.raises(RuntimeError, match="BOT_TOKEN"):
        _run_pipe(monkeypatch, _ok(), valves={"BOT_TOKEN": ""})


def test_pipe_maps_gateway_error_to_runtime_error(monkeypatch):
    resp = httpx.Response(503, json={"detail": "问答服务暂时不可用"})
    with pytest.raises(RuntimeError, match="问答服务暂时不可用"):
        _run_pipe(monkeypatch, resp)


def test_pipe_returns_fallback_when_answer_empty(monkeypatch):
    result, _ = _run_pipe(monkeypatch, _ok(answer=""))
    assert "没有返回内容" in result
