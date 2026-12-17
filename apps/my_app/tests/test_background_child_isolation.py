# -*- coding: utf-8 -*-
"""后台重任务（PG 镜像）隔离到独立子进程的守卫。"""
import subprocess
import types

from backend.services.db import pg_mirror_daemon as daemon


def test_summary_from_child_parses_last_line():
    out = "[PG-MIRROR] 杂项日志\n{'ok': True, 'tables': 64, 'rows': 54348, 'failures': []}\n"
    assert daemon._summary_from_child(out)["tables"] == 64
    assert daemon._summary_from_child("not a dict") == {}
    assert daemon._summary_from_child("{'ok': True, 'tables': 0}") == {}


def test_mirror_child_runs_in_subprocess_and_returns_summary(monkeypatch):
    seen = {}
    cp = types.SimpleNamespace(
        returncode=0, stdout="{'ok': True, 'tables': 64, 'rows': 123, 'failures': []}\n", stderr=""
    )

    def fake_run_module(module, args=None, timeout=0):
        seen.update(module=module, args=args, timeout=timeout)
        return cp

    monkeypatch.setattr(daemon, "run_module", fake_run_module)
    out = daemon._run_mirror_child()
    assert seen["module"] == "backend.services.db.pg_mirror"
    assert out["tables"] == 64 and out["ok"] is True


def test_mirror_child_failure_is_non_fatal(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="python", timeout=240)

    monkeypatch.setattr(daemon, "run_module", boom)
    out = daemon._run_mirror_child()
    assert out["ok"] is False
    assert "240" in out["error"] or "timed out" in out["error"].lower()


def test_mirror_child_nonzero_without_summary_reports_error(monkeypatch):
    cp = types.SimpleNamespace(returncode=2, stdout="", stderr="traceback tail")
    monkeypatch.setattr(daemon, "run_module", lambda *a, **k: cp)
    out = daemon._run_mirror_child()
    assert out["ok"] is False and out["error"] == "returncode=2"


def test_mirror_child_zero_exit_without_summary_reports_protocol_error(monkeypatch):
    cp = types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(daemon, "run_module", lambda *a, **k: cp)
    out = daemon._run_mirror_child()
    assert out == {"ok": False, "error": "摘要协议无效"}
