# -*- coding: utf-8 -*-
"""MS Network Availability 日报本地化回归测试。

2026-12-25 之后远程库停在旧日期，而图片任务每天仍在重画，导致邮件持续发旧图。
本测试锁死两条本地化约束：
1. 发信任务只读本机 data/ran_ume 产物，不再从 192.168.100.19 FTP 下载；数据/图片过期时拒发；
2. 图片筛选只取 Availability 图表，避免把别的 PNG 混进邮件。
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _make_images(tmp_path: Path, age_days: int = 0) -> None:
    for name in ("Availability-NW.png", "Availability-Regular.png",
                 "Availability-COOL.png", "Availability-ERA.png"):
        f = tmp_path / name
        f.write_bytes(b"png")
        if age_days:
            old = (datetime.now() - timedelta(days=age_days)).timestamp()
            import os
            os.utime(f, (old, old))


def test_run_ran_availability_uses_local_images(monkeypatch, tmp_path):
    from backend.services.email import kpi_email_report as kpi
    from backend.services.email import email_recipient_store as recipients
    from backend.services.ran import ran_ume_service as ran_ume

    _make_images(tmp_path)
    today = datetime.now(timezone.utc).date().isoformat()
    monkeypatch.setattr(ran_ume, "AVAILABILITY_OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(ran_ume, "availability_data_latest_date", lambda: today)
    monkeypatch.setattr(recipients, "get_email_recipients",
                        lambda key, to=None, cc=None: ("to@example.com", "cc@example.com"))
    monkeypatch.setattr(kpi, "_CACHE_ROOT", tmp_path / "_cache")
    captured = {}

    def fake_run_script(**kwargs):
        captured.update(kwargs)
        return {"success": True}

    monkeypatch.setattr(kpi, "_run_script", fake_run_script)

    assert kpi.run_ran_availability()["success"] is True
    assert Path(captured["data_dir"]) == tmp_path
    assert captured["name_filter"] == "Availability"
    assert captured["no_excel"] is True
    assert captured["to"] == "to@example.com"
    assert [p.name for p in captured["images"]] == [
        "Availability-COOL.png", "Availability-ERA.png",
        "Availability-NW.png", "Availability-Regular.png",
    ]


def test_run_ran_availability_refuses_empty_recipients(monkeypatch):
    from backend.services.email import kpi_email_report as kpi
    from backend.services.email import email_recipient_store as recipients

    monkeypatch.setattr(recipients, "get_email_recipients",
                        lambda key, to=None, cc=None: (None, ""))
    monkeypatch.setattr(kpi, "_run_script",
                        lambda **kwargs: pytest.fail("空名单不应触发发送"))

    with pytest.raises(RuntimeError, match="收件人名单为空"):
        kpi.run_ran_availability()


def test_run_ran_availability_refuses_stale_data(monkeypatch, tmp_path):
    from backend.services.email import kpi_email_report as kpi
    from backend.services.email import email_recipient_store as recipients
    from backend.services.ran import ran_ume_service as ran_ume

    _make_images(tmp_path)
    monkeypatch.setattr(recipients, "get_email_recipients",
                        lambda key, to=None, cc=None: ("to@example.com", "cc@example.com"))
    monkeypatch.setattr(ran_ume, "AVAILABILITY_OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(ran_ume, "availability_data_latest_date", lambda: "2026-12-20")
    monkeypatch.setattr(kpi, "_run_script",
                        lambda **kwargs: pytest.fail("旧数据不应触发发送"))

    with pytest.raises(RuntimeError, match="拒绝发送旧日报"):
        kpi.run_ran_availability()


def test_find_availability_images_only_matches_availability(tmp_path):
    from backend.services.ran.ran_ume_service import find_availability_images

    _make_images(tmp_path)
    (tmp_path / "OtherChart.png").write_bytes(b"png")
    names = [p.name for p in find_availability_images(tmp_path)]
    assert names == [
        "Availability-COOL.png", "Availability-ERA.png",
        "Availability-NW.png", "Availability-Regular.png",
    ]
