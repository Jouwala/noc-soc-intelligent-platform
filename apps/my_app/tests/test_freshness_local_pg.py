# -*- coding: utf-8 -*-
"""新鲜度巡检的本地权威模式回归（2027-01-01）。

锁死：KPI_REMOTE_WRITE 关闭后，巡检必须查本机 PG 的 Begin Time 与覆盖，
不能再按旧远端库 / 回退 SQLite 文件判定，也不得为缺日再访问 .19。
"""
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def test_local_pg_authoritative_requires_pg_and_remote_write_off(monkeypatch):
    import backend.database as database
    from backend.services.db import local_kpi_write
    from backend.services.db import db_freshness_check as fc

    monkeypatch.setattr(database, "DB_MODE", "pg")
    monkeypatch.setattr(local_kpi_write, "remote_write_enabled", lambda: False)
    assert fc._local_pg_authoritative() is True

    monkeypatch.setattr(local_kpi_write, "remote_write_enabled", lambda: True)
    assert fc._local_pg_authoritative() is False

    monkeypatch.setattr(database, "DB_MODE", "sqlite")
    monkeypatch.setattr(local_kpi_write, "remote_write_enabled", lambda: False)
    assert fc._local_pg_authoritative() is False


def test_check_local_pg_table_semantics(monkeypatch):
    from backend.services.db import db_freshness_check as fc

    check = dict(db="demo.sqlite3", granularity="daily", run_by="00:00",
                 allow_empty=False, task_id="demo_task", task_cron="0 0 * * *",
                 service="demo::run")
    now = datetime(2027, 1, 2, 10, 0, 0)

    results, stale = [], []
    monkeypatch.setattr(fc, "_pg_window_max",
                        lambda schema, table, since: (None, "no_begin_time_col"))
    fc._check_local_pg_table(check, "demo", "T", now, results, stale)
    assert results[-1]["status"] == "skipped_empty"
    assert not stale

    results, stale = [], []
    monkeypatch.setattr(fc, "_pg_window_max",
                        lambda schema, table, since: (None, None))
    fc._check_local_pg_table(check, "demo", "T", now, results, stale)
    assert results[-1]["status"] == "STALE"
    assert stale and stale[-1]["db"] == "demo.T"

    results, stale = [], []
    monkeypatch.setattr(fc, "_pg_window_max",
                        lambda schema, table, since: ("2027-01-01 00:00:00", None))
    fc._check_local_pg_table(check, "demo", "T", now, results, stale)
    assert results[-1]["status"] == "ok"
    assert results[-1]["latest"] == "2027-01-01 00:00:00"
    assert not stale


def test_run_db_freshness_check_uses_local_pg_not_remote(monkeypatch):
    from backend.services.db import db_freshness_check as fc
    from backend.services.db import pg_schema_freshness as pf
    from backend.services.task import task_health_alert

    monkeypatch.setattr(fc, "_local_pg_authoritative", lambda: True)
    monkeypatch.setattr(fc, "_pg_list_tables", lambda schema: ["T1"])
    monkeypatch.setattr(fc, "_pg_window_max",
                        lambda schema, table, since: ("2027-01-01 00:00:00", None))

    def boom(*args, **kwargs):
        raise AssertionError("本地权威模式不应访问远端 API")

    monkeypatch.setattr(fc, "_api_list_tables", boom)
    monkeypatch.setattr(fc, "_api_window_max", boom)
    def no_fallback_reads(*args, **kwargs):
        raise AssertionError("本地权威模式不应读取 LOCAL_CHECKS 回退文件")

    monkeypatch.setattr(fc, "_check_local_table", no_fallback_reads)
    monkeypatch.setattr(fc, "_local_tables", no_fallback_reads)
    monkeypatch.setattr(fc, "_check_derived_table", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_source_file", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_app_db_table", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_task_execution_health",
                        lambda *a, **k: (True, 0, {}))
    monkeypatch.setattr(task_health_alert, "evaluate_and_notify",
                        lambda *a, **k: {})
    monkeypatch.setattr(pf, "check_all", lambda *a, **k: None)

    res = fc.run_db_freshness_check()
    assert res["check_mode"] == "local_pg"
    assert res["api_reachable"] is True
    assert any(d.get("scope") == "local_pg" for d in res["details"])
    assert not any(d.get("scope") == "local" for d in res["details"])


def test_run_db_freshness_check_marks_empty_local_schema_unreachable(monkeypatch):
    from backend.services.db import db_freshness_check as fc
    from backend.services.db import pg_schema_freshness as pf
    from backend.services.task import task_health_alert

    monkeypatch.setattr(fc, "_local_pg_authoritative", lambda: True)
    monkeypatch.setattr(fc, "_pg_list_tables", lambda schema: [])
    monkeypatch.setattr(fc, "_pg_window_max",
                        lambda schema, table, since: ("2027-01-01 00:00:00", None))
    monkeypatch.setattr(fc, "_check_local_table", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_derived_table", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_source_file", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_app_db_table", lambda *a, **k: None)
    monkeypatch.setattr(fc, "_check_task_execution_health",
                        lambda *a, **k: (True, 0, {}))
    monkeypatch.setattr(task_health_alert, "evaluate_and_notify",
                        lambda *a, **k: {})
    monkeypatch.setattr(pf, "check_all", lambda *a, **k: None)

    res = fc.run_db_freshness_check()
    assert res["check_mode"] == "local_pg"
    assert res["db_reachable"] == 0
    assert res["api_reachable"] is False
    assert res["success"] is False
    assert any("表清单为空" in str(s.get("reason", "")) for s in res["stale"])


def test_pg_schema_stale_does_not_query_remote_in_local_mode(monkeypatch):
    from backend.services.db import pg_schema_freshness as pf

    check = dict(
        label="demo", schema="ipran_ume", db="ipran_ume_kpi.sqlite3",
        column="Begin Time", lookback_days=2, max_age_hours=6.0,
        thin_ratio=0.5, task_id="demo_task", task_cron="0 * * * *",
        service="demo::run", write_path="demo", tables=("T1",))
    now = datetime(2027, 1, 2, 10, 0, 0)
    monkeypatch.setattr(pf, "_local_pg_authoritative", lambda: True)
    monkeypatch.setattr(pf, "_pg_day_counts",
                        lambda check, table, since: ({"2026-12-30": 10}, None))
    monkeypatch.setattr(pf, "_pg_max_time",
                        lambda check, table: ("2026-12-30 01:00:00", None))

    def boom(*args, **kwargs):
        raise AssertionError("本机权威模式不应为缺日对照远端")

    monkeypatch.setattr(pf, "_remote_has_day", boom)
    results, stale = [], []
    pf.check_pg_schema(check, now, results, stale)
    assert results[-1]["status"] == "STALE"
    assert "不再对照远端 .19" in stale[-1]["reason"]
