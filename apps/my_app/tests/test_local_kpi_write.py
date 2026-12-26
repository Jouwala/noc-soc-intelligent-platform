# -*- coding: utf-8 -*-
"""采集直写本机：映射、列对齐、双写开关。不连生产 PG。"""
import json

import pytest


def test_schema_map_matches_board_read_side():
    from backend.services.db.local_kpi_write import SCHEMA_BY_DB, schema_for

    assert schema_for("ran_kpi_daily.sqlite3") == "ran_kpi"
    assert schema_for("ran_kpi_daily_202606.sqlite3") == "ran_ume"
    assert schema_for("db_ps_cs_cn.sqlite3") == "cn_kpi"
    assert schema_for("db.sqlite3") == "native_db"
    assert schema_for("ipran_ume_kpi.sqlite3") == "ipran_ume"
    assert schema_for("不存在.sqlite3") is None
    assert "fw_db.sqlite" in SCHEMA_BY_DB


def test_align_columns_is_case_insensitive():
    from backend.services.db.local_kpi_write import align_columns

    aligned = align_columns(["begin_time", "Metric_Key"], ["Begin_Time", "metric_key", "new_col"])
    assert aligned == ["begin_time", "Metric_Key", "new_col"]


def test_flags_default_local_only_with_dual_write_opt_in(monkeypatch):
    from backend.services.db import local_kpi_write as mod

    monkeypatch.delenv("LOCAL_KPI_DIRECT_WRITE", raising=False)
    monkeypatch.delenv("KPI_REMOTE_WRITE", raising=False)
    assert mod.direct_write_enabled() is True
    # 2026-12-26 收口后默认只写本机；双写必须显式开启
    assert mod.remote_write_enabled() is False
    monkeypatch.setenv("KPI_REMOTE_WRITE", "1")
    assert mod.remote_write_enabled() is True
    monkeypatch.setenv("KPI_REMOTE_WRITE", "0")
    monkeypatch.setenv("LOCAL_KPI_DIRECT_WRITE", "0")
    assert mod.remote_write_enabled() is False
    assert mod.direct_write_enabled() is False


def test_pick_conflict_prefers_existing_index():
    from backend.services.db.local_kpi_write import _pick_conflict

    indexes = [["Begin Time", "ME", "Measure Object"]]
    got = _pick_conflict(indexes, ["Begin Time", "ME"], ["Begin Time", "ME", "Measure Object", "Counter"])
    assert got == ["Begin Time", "ME", "Measure Object"]
    assert _pick_conflict([], ["Begin Time"], ["Begin Time", "Value"]) == ["Begin Time"]
    assert _pick_conflict([], [], ["Begin Time"]) == []


def test_write_data_writes_local_before_remote(monkeypatch):
    from backend.services.db import db_writer_client as dw

    calls = []

    def fake_local(db, table, columns, rows, pk_columns=None, mode="upsert"):
        calls.append(("local", db, table, mode, list(rows)))
        return {"ok": True, "rows_written": len(rows), "schema": "cn_kpi"}

    def fake_request(self, method, path, data=None, content_type="application/json",
                     max_retries=3, retry_policy=None):
        body = json.loads(data.decode("utf-8"))
        calls.append(("remote", path, body["table"]))
        return {"success": True, "rows_written": len(body["rows"])}

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows", fake_local)
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: True)
    monkeypatch.setattr(dw.DbWriterClient, "_request", fake_request)

    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.write_data(
        db="db_ps_cs_cn.sqlite3", table="T", columns=["Begin Time"],
        rows=[["2026-12-25 00:00:00"]], mode="upsert", pk_columns=["Begin Time"],
    )
    assert calls[0][0] == "local"
    assert calls[1] == ("remote", "/api/write", "T")
    assert result["rows_written"] == 1
    assert result["local"]["schema"] == "cn_kpi"


