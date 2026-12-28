# -*- coding: utf-8 -*-
"""NL2SQL 提示词 / 上游报错文案 / 请求参数 的回归测试（2026-12-28）。"""

import pytest
import requests

from backend.services import nl2sql_service as nl2sql


class _Resp:
    def __init__(self, status=200, text="", data=None):
        self.status_code = status
        self.text = text
        self._data = data

    def json(self):
        return self._data


class TestSystemPrompt:
    def test_limit_hint_matches_guard_max_limit(self):
        """提示词里的 LIMIT 上限必须与 sql_guard.MAX_LIMIT 同口径（曾写 1000 → 悄悄截断）。"""
        assert f"(max {nl2sql.MAX_LIMIT}" in nl2sql.SYSTEM_PROMPT

    def test_max_tokens_is_roomy(self):
        """宽表（history_alarm 175 列）多列 SQL 可能超 1200 tokens 被截半句。"""
        assert nl2sql.NL2SQL_MAX_TOKENS >= 2000


def test_provider_payload_uses_max_tokens_constant(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None, verify=None):
        captured.update(json)
        return _Resp(200, "", {"choices": [{"message": {"content": "SELECT 1"}}]})

    monkeypatch.setattr(requests, "post", fake_post)
    out = nl2sql._call_provider(
        "deepseek", "k", "m", base_url="", messages=[{"role": "user", "content": "hi"}],
    )
    assert out == "SELECT 1"
    assert captured["max_tokens"] == nl2sql.NL2SQL_MAX_TOKENS


class TestFriendlyProviderErrors:
    def test_timeout_says_timeout(self, monkeypatch):
        def fake_post(*a, **k):
            raise requests.exceptions.Timeout("Read timed out")

        monkeypatch.setattr(requests, "post", fake_post)
        with pytest.raises(nl2sql.Nl2SqlError) as ei:
            nl2sql._call_provider(
                "deepseek", "k", "m", base_url="", messages=[{"role": "user", "content": "hi"}],
            )
        assert "超时" in str(ei.value)

    def test_connection_error_says_unreachable(self, monkeypatch):
        def fake_post(*a, **k):
            raise requests.exceptions.ConnectionError("Name or service not known")

        monkeypatch.setattr(requests, "post", fake_post)
        with pytest.raises(nl2sql.Nl2SqlError) as ei:
            nl2sql._call_provider(
                "deepseek", "k", "m", base_url="", messages=[{"role": "user", "content": "hi"}],
            )
        assert "连不上" in str(ei.value)

    def test_401_says_key_invalid_and_keeps_detail(self):
        msg = nl2sql._friendly_http_error(
            401, '{"error": {"message": "Incorrect API key provided"}}',
        )
        assert "API Key 无效" in msg
        assert "HTTP 401" in msg
        assert "Incorrect API key provided" in msg

    def test_429_says_quota(self):
        assert "额度不足" in nl2sql._friendly_http_error(429, "{}")

    def test_404_says_model_or_endpoint(self):
        msg = nl2sql._friendly_http_error(404, '{"error": {"message": "model not found"}}')
        assert "模型或推理端点不存在" in msg and "model not found" in msg

    def test_5xx_says_unavailable(self):
        assert "暂时不可用" in nl2sql._friendly_http_error(502, "Bad Gateway")

    def test_non_json_body_is_truncated(self):
        msg = nl2sql._friendly_http_error(400, "x" * 500)
        assert "HTTP 400" in msg
        assert len(msg) < 260

    def test_call_provider_uses_friendly_message_for_non_200(self, monkeypatch):
        monkeypatch.setattr(
            requests, "post",
            lambda *a, **k: _Resp(401, '{"error": {"message": "Invalid key"}}', {}),
        )
        with pytest.raises(nl2sql.Nl2SqlError) as ei:
            nl2sql._call_provider(
                "deepseek", "k", "m", base_url="", messages=[{"role": "user", "content": "hi"}],
            )
        assert "API Key 无效" in str(ei.value)
