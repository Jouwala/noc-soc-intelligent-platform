# -*- coding: utf-8 -*-
"""eflow_tt 空列补偿（2026-12-08）的离线回归测试。

背景：eFlow TT/WO 异步导出自 2026-11-13 起不再被上游登记，同步退路 base/list
不返回 hub_site / vip_site / down_site_count。补偿只做一件事：**用本地权威表把
空值补上，绝不覆盖上游已有值**。

用临时 sqlite 库跑，不联网、不读生产库。
"""
from __future__ import annotations

import sqlite3

import pytest

from backend.services.eflow import sync_from_eflow_api as S


def _make_db(tmp_path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "app.db")
    conn.execute("CREATE TABLE eflow_site (site_id TEXT, hubsite TEXT, vipsite TEXT)")
    conn.execute("CREATE TABLE history_alarm (id TEXT, impact_site_number TEXT)")
    conn.execute(
        "CREATE TABLE eflow_tt (tt_no TEXT, site_id TEXT, alarm_id TEXT, "
        "hub_site TEXT, vip_site TEXT, down_site_count TEXT)"
    )
    conn.execute("INSERT INTO eflow_site VALUES ('4019', 'Yes', 'No')")
    conn.execute("INSERT INTO eflow_site VALUES ('4037', 'No', 'Yes')")
    conn.execute("INSERT INTO history_alarm VALUES ('a1', '8')")
    # 行 1：三列都空 → 全部补
    conn.execute("INSERT INTO eflow_tt VALUES ('TT1', '4019', 'a1', NULL, '', NULL)")
    # 行 2：上游已有值 → 一个都不能改
    conn.execute("INSERT INTO eflow_tt VALUES ('TT2', '4037', NULL, 'No', 'Yes', '3')")
    # 行 3：站点查不到、告警查不到 → 保持空
    conn.execute("INSERT INTO eflow_tt VALUES ('TT3', '9999', 'zz', NULL, NULL, NULL)")
    conn.commit()
    return conn


def test_backfill_fills_only_empty_values(tmp_path, monkeypatch):
    monkeypatch.setenv("EFLOW_TT_BACKFILL", "1")
    conn = _make_db(tmp_path)
    filled = S._backfill_tt_site_fields(conn)
    assert filled == {"hubSite": 1, "vipSite": 1, "downSiteCount": 1}

    rows = {r[0]: r[1:] for r in conn.execute(
        "SELECT tt_no, hub_site, vip_site, down_site_count FROM eflow_tt")}
    assert rows["TT1"] == ("Yes", "No", "8")      # 空值被补
    assert rows["TT2"] == ("No", "Yes", "3")      # 上游值原样保留
    assert rows["TT3"] == (None, None, None)      # 查不到就留空，不猜
    conn.close()


def test_backfill_is_idempotent(tmp_path, monkeypatch):
    """第二遍不应再改任何行（补过的行已不是空值）。"""
    monkeypatch.setenv("EFLOW_TT_BACKFILL", "1")
    conn = _make_db(tmp_path)
    S._backfill_tt_site_fields(conn)
    assert S._backfill_tt_site_fields(conn) == {}
    conn.close()


def test_backfill_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("EFLOW_TT_BACKFILL", "0")
    conn = _make_db(tmp_path)
    assert S._backfill_tt_site_fields(conn) == {}
    assert conn.execute("SELECT hub_site FROM eflow_tt WHERE tt_no='TT1'").fetchone()[0] is None
    conn.close()


def test_backfill_tolerates_missing_source_tables(tmp_path, monkeypatch):
    """源表缺失（新装库/测试库）时只记 warning，不抛异常、不改任何行。"""
    monkeypatch.setenv("EFLOW_TT_BACKFILL", "1")
    conn = sqlite3.connect(tmp_path / "bare.db")
    conn.execute("CREATE TABLE eflow_tt (tt_no TEXT, site_id TEXT, alarm_id TEXT, "
                 "hub_site TEXT, vip_site TEXT, down_site_count TEXT)")
    conn.execute("INSERT INTO eflow_tt VALUES ('TT1', '4019', 'a1', NULL, NULL, NULL)")
    conn.commit()
    assert S._backfill_tt_site_fields(conn) == {}
    conn.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
