# -*- coding: utf-8 -*-
"""build_schema_context 的列元数据缓存回归（2026-12-28）。

每次提问都逐表取 80 张表的列元数据是首轮延迟的一大块；现在渲染好的每张表那一行
在 `SCHEMA_CACHE_TTL` 内复用，表清单本身仍每次实时取（新表会现场取列，消失的表
不会留在结果里）。
"""
import time

import pytest

from backend.services import nl2sql_service as nl2sql


class _FakeConn:
    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def _clear_cache():
    nl2sql.clear_schema_cache()
    yield
    nl2sql.clear_schema_cache()


def _setup(monkeypatch, tables, cols_by_table):
    calls = []

    def fake_cols(conn, t):
        calls.append(t)
        return cols_by_table[t]

    monkeypatch.setattr(nl2sql, "_column_metadata", fake_cols)
    monkeypatch.setattr(nl2sql, "get_raw_connection", lambda: _FakeConn())
    monkeypatch.setattr(nl2sql, "_visible_tables", lambda: list(tables))
    return calls


def test_second_call_uses_cache(monkeypatch):
    calls = _setup(
        monkeypatch, ["eflow_tt"],
        {"eflow_tt": [{"name": "site_name", "type": "text"},
                      {"name": "tt_no", "type": "text"}]},
    )

    desc1, tables1 = nl2sql.build_schema_context()
    desc2, tables2 = nl2sql.build_schema_context()

    assert calls == ["eflow_tt"], "TTL 内第二次提问不应再逐表取列元数据"
    assert desc1 == desc2
    assert "eflow_tt(" in desc1 and "site_name" in desc1
    assert tables1 == tables2 == ["eflow_tt"]


def test_expired_entry_is_refetched(monkeypatch):
    calls = _setup(
        monkeypatch, ["eflow_tt"],
        {"eflow_tt": [{"name": "site_name", "type": "text"}]},
    )
    nl2sql.build_schema_context()
    # 把缓存时间戳拨到 TTL 之外
    line = nl2sql._SCHEMA_LINE_CACHE["eflow_tt"][1]
    nl2sql._SCHEMA_LINE_CACHE["eflow_tt"] = (
        time.monotonic() - nl2sql.SCHEMA_CACHE_TTL - 1, line,
    )
    nl2sql.build_schema_context()
    assert calls == ["eflow_tt", "eflow_tt"]


def test_new_table_is_fetched_and_removed_table_dropped(monkeypatch):
    tables = ["eflow_tt"]
    calls = _setup(
        monkeypatch, tables,
        {"eflow_tt": [{"name": "site_name", "type": "text"}],
         "eflow_wo": [{"name": "wo_no", "type": "text"}]},
    )
    desc1, _ = nl2sql.build_schema_context()
    assert "eflow_wo(" not in desc1

    # 表清单变了：多了一张新表，原来的 eflow_tt 仍在缓存里
    monkeypatch.setattr(nl2sql, "_visible_tables", lambda: ["eflow_tt", "eflow_wo"])
    desc2, tables2 = nl2sql.build_schema_context()

    assert calls == ["eflow_tt", "eflow_wo"], "只应给新表取列"
    assert "eflow_wo(" in desc2 and "eflow_tt(" in desc2
    assert tables2 == ["eflow_tt", "eflow_wo"]

    # 表从清单里消失：结果里不能还留着它
    monkeypatch.setattr(nl2sql, "_visible_tables", lambda: ["eflow_wo"])
    desc3, tables3 = nl2sql.build_schema_context()
    assert "eflow_tt(" not in desc3
    assert tables3 == ["eflow_wo"]
