# -*- coding: utf-8 -*-
"""MS Assistent 的 KB Bot 预取 Filter（inlet）无网络单测。"""

import asyncio
import importlib.util
from pathlib import Path

import httpx


def _load():
    path = Path(__file__).with_name("ops_kb_bot_filter.py")
    spec = importlib.util.spec_from_file_location("ops_kb_bot_filter_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mod = _load()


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


def _body(q="今天有多少 TT 还没闭环？"):
    return {
        "model": "deepseek-flash",
        "messages": [
            {"role": "system", "content": "原有 MS Assistent 系统提示"},
            {"role": "user", "content": q},
        ],
        "tool_ids": ["eflow_tt_data", "ops_kb_bot_ask"],
    }


def _run(monkeypatch, response, body=None, valves=None):
    _FakeClient.response = response
    _FakeClient.captured.clear()
    monkeypatch.setattr(mod.httpx, "AsyncClient", _FakeClient)
    f = mod.Filter()
    f.valves.BOT_TOKEN = "unit-test-token"
    if valves:
        for k, v in valves.items():
            setattr(f.valves, k, v)
    events = []

    async def emit(ev):
        events.append(ev)

    out = asyncio.run(
        f.inlet(
            body if body is not None else _body(),
            __user__={"id": "u-1", "email": "ops-user@example.invalid"},
            __chat_id__="chat-1",
            __event_emitter__=emit,
            __metadata__={},
        )
    )
    return out, events


def _answered(answer="2026-12-14 工单 72 / 未闭环 59"):
    return httpx.Response(
        200,
        json={"ok": True, "answered": True, "answer": answer, "channel": "stats", "tool": "query_tickets"},
    )


def test_inlet_injects_authoritative_answer_and_clears_tools(monkeypatch):
    original = _body()
    out, events = _run(monkeypatch, _answered(), body=original)
    assert out["tool_ids"] == []
    sys_text = out["messages"][0]["content"]
    assert "原有 MS Assistent 系统提示" in sys_text
    assert "2026-12-14 工单 72 / 未闭环 59" in sys_text
    assert "原样" in sys_text and "不得重算" in sys_text
    assert out["messages"][-1]["content"] == "今天有多少 TT 还没闭环？"
    cap = _FakeClient.captured
    assert cap["json"] == {
        "question": "今天有多少 TT 还没闭环？",
        "clientId": "owu:ms:u-1:chat-1",
        "user": "ops-user@example.invalid",
    }
    assert "privileged" not in cap["json"]
    assert cap["headers"][mod.TOKEN_HEADER] == "unit-test-token"
    assert events[0]["data"]["done"] is False
    assert events[-1]["data"]["done"] is True
    assert "stats" in events[-1]["data"]["description"]


def test_inlet_falls_back_unchanged_when_not_answered(monkeypatch):
    resp = httpx.Response(200, json={"ok": True, "answered": False, "answer": "未找到", "channel": "kb"})
    b = _body("随便聊聊")
    out, _ = _run(monkeypatch, resp, body=b)
    assert out["messages"][0]["content"] == "原有 MS Assistent 系统提示"
    assert out["tool_ids"] == ["eflow_tt_data", "ops_kb_bot_ask"]


def test_inlet_falls_back_unchanged_on_gateway_error(monkeypatch):
    b = _body()
    out, _ = _run(monkeypatch, httpx.Response(503, json={"detail": "不可用"}), body=b)
    assert out["messages"][0]["content"] == "原有 MS Assistent 系统提示"
    assert out["tool_ids"] == ["eflow_tt_data", "ops_kb_bot_ask"]


def test_inlet_requires_token_leaves_body_untouched(monkeypatch):
    b = _body()
    out, _ = _run(monkeypatch, _answered(), body=b, valves={"BOT_TOKEN": ""})
    assert out["messages"][0]["content"] == "原有 MS Assistent 系统提示"
    assert out["tool_ids"] == ["eflow_tt_data", "ops_kb_bot_ask"]


def test_inlet_creates_system_message_when_none_exists(monkeypatch):
    b = _body()
    b["messages"] = [{"role": "user", "content": "告警码 99933 是什么意思？"}]
    out, _ = _run(monkeypatch, _answered("告警码 99933 → SITE DOWN DUE TO POWER OFF"), body=b)
    assert out["messages"][0]["role"] == "system"
    assert "SITE DOWN DUE TO POWER OFF" in out["messages"][0]["content"]
    assert out["messages"][-1]["role"] == "user"


def test_inlet_handles_multimodal_part_content(monkeypatch):
    b = _body()
    b["messages"][-1]["content"] = [{"type": "text", "text": "告警码 99933 是什么意思？"}]
    out, _ = _run(monkeypatch, _answered(), body=b)
    assert _FakeClient.captured["json"]["question"] == "告警码 99933 是什么意思？"
    assert out["tool_ids"] == []


def test_inlet_uses_internal_ca_context(monkeypatch):
    ca = (Path(__file__).resolve().parents[2] / "certs" / "liberia-noc-ca.pem").read_text(encoding="utf-8")
    _run(monkeypatch, _answered(), valves={"CA_PEM": ca})
    assert _FakeClient.captured["client_kwargs"]["verify"].__class__.__name__ == "SSLContext"


def test_inlet_skips_tiny_messages(monkeypatch):
    b = _body("嗯")
    out, _ = _run(monkeypatch, _answered(), body=b)
    assert "payload" not in _FakeClient.captured
    assert out["messages"][0]["content"] == "原有 MS Assistent 系统提示"
