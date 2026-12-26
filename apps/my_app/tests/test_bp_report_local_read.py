# -*- coding: utf-8 -*-
"""BP Report 4G Cell 日表只读本机 PG native_db，不再回退远端。"""
import pytest


def test_fetch_days_reads_local_native_db_not_remote(monkeypatch):
    from backend.services.bp import bp_report_sync as sync

    calls = []

    def fake_query_pg(sql, schema, limit=5000, timeout=None):
        calls.append((sql, schema, limit, timeout))
        return {"rows": [["2026-12-25 00:00:00", "4102", "CellA", "0.5", "2", "3", "4"]],
                "truncated": False}

    monkeypatch.setattr("backend.services.db.pg_query.query_pg", fake_query_pg)
    monkeypatch.setattr(
        "backend.services.remote.remote_readonly.query_rows",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应读远端")),
    )
    rows = sync._fetch_days(["2026-12-25"], timeout=30)
    assert len(calls) == 1
    assert calls[0][1] == "native_db" and calls[0][2] == 50000
    assert '"4G_Main_Kpi_Cell_Daily"' in calls[0][0]
    assert rows == [("2026-12-25 00:00:00", "4102", "CellA", "0.5", "2", "3", "4")]


def test_fetch_days_truncated_or_limit_raises(monkeypatch):
    from backend.services.bp import bp_report_sync as sync

    monkeypatch.setattr(
        "backend.services.db.pg_query.query_pg",
        lambda *a, **k: {"rows": [["2026-12-25 00:00:00", "4102", "CellA", "0.5", "2", "3", "4"]],
                         "truncated": True},
    )
    with pytest.raises(RuntimeError, match="可能被截断"):
        sync._fetch_days(["2026-12-25"], timeout=30)
