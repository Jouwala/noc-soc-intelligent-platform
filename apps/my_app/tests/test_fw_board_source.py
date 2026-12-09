# -*- coding: utf-8 -*-
"""回归：`fw_daily` 必须读本机 ``fw`` schema，而不是停在 11-18 的 ``fw_native``。

事故（2026-12-07）
------------------
`fw_kpi_sync` 自 2026-11-25 起只写本机 PG 的 ``fw`` schema，不再写
192.168.100.19 的远端 fw_db.sqlite；但原生看板目录里的 ``fw_db.sqlite`` 仍被
映射到 ``fw_native``（远端镜像），于是 ``?page=finebi_fw_daily`` 的曲线永久停在
2026-11-18。这里用静态断言锁住读侧映射，避免以后又改回镜像。
"""
from backend.services import dashboard_service as ds
from backend.services.db import pg_query
from backend.services.native.native_catalog import DASHBOARDS


def test_fw_db_maps_to_local_fw_schema():
    assert ds.NATIVE_PG_SCHEMAS["fw_db.sqlite"] == "fw", (
        "fw_db.sqlite 必须映射到本机 fw schema（fw_kpi_sync 的写侧）；"
        "映射回 fw_native 会让 fw_daily 停在 2026-11-18"
    )
    assert pg_query.SCHEMA_BY_DB["fw_db.sqlite"] == "fw"


def test_fw_daily_widgets_use_the_fw_db_alias():
    board = next(b for b in DASHBOARDS if b["slug"] == "fw_daily")
    dbs = {w["db"] for w in board["widgets"] if w["db"]}
    assert dbs == {"fw_db.sqlite", "ipran_ume_kpi.sqlite3"}, (
        f"fw_daily 的数据源集合变了：{dbs}；若新增/改名请同步本用例与读侧映射"
    )
    if ds.NATIVE_BOARD_PG:
        assert ds.resolve_db("fw_db.sqlite") == "__local_pg__:fw"