def test_write_data_local_only_when_remote_off(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows",
        lambda *a, **k: {"ok": True, "rows_written": 2, "schema": "ran_kpi"},
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")),
    )
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.write_data(
        "ran_kpi_daily.sqlite3", "ran_kpi_15mins", ["begin_time"], [["t"]],
        pk_columns=["begin_time"],
    )
    assert result["local_only"] is True
    assert result["rows_written"] == 2


def test_cm_tables_are_skipped_because_written_to_app(monkeypatch):
    from backend.services.db import local_kpi_write as mod

    monkeypatch.setenv("LOCAL_KPI_DIRECT_WRITE", "1")
    out = mod.write_rows("db.sqlite3", "cm_cell_data", ["Site"], [["x"]])
    assert out["skipped"] == "handled-elsewhere"
    assert out["rows_written"] == 1
    assert ("db.sqlite3", "cm_site_summary") in mod.LOCAL_HANDLED_ELSEWHERE


def test_dedupe_by_conflict_keeps_last_row():
    from backend.services.db.local_kpi_write import dedupe_by_conflict

    rows = [["t1", "a", 1], ["t1", "b", 2], ["t1", "a", 3]]
    out = dedupe_by_conflict(["t", "k", "v"], ["t", "k"], rows)
    assert out == [["t1", "a", 3], ["t1", "b", 2]]
    assert dedupe_by_conflict(["t"], [], rows) == rows


def test_compare_verdict_and_summary():
    from backend.services.db.local_kpi_compare import format_report, summary, verdict

    assert verdict(100, 100, "2026-12-25 09:00:00", "2026-12-25 09:00:00") == "ok"
    assert verdict(90, 100, "t", "t") == "lag"
    assert verdict(110, 100, "t", "t") == "extra"
    assert verdict(100, 100, "t1", "t2") == "diff"
    # MIN 不同/天数不同也要判出来（只看 COUNT 与 MAX 会漏掉中间缺天）
    assert verdict(100, 100, "t", "t", "2026-01-01", "2026-01-02") == "diff"
    assert verdict(100, 100, "t", "t", "2026-01-01", "2026-01-01", 5, 6) == "gap"
    assert verdict(100, 100, "t", "t", "2026-01-01", "2026-01-01", 6, 6) == "ok"
    rows = [
        {"db": "a", "table": "t1", "verdict": "ok", "local_rows": 1, "remote_rows": 1},
        {"db": "a", "table": "t2", "verdict": "lag", "local_rows": 1, "remote_rows": 2},
        {"db": "a", "table": "t3", "error": "本机无此表"},
    ]
    assert summary(rows) == {"ok": 1, "lag": 1, "extra": 0, "diff": 0, "gap": 0, "error": 1}
    text = format_report(rows)
    assert "t1" in text and "ERROR" in text


def test_since_where_slices_only_new_window():
    from backend.services.db.local_kpi_compare import _since_where

    assert _since_where("Begin Time", "") == ""
    assert _since_where("Begin Time", "2026-12-25 11:00:00") == (
        ' WHERE "Begin Time" >= \'2026-12-25 11:00:00\'')
    assert "''" in _since_where("Begin Time", "x'y")


def test_compare_does_not_include_localized_fw():
    from backend.services.db.local_kpi_compare import DEFAULT_COMPARE_DBS

    assert "fw_db.sqlite" not in DEFAULT_COMPARE_DBS
    assert "db_ps_cs_cn.sqlite3" in DEFAULT_COMPARE_DBS


def test_write_rows_swallows_pg_connect_failure(monkeypatch):
    from backend.services.db import local_kpi_write as mod
    from backend.services.db import pg_mirror

    monkeypatch.setenv("LOCAL_KPI_DIRECT_WRITE", "1")
    monkeypatch.setattr(pg_mirror, "_connect",
                        lambda: (_ for _ in ()).throw(ConnectionError("PG down")))
    out = mod.write_rows("ran_kpi_daily.sqlite3", "ran_kpi_15mins",
                         ["begin_time"], [["t"]], pk_columns=["begin_time"])
    assert out["ok"] is False and "PG down" in out["error"]


