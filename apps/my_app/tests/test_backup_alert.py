# -*- coding: utf-8 -*-
"""P4：备份失败/降级主动告警的离线测试。

告警复用 ops/agent-nudge/status_probe.py 的现有内部微信推送通道；测试只注入
假 sender 或使用 --dry-run，不访问网络、不读取真实凭据。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[2]
ALERT_MODULE = PROJECT_ROOT / "ops" / "backup" / "backup_alert.py"


def _load_alert_module():
    spec = importlib.util.spec_from_file_location("olbr_backup_alert", ALERT_MODULE)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


alert = _load_alert_module()


def _state(status: str, **extra) -> dict:
    base = {
        "status": status,
        "backup_id": "20261231-013000",
        "started_utc": "2026-12-31T01:30:00Z",
        "finished_utc": "2026-12-31T01:35:00Z",
        "duration_seconds": 300.0,
        "published": False,
        "error": "pg_dump 失败（exit=1）",
    }
    base.update(extra)
    return base


def test_build_alert_only_for_failed_or_degraded():
    assert alert.build_alert(_state("success")) is None

    failed_title, failed_body = alert.build_alert(_state("failed"))
    assert "失败" in failed_title
    assert "20261231-013000" in failed_body
    assert "pg_dump 失败" in failed_body
    assert "旧备份未清理" in failed_body

    degraded_title, degraded_body = alert.build_alert(
        _state("degraded", published=True, error="retention 清理失败")
    )
    assert "降级" in degraded_title
    assert "新备份集已完整发布" in degraded_body
    assert "保留清理失败" in degraded_body


def test_notify_skips_success_and_sends_failure():
    calls = []

    def fake_sender(title, body):
        calls.append((title, body))
        return {"success": True, "backend": "fake", "error": ""}

    skipped = alert.notify_backup(_state("success"), sender=fake_sender)
    assert skipped["skipped"] is True
    assert calls == []

    sent = alert.notify_backup(_state("failed"), sender=fake_sender)
    assert sent["sent"] is True
    assert sent["backend"] == "fake"
    assert len(calls) == 1
    assert "数据备份失败" in calls[0][0]
    assert "20261231-013000" in calls[0][1]


def test_sender_exception_is_reported_without_raising():
    def broken_sender(_title, _body):
        raise RuntimeError("通道不可用")

    result = alert.notify_backup(_state("failed"), sender=broken_sender)
    assert result["sent"] is False
    assert "RuntimeError" in result["error"]


def test_dry_run_prints_alert_without_network(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "last-backup.json"
    state_file.write_text(json.dumps(_state("failed"), ensure_ascii=False), encoding="utf-8")

    def forbidden_sender(_title, _body):  # pragma: no cover - 被调用即证明测试失败
        raise AssertionError("dry-run 不应访问推送通道")

    monkeypatch.setattr(alert, "_default_sender", forbidden_sender)
    rc = alert.main(["--state-file", str(state_file), "--dry-run"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True
    assert "数据备份失败" in out["title"]
    assert "pg_dump 失败" in out["body"]


def test_error_summary_is_single_line_and_bounded():
    long_error = "第一行\n第二行\n" + "x" * 900
    _title, body = alert.build_alert(_state("failed", error=long_error, published=False))
    error_line = [line for line in body.splitlines() if line.startswith("错误：")][0]
    assert "\n" not in error_line
    assert len(error_line) <= len("错误：") + alert.MAX_ERROR_CHARS + 1
