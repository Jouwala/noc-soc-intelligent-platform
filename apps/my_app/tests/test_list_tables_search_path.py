# -*- coding: utf-8 -*-
"""表格浏览器 PG 表枚举按 _PsycopgRaw._SEARCH_PATH 顺序去重（2026-12-25）。"""
from backend import database


class _FakeInspector:
    def __init__(self, tables_by_schema):
        self.tables_by_schema = tables_by_schema
        self.calls = []

    def get_table_names(self, schema):
        self.calls.append(schema)
        if schema not in self.tables_by_schema:
            raise KeyError(schema)
        return list(self.tables_by_schema[schema])


def test_list_tables_follows_search_path_and_dedups(monkeypatch):
    fake = _FakeInspector({
        "ran_kpi": ["rnc_kpi_hourly", "2G_OLIB_Network_KPIs"],
        "app": ["task_queue", "_private"],
        "cn_kpi": ["cn_kpi_5mins", "2G_OLIB_Network_KPIs"],
        "public": ["public_table"],
    })
    monkeypatch.setattr(database, "DB_MODE", "pg")
    monkeypatch.setattr(database, "inspect", lambda _engine: fake)

    names = database.list_tables()

    assert fake.calls == database._PsycopgRaw._SEARCH_PATH.split(",")
    # app 在 search_path 最前；ran_kpi 在 ran_ume/ran_ume_ro 之后；同名表只保留首个。
    assert names == [
        "task_queue", "_private",
        "rnc_kpi_hourly", "2G_OLIB_Network_KPIs",
        "cn_kpi_5mins",
        "public_table",
    ]
    assert "2G_OLIB_Network_KPIs" in names
    assert names.count("2G_OLIB_Network_KPIs") == 1