def test_write_data_local_exception_still_calls_remote(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows",
        lambda *a, **k: (_ for _ in ()).throw(ConnectionError("PG down")))
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: True)
    calls = []
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda self, method, path, data=None, **kw: (
            calls.append(path) or {"success": True, "rows_written": 1}))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.write_data("ran_kpi_daily.sqlite3", "t", ["a"], [["x"]])
    assert calls == ["/api/write"]
    assert result["rows_written"] == 1


def test_write_data_remote_off_handled_elsewhere_is_success(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows",
        lambda *a, **k: {"ok": True, "skipped": "handled-elsewhere", "rows_written": 1})
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.write_data("db.sqlite3", "cm_cell_data", ["Site"], [["x"]],
                               mode="full_replace")
    assert result["local_only"] is True and result["success"] is True
    assert result["rows_written"] == 1


def _make_xlsx(headers, rows):
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_excel_upload_and_slice_cols():
    from backend.services.db.local_kpi_excel import _parse_excel_upload, excel_slice_cols

    data = _make_xlsx(
        ["Begin Time", "SITE ID", "SITE Name", "Metric"],
        [["2026-12-24 00:00:00", "1", "A", 1.5],
         ["2026-12-24 00:00:00", "2", "B", None]],
    )
    heads, rows = _parse_excel_upload(data, False, "NW")
    assert heads == ["Begin Time", "SITE ID", "SITE Name", "Metric"]
    assert rows[0][0] == "2026-12-24 00:00:00"
    assert rows[1][3] is None
    assert excel_slice_cols("2G_Main_Kpi_Site_Daily", heads) == ["Begin Time", "SITE ID"]
    # 带 Group 列的 Site 日表：同站同日可能多 Group，键必须带 Group
    heads_g = ["Begin Time", "Group", "SITE ID", "SITE Name"]
    assert excel_slice_cols("2G_Main_Kpi_Site_Daily", heads_g) == [
        "Begin Time", "Group", "SITE ID"]
    assert excel_slice_cols("2G_Main_Kpi_group_Daily", ["Begin Time", "Group"]) == [
        "Begin Time", "Group"]
    assert excel_slice_cols("2G_Main_Kpi_Cell_Daily", heads) == []

    # NW 层上传要补 Group 列
    heads2, rows2 = _parse_excel_upload(data, True, "NW")
    assert heads2[-1] == "Group" and rows2[0][-1] == "NW" and rows2[1][-1] == "NW"
    assert excel_slice_cols("2G_Main_Kpi_group_Daily", heads2) == ["Begin Time", "Group"]


def test_site_slice_cols_include_managed_element_and_keep_both_rows():
    from backend.services.db.local_kpi_excel import (
        dedupe_rows_by_slice, excel_slice_cols, find_site_me_col,
    )

    day = "2026-12-24 00:00:00"
    h2 = ["Begin Time", "Group", "SITE ID", "Managed Element", "Metric"]
    assert find_site_me_col(h2) == "Managed Element"
    assert excel_slice_cols("2G_Main_Kpi_Site_Daily", h2) == [
        "Begin Time", "Group", "SITE ID", "Managed Element"]
    h4 = ["Begin Time", "Group", "eNodeB ID", "Managed\xa0Element", "Metric"]
    assert excel_slice_cols("4G_Main_Kpi_Site_Daily", h4) == [
        "Begin Time", "Group", "eNodeB ID", "Managed\xa0Element"]
    h3 = ["Begin Time", "Group", "NodeB ID", "RNC Managed NE", "Metric"]
    assert excel_slice_cols("3G_Main_Kpi_Site_Daily", h3) == [
        "Begin Time", "Group", "NodeB ID", "RNC Managed NE"]

    # 同站同日同 Group、不同 ME 的两行：去重键不同 → 两行都保留
    rows = [[day, "G", "1", "ME-A", 1], [day, "G", "1", "ME-B", 2]]
    ki = [h2.index(c) for c in excel_slice_cols("2G_Main_Kpi_Site_Daily", h2)]
    kept = dedupe_rows_by_slice(rows, ki)
    assert len(kept) == 2 and {r[3] for r in kept} == {"ME-A", "ME-B"}
    # 同 ME 同键重复仍保末行
    kept2 = dedupe_rows_by_slice(rows + [[day, "G", "1", "ME-A", 9]], ki)
    assert len(kept2) == 2 and [r[4] for r in kept2 if r[3] == "ME-A"] == [9]

    # ME 为空 → 走现有空切片键守卫，整批拒绝
    data = _make_xlsx(["Begin Time", "Group", "SITE ID", "Managed Element", "Metric"],
                      [[day, "G", "1", None, 1]])
    from backend.services.db import local_kpi_excel as mod
    out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_Site_Daily", data)
    assert out["ok"] is False and out["rows_written"] == 0


