# -*- coding: utf-8 -*-
"""表浏览器搜索范围：master_site_db 只搜 site_id / site_name，不扫全表。"""
import sqlite3

from backend.routers.tables import _build_search_clause, _build_where


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE master_site_db ("
        "site_id INTEGER, site_name TEXT, fme_name TEXT, address TEXT)"
    )
    conn.execute("CREATE TABLE other_tbl (site_id INTEGER, note TEXT)")
    return conn


def test_master_site_search_only_site_id_and_name():
    conn = _conn()
    sql, params = _build_search_clause(conn, "master_site_db", "Totota")
    assert '"site_id"' in sql
    assert '"site_name"' in sql
    assert "fme_name" not in sql
    assert "address" not in sql
    assert sql.count("LIKE") == 2
    assert params == ["%totota%", "%totota%"]
    conn.close()


def test_other_table_still_searches_every_column():
    conn = _conn()
    sql, params = _build_search_clause(conn, "other_tbl", "abc")
    assert '"site_id"' in sql
    assert '"note"' in sql
    assert len(params) == 2
    conn.close()


def test_partial_allowlist_does_not_pull_in_other_columns():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE master_site_db (site_name TEXT, fme_name TEXT)")
    sql, params = _build_search_clause(conn, "master_site_db", "Camp")
    assert '"site_name"' in sql
    assert "fme_name" not in sql
    assert "site_id" not in sql
    assert params == ["%camp%"]
    conn.close()


def test_missing_allowlist_columns_do_not_fall_back_to_full_scan():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE master_site_db (fme_name TEXT, address TEXT)")
    sql, params = _build_search_clause(conn, "master_site_db", "x")
    assert sql == "(1 = 0)"
    assert params == []
    conn.close()


def test_column_filter_still_applies_beside_narrow_search():
    conn = _conn()
    sql, params = _build_where(
        conn,
        "master_site_db",
        "1",
        '{"fme_name": {"op": "contains", "value": "Mark"}}',
    )
    assert '"site_id"' in sql and '"site_name"' in sql
    assert "fme_name" in sql
    assert "address" not in sql
    assert "%1%" in params
    assert "%mark%" in params
    conn.close()
