# -*- coding: utf-8 -*-
"""本机 PG 行读取辅助的截断守卫（不连库，monkeypatch query_pg 返回桩）。

2027-01-01 统一读路径时新增的 query_pg_rows/query_pg_dicts 曾丢弃 truncated 标志，
超过 limit（20 万行）会静默返回半截结果并重建宽表。这里锁死：达到上限必须报错。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.db import pg_query  # noqa: E402


@pytest.mark.parametrize("helper", [pg_query.query_pg_rows, pg_query.query_pg_dicts])
def test_truncated_rows_raise_instead_of_silent_truncation(monkeypatch, helper):
    monkeypatch.setattr(
        pg_query, "query_pg",
        lambda sql, schema, limit=200000, timeout=None: {
            "columns": ["a"], "rows": [[1]], "truncated": True, "source": "pg",
        },
    )
    with pytest.raises(RuntimeError, match="结果已截断"):
        helper("SELECT a FROM t", "native_db", limit=1)


@pytest.mark.parametrize("helper", [pg_query.query_pg_rows, pg_query.query_pg_dicts])
def test_complete_rows_pass_through(monkeypatch, helper):
    monkeypatch.setattr(
        pg_query, "query_pg",
        lambda sql, schema, limit=200000, timeout=None: {
            "columns": ["a"], "rows": [[1], [2]], "truncated": False, "source": "pg",
        },
    )
    rows = helper("SELECT a FROM t", "native_db", limit=2)
    assert len(rows) == 2