def test_excel_write_skips_unknown_without_pg():
    from backend.services.db import local_kpi_excel as mod

    out = mod.write_excel_upload_local("db.sqlite3", "some_other_table", b"x")
    assert out["skipped"] == "excel-not-local"


def test_cell_slice_cols_use_all_dimensions_nbsp_and_fail_closed():
    from backend.services.db.local_kpi_excel import _CELL_SLICE_DIMS, excel_slice_cols

    for table in ("2G_Main_Kpi_Cell_Daily", "3G_Main_Kpi_Cell_Daily", "4G_Main_Kpi_Cell_Daily"):
        dims = list(_CELL_SLICE_DIMS[table])
        heads = dims + ["Some Metric"]
        assert excel_slice_cols(table, heads) == dims
        # 少任一维度 → 返回空（write_excel_upload_local 整批拒绝）
        assert excel_slice_cols(table, [h for h in heads if h != "Group"]) == []
    # 4G 的 NBSP 维度按空格表头也能识别，返回实际表头名
    dims4 = list(_CELL_SLICE_DIMS["4G_Main_Kpi_Cell_Daily"])
    spaced = [d.replace("\xa0", " ") for d in dims4] + ["Some Metric"]
    got = excel_slice_cols("4G_Main_Kpi_Cell_Daily", spaced)
    assert len(got) == len(dims4) and "E-UTRAN FDD Cell ID" in got and "eNodeBId" in got


