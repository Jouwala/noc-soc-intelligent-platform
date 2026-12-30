# -*- coding: utf-8 -*-
"""PG 大表保留期清理的纯逻辑测试（不连真实 PG）。"""
from datetime import datetime, timezone

from backend.services.cleanup import pg_retention as pr


class FakeCursor:
    def __init__(self, *, rowcount=0, row=None):
        self.rowcount = rowcount
        self._row = row

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, *, count=0, deletes=None, fail_select=False):
        self.count = count
        self.deletes = list(deletes or [])
        self.fail_select = fail_select
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        head = sql.lstrip().upper()
        if head.startswith("SELECT COUNT"):
            if self.fail_select:
                raise RuntimeError("boom")
            return FakeCursor(row=(self.count,))
        if head.startswith("SET "):
            return FakeCursor()
        if head.startswith("DELETE"):
            return FakeCursor(rowcount=self.deletes.pop(0) if self.deletes else 0)
        raise AssertionError(f"未预期的 SQL: {sql}")


def _rule(**kw):
    base = dict(schema="ipran_ume", table="Metro_ring_me_15mins",
                time_column="Begin Time", time_style="iso_t", retention_days=35)
    base.update(kw)
    return pr.RetentionRule(**base)


def test_cutoff_text_matches_each_table_format():
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    assert pr.cutoff_text(now, 35, "iso_t") == "2026-11-24T12:00:00+00:00"
    assert pr.cutoff_text(now, 35, "space") == "2026-11-24 12:00:00"
    assert pr.cutoff_text(now, 30, "space") == "2026-11-29 12:00:00"


def test_rules_cover_confirmed_retention_windows():
    ipran = [r for r in pr.RULES if r.schema == "ipran_ume"]
    assert len(ipran) == 10
    assert all(r.retention_days == 35 for r in ipran)
    assert all(r.time_column == "Begin Time" for r in ipran)
    assert {r.table: r.time_style for r in ipran}["Metro_ring_me_15mins"] == "iso_t"
    assert all(r.time_style == "space" for r in ipran if r.table != "Metro_ring_me_15mins")
    rnc = [r for r in pr.RULES if r.schema == "ran_kpi"]
    assert [(r.table, r.retention_days, r.time_column) for r in rnc] == [
        ("rnc_kpi_hourly", 30, "begin_time")
    ]
    cn = [r for r in pr.RULES if r.schema == "cn_kpi"]
    assert len(cn) == 8
    assert all(r.retention_days == 90 for r in cn)
    assert all(r.time_column == "Begin Time" and r.time_style == "space" for r in cn)
    assert {r.table for r in cn} >= {
        "5mins_FREE_RATING_GROUP_TEMPLATE_OSS_update_UME",
        "5mins_4G_FDD_DATA_TRAFFIC_TEMPLATE_OSS_UME",
    }


def test_clean_rule_dry_run_only_counts():
    conn = FakeConn(count=123)
    res = pr.clean_rule(
        conn, _rule(), now=datetime(2026, 12, 29, tzinfo=timezone.utc),
        dry_run=True, batch_rows=50_000, max_rows=1_000_000,
    )
    assert res["eligible_rows"] == 123
    assert res["deleted_rows"] == 0
    assert res["would_delete_rows"] == 123
    assert all(sql.lstrip().upper().startswith("SELECT") for sql, _ in conn.calls)


def test_clean_rule_deletes_in_batches_and_respects_max_rows():
    conn = FakeConn(deletes=[50_000, 30_000, 0])
    res = pr.clean_rule(
        conn, _rule(), now=datetime(2026, 12, 29, tzinfo=timezone.utc),
        dry_run=False, batch_rows=50_000, max_rows=100_000,
    )
    assert res["deleted_rows"] == 80_000
    deletes = [(sql, params) for sql, params in conn.calls if sql.lstrip().upper().startswith("DELETE")]
    assert [p[3] for _, p in deletes] == [50_000, 50_000, 20_000]
    assert all(p[1] == "2026-11-24T00:00:00+00:00" for _, p in deletes)
    assert all(p[0] == "2000-01-01T00:00:00+00:00" for _, p in deletes)
    assert all("~ ?" in sql for sql, _ in deletes)
    # 每批都带 LIMIT，且 ctid 子查询限定同一张表
    assert all("LIMIT ?" in sql and "ctid IN" in sql for sql, _ in deletes)


def test_run_isolates_single_table_failure(monkeypatch):
    import backend.database as db

    monkeypatch.setattr(db, "DB_MODE", "pg")
    good = _rule(table="IPRAN_ALL_me_15mins", time_style="space")
    bad = _rule(table="Bad_table")
    conns = [FakeConn(fail_select=True), FakeConn(count=5)]

    res = pr.run_pg_retention_cleanup(
        now=datetime(2026, 12, 29, tzinfo=timezone.utc), rules=(bad, good),
        dry_run=True, connect=lambda: conns.pop(0),
    )
    assert res["success"] is False
    assert len(res["tables"]) == 1
    assert res["tables"][0]["eligible_rows"] == 5
    assert any("Bad_table" in e for e in res["errors"])


def test_run_skips_when_db_mode_is_sqlite(monkeypatch):
    import backend.database as db

    monkeypatch.setattr(db, "DB_MODE", "sqlite")
    res = pr.run_pg_retention_cleanup(now=datetime(2026, 12, 29, tzinfo=timezone.utc))
    assert res["success"] is True
    assert res["skipped"] == "not-pg"
