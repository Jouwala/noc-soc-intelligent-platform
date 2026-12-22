# -*- coding: utf-8 -*-
"""eFlow HTTP 响应解析失败时关闭坏连接并带诊断重试（2026-12-22）。"""
import pytest

from backend.services.eflow import eflow_api_client as api


class _FakeSocket:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    def sendall(self, _data):
        pass

    def recv(self, _n):
        return self._chunks.pop(0) if self._chunks else b""


def test_bad_response_closes_socket_before_retry(monkeypatch, caplog):
    sockets = [
        _FakeSocket([b"<html>gateway error</html>", b""]),
        _FakeSocket([b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\n{}", b""]),
    ]
    closed = []
    sleeps = []
    monkeypatch.setattr(api, "_get_thread_socket", lambda: sockets.pop(0))
    monkeypatch.setattr(api, "_close_thread_socket", lambda: closed.append(1))
    monkeypatch.setattr(api, "_retry_delay", lambda attempt: 0.01 * (attempt + 1))
    monkeypatch.setattr(api.time, "sleep", sleeps.append)

    status, _headers, _header_part, body = api._http_request("GET", "/x", max_retries=2)

    assert "200" in status and body == b"{}"
    assert closed == [1], "解析失败后必须先丢弃坏连接"
    assert sleeps == [0.01]
    assert "bytes=26" in caplog.text and "gateway error" in caplog.text


def test_bad_response_exhausts_retries_with_same_error(monkeypatch, caplog):
    sockets = [_FakeSocket([b"junk", b""]) for _ in range(3)]
    closed = []
    monkeypatch.setattr(api, "_get_thread_socket", lambda: sockets.pop(0))
    monkeypatch.setattr(api, "_close_thread_socket", lambda: closed.append(1))
    monkeypatch.setattr(api, "_retry_delay", lambda attempt: 0.0)
    monkeypatch.setattr(api.time, "sleep", lambda _: None)

    with pytest.raises(api.EflowApiError, match="^Cannot parse HTTP response$"):
        api._http_request("GET", "/x", max_retries=2)

    assert len(closed) == 3
    assert "after 3 attempts" in caplog.text and "preview='junk'" in caplog.text