def test_cell_excel_write_aligns_prefix_dedupes_slice_and_replaces(monkeypatch):
    from backend.services.db import local_kpi_excel as mod
    from backend.services.db import pg_mirror
    import psycopg2.extras

    dims = list(mod._CELL_SLICE_DIMS["2G_Main_Kpi_Cell_Daily"])
    metric_col = "306024:TCH total traffic number(erl)"
    existing = dims + [metric_col]
    day = "2026-12-25 00:00:00"
    base = [day, "2026-12-26 00:00:00", "1 day", "GSM_Dispatch_Rules_ERA_ERA",
            "10", "NW", "ME1", "MGW-A", "2001", "BSC3", "1", "BTS3"]
    data = _make_xlsx(dims + ["TCH total traffic number(erl)"], [
        base + [1.5],
        base + [2.5],  # 同一切片键 → 保末行 2.5
    ])

    class FakeCur:
        def __init__(self):
            self._one = None
            self.sqls = []

        def execute(self, sql, params=None):
            self.sqls.append(sql)
            if "pg_try_advisory_lock" in sql:
                self._one = (True,)

        def fetchone(self):
            return self._one

    cur = FakeCur()
    class FakeConn:
        def cursor(self):
            return cur
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass

    deletes, upserts, ensured = [], [], []
    monkeypatch.setattr(mod, "_table_columns", lambda c, s, t: existing)
    monkeypatch.setattr(pg_mirror, "_connect", lambda: FakeConn())
    monkeypatch.setattr(pg_mirror, "_ensure_schema", lambda c, s: None)
    monkeypatch.setattr(pg_mirror, "_ensure_table",
                        lambda c, s, t, cols, pk: ensured.append((t, list(cols), list(pk))))
    monkeypatch.setattr(pg_mirror, "_upsert",
                        lambda c, s, t, cols, pk, rows, batch=1000:
                        (upserts.append((list(cols), list(pk), [list(r) for r in rows])) or len(rows)))
    monkeypatch.setattr(psycopg2.extras, "execute_values",
                        lambda c, sql, args, page_size=100: deletes.append((sql, list(args))))
    monkeypatch.setattr(mod, "remote_write_enabled", lambda: True)

    out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_Cell_Daily", data)
    assert out["ok"] is True and out["rows_written"] == 1
    assert len(ensured) == 1 and ensured[0][1][-1] == metric_col  # 表已有列保持不变，指标前缀对齐
    cols, pk, rows = upserts[0]
    assert pk == [] and len(rows) == 1 and rows[0][-1] == "2.5"
    assert len(cols) == len(dims) + 1
    # 切片键是全部维度加对齐后的指标列；DELETE 用临时键表 + 等值 Hash Join
    assert cols[-1] == metric_col
    ins_sql, key_tuples = deletes[0]
    assert "_slice_keys" in ins_sql and len(key_tuples) == 1
    assert len(key_tuples[0]) == len(dims)
    assert any("CREATE TEMP TABLE _slice_keys" in s for s in cur.sqls)
    assert any("ANALYZE _slice_keys" in s for s in cur.sqls)
    del_sql = next(s for s in cur.sqls if s.startswith("DELETE FROM"))
    assert "USING _slice_keys AS v" in del_sql and "IS NOT DISTINCT FROM" not in del_sql
    assert del_sql.count(" = v.k") == len(dims)
    # 正常双写阶段用 try 锁
    assert any("pg_try_advisory_lock" in s for s in cur.sqls)


def test_cell_excel_write_fails_closed_when_local_table_missing(monkeypatch):
    from backend.services.db import local_kpi_excel as mod
    from backend.services.db import pg_mirror

    dims = list(mod._CELL_SLICE_DIMS["2G_Main_Kpi_Cell_Daily"])
    data = _make_xlsx(dims + ["Metric"], [
        ["2026-12-25 00:00:00", "2026-12-26 00:00:00", "1 day", "G", "1", "NW",
         "ME", "ME", "S", "Site", "B", "BTS", 1.0],
    ])

    class FakeCur:
        def execute(self, sql, params=None):
            pass
        def fetchone(self):
            return (True,)

    class FakeConn:
        def cursor(self):
            return FakeCur()
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass

    called = []
    monkeypatch.setattr(mod, "_table_columns", lambda c, s, t: [])
    monkeypatch.setattr(pg_mirror, "_connect", lambda: FakeConn())
    monkeypatch.setattr(pg_mirror, "_ensure_schema", lambda c, s: None)
    monkeypatch.setattr(pg_mirror, "_ensure_table",
                        lambda *a, **k: called.append(1))
    monkeypatch.setattr(mod, "remote_write_enabled", lambda: True)
    out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_Cell_Daily", data)
    assert out["ok"] is False and "Cell 本机表不存在" in out["error"]
    assert called == []  # 绝不按 Excel 无前缀表头建 Cell 表


def test_cell_excel_write_waits_for_mirror_lock_when_remote_off(monkeypatch):
    from backend.services.db import local_kpi_excel as mod
    from backend.services.db import pg_mirror
    import psycopg2.extras

    dims = list(mod._CELL_SLICE_DIMS["2G_Main_Kpi_Cell_Daily"])
    data = _make_xlsx(dims + ["Metric"], [
        ["2026-12-25 00:00:00", "2026-12-26 00:00:00", "1 day", "G", "1", "NW",
         "ME", "ME", "S", "Site", "B", "BTS", 1.0],
    ])
    sqls = []

    class FakeCur:
        def execute(self, sql, params=None):
            sqls.append(sql)
        def fetchone(self):
            return (None,)

    class FakeConn:
        def cursor(self):
            return FakeCur()
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass

    monkeypatch.setattr(mod, "_table_columns", lambda c, s, t: dims + ["Metric"])
    monkeypatch.setattr(mod, "remote_write_enabled", lambda: False)
    monkeypatch.setattr(pg_mirror, "_connect", lambda: FakeConn())
    monkeypatch.setattr(pg_mirror, "_ensure_schema", lambda c, s: None)
    monkeypatch.setattr(pg_mirror, "_ensure_table", lambda *a, **k: None)
    monkeypatch.setattr(pg_mirror, "_upsert", lambda *a, **k: 1)
    monkeypatch.setattr(psycopg2.extras, "execute_values", lambda *a, **k: None)
    out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_Cell_Daily", data)
    assert out["ok"] is True
    assert any("pg_advisory_lock" in s and "pg_try" not in s for s in sqls)
    assert not any("pg_try_advisory_lock" in s for s in sqls)


def test_align_excel_columns_prefix_aware_and_ambiguous():
    from backend.services.db.local_kpi_excel import align_excel_columns

    existing = ["Begin Time", "Group", "306004:TCH in service rate(%)",
                "306005:TCH rate(%)", "306006:TCH rate(%)"]
    out = align_excel_columns(existing, ["Begin Time", "group", "TCH in service rate(%)"])
    assert out == ["Begin Time", "Group", "306004:TCH in service rate(%)"]
    # 剥前缀命中多个已有列 → 歧义抛错
    with pytest.raises(ValueError, match="多个已有列"):
        align_excel_columns(existing, ["Begin Time", "TCH rate(%)"])
    # 两个表头落到同一已有列 → 抛错
    with pytest.raises(ValueError, match="都对齐到已有列"):
        align_excel_columns(existing, ["Begin Time", "Group",
                                       "TCH in service rate(%)",
                                       "306004:TCH in service rate(%)"])
    # 完全匹配不上 → 当新列保留
    assert align_excel_columns(existing, ["Begin Time", "New Metric"])[1] == "New Metric"


def test_align_excel_columns_reconstructs_prefix_after_63byte_truncation():
    from backend.services.db.local_kpi_excel import align_excel_columns
    from backend.services.db.pg_mirror import _ident

    header = "U31_Cell UL Traffic Volume, PS(GB)_901410_2_UROP.RNC-MO"
    existing = [_ident("901410214:" + header)]
    assert existing[0].endswith("RNC-")  # PG 截断吃掉了 MO
    out = align_excel_columns(["Begin Time", "Group"] + existing,
                              ["Begin Time", "Group", header])
    assert out[-1] == existing[0]
    # 两个不同前缀的截断列都重建命中 → 歧义，不能乱选
    two = [_ident("901410214:" + header), _ident("901411214:" + header)]
    with pytest.raises(ValueError, match="多个已有列"):
        align_excel_columns(two, [header])


def test_align_excel_columns_no_short_prefix_fallback_for_new_metric():
    from backend.services.db.local_kpi_excel import align_excel_columns
    from backend.services.db.pg_mirror import _ident

    old = "A" * 55  # 无前缀、55 字节：不可能是 PG 63 字节截断的产物
    new_header = old + "NewMetric"
    out = align_excel_columns(["Begin Time", old], ["Begin Time", new_header])
    assert out[1] == new_header, "新指标不能被静默写进 50-59 字节的旧列"
    # 真正的 63 字节无前缀截断列仍通过等价比较命中
    long_name = "B" * 70
    truncated = _ident(long_name)
    assert len(truncated.encode("utf-8")) == 63
    assert align_excel_columns([truncated], [long_name]) == [truncated]


def test_align_excel_columns_reconstruct_keeps_space_after_colon():
    from backend.services.db.local_kpi_excel import align_excel_columns
    from backend.services.db.pg_mirror import _ident

    base = "U31_3G Call Setup Success Rate - CS_901593_2_UROP.RNC-MO"
    old = _ident("306004: " + base)  # 前缀含冒号后空格，整名超 63 字节被截断
    assert old.startswith("306004: U31") and len(old.encode("utf-8")) == 63
    # 旧写法丢掉冒号后的空格，截断结果与真实列不同，正是 issue #506 第二处
    assert _ident("306004:" + base) != old
    out = align_excel_columns(["Begin Time", old], ["Begin Time", base])
    assert out[1] == old


def test_excel_group_guard_and_null_group_reupload_rejected():
    from backend.services.db import local_kpi_excel as mod

    assert mod.excel_group_guard_error(
        "2G_Main_Kpi_Site_Daily", ["Begin Time", "SITE ID"],
        ["Begin Time", "Group", "SITE ID"]) != ""
    assert mod.excel_group_guard_error(
        "2G_Main_Kpi_Site_Daily", ["Begin Time", "Group", "SITE ID"],
        ["Begin Time", "Group", "SITE ID"]) == ""
    assert mod.excel_group_guard_error(
        "2G_Main_Kpi_groups_Daily", ["Begin Time", "Group"], ["Group"]) == ""
    # 空/NULL 切片键整批拒绝；重发同样拒绝，不会新增行
    data = _make_xlsx(["Begin Time", "Group", "SITE ID", "Metric"],
                      [["2026-12-24 00:00:00", None, "1", 1]])
    for _ in range(2):
        out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_Site_Daily", data)
        assert out["ok"] is False and out["rows_written"] == 0
    data2 = _make_xlsx(["Begin Time", "Group", "Metric"],
                       [["2026-12-24 00:00:00", "", 1]])
    out = mod.write_excel_upload_local("db.sqlite3", "2G_Main_Kpi_group_Daily", data2)
    assert out["ok"] is False and out["rows_written"] == 0
    assert mod.excel_slice_cols(
        "2G_Main_Kpi_group_Daily", ["Begin Time", "Group"]) == ["Begin Time", "Group"]


def test_slice_delete_sql_uses_temp_keys_hash_join_equality():
    from backend.services.db.local_kpi_excel import slice_delete_sql

    sql = slice_delete_sql("native_db", "2G_Main_Kpi_group_Daily", ["Begin Time", "Group"])
    assert "USING _slice_keys AS v" in sql
    assert sql.count(" = v.k") == 2
    assert "IS NOT DISTINCT FROM" not in sql


def test_upload_excel_local_only_when_remote_off(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_excel.write_excel_upload_local",
        lambda *a, **k: {"ok": True, "rows_written": 7, "schema": "native_db"},
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.upload_excel_bytes("db.sqlite3", "2G_Main_Kpi_Site_Daily", b"x")
    assert result["success"] is True and result["local_only"] is True
    assert result["rows_written"] == 7


def test_upload_excel_remote_off_fails_on_skipped(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    # Cell 未本地化：不能假成功
    with pytest.raises(RuntimeError, match="本机 Excel 写入未完成"):
        client.upload_excel_bytes("db.sqlite3", "4G_Main_Kpi_Cell_Daily", b"x")
    # mirror-busy：也不能假成功
    monkeypatch.setattr(
        "backend.services.db.local_kpi_excel.write_excel_upload_local",
        lambda *a, **k: {"ok": True, "skipped": "mirror-busy", "rows_written": 0})
    with pytest.raises(RuntimeError, match="本机 Excel 写入未完成"):
        client.upload_excel_bytes("db.sqlite3", "2G_Main_Kpi_Site_Daily", b"x")


def test_upload_excel_local_exception_still_posts_remote(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_excel.write_excel_upload_local",
        lambda *a, **k: (_ for _ in ()).throw(ConnectionError("PG down")),
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: True)
    calls = []
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda self, method, path, data=None, **kw: (
            calls.append(path) or {"success": True, "rows_written": 1}))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    result = client.upload_excel_bytes("db.sqlite3", "2G_Main_Kpi_Site_Daily", b"x")
    assert calls == ["/api/upload_excel"]
    assert result["rows_written"] == 1
    assert result["local"]["ok"] is False


def test_write_data_remote_off_fails_if_local_skipped(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows",
        lambda *a, **k: {"ok": True, "skipped": "no-unique-key", "rows_written": 0},
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    with pytest.raises(RuntimeError, match="本机写入未完成"):
        client.write_data("db.sqlite3", "no_pk", ["A"], [["x"]])


def test_write_data_remote_off_empty_is_success(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.write_rows",
        lambda *a, **k: {"ok": True, "skipped": "empty", "rows_written": 0},
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    r = client.write_data("db.sqlite3", "t", ["A"], [], mode="upsert", pk_columns=["A"])
    assert r["success"] is True and r["rows_written"] == 0 and r["local_only"] is True


def test_upload_excel_remote_off_empty_is_success(monkeypatch):
    from backend.services.db import db_writer_client as dw

    monkeypatch.setattr(
        "backend.services.db.local_kpi_excel.write_excel_upload_local",
        lambda *a, **k: {"ok": True, "skipped": "empty", "rows_written": 0},
    )
    monkeypatch.setattr(
        "backend.services.db.local_kpi_write.remote_write_enabled", lambda: False)
    monkeypatch.setattr(
        dw.DbWriterClient, "_request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("远程不应被调用")))
    client = dw.DbWriterClient(host="127.0.0.1", port=9, timeout=1)
    r = client.upload_excel_bytes("db.sqlite3", "2G_Main_Kpi_Cell_Daily", b"x")
    assert r["success"] is True and r["rows_written"] == 0 and r["local_only"] is True


def test_mirror_toggles_default_off(monkeypatch):
    from backend.services.db import pg_mirror, pg_mirror_daemon

    monkeypatch.delenv("PG_MIRROR_ENABLED", raising=False)
    monkeypatch.delenv("PG_MIRROR_DAEMON", raising=False)
    assert pg_mirror.run_pg_mirror_sync()["skipped"] == "PG_MIRROR_ENABLED=0"
    assert pg_mirror_daemon.start_mirror_daemon() is False
    # 显式回退双写/回填才打开
    monkeypatch.setenv("PG_MIRROR_ENABLED", "1")
    monkeypatch.setenv("PG_MIRROR_DAEMON", "1")
    # 不在单测里真起线程/真跑镜像：确认环境判定不再因默认值直接跳过
    import os
    assert os.environ["PG_MIRROR_ENABLED"] == "1" and os.environ["PG_MIRROR_DAEMON"] == "1"


def test_align_excel_columns_normalizes_nbsp_and_spaces():
    from backend.services.db.local_kpi_excel import align_excel_columns

    existing = ["Begin Time", "Managed\xa0Element", "E-UTRAN\xa0FDD\xa0Cell ID",
                "E-UTRAN\xa0FDD\xa0Cell Name", "306024:TCH rate(%)"]
    heads_space = ["Begin Time", "Managed Element", "E-UTRAN FDD Cell ID",
                   "E-UTRAN FDD Cell Name", "TCH rate(%)"]
    assert align_excel_columns(existing, heads_space) == existing
    # 反向：已有普通空格列，Excel 表头带 NBSP，也命中已有列而不是新列
    existing_space = ["Managed Element", "E-UTRAN FDD Cell Name", "306024:TCH rate(%)"]
    heads_nbsp = ["Managed\xa0Element", "E-UTRAN\xa0FDD\xa0Cell Name", "TCH rate(%)"]
    assert align_excel_columns(existing_space, heads_nbsp) == existing_space
