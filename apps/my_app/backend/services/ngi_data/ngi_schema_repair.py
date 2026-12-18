# -*- coding: utf-8 -*-
"""把 2G / 3G 旧形状工参表升级为 `ngi_legacy_import` 的归一化列名。

## 背景（2026-12-18）

`app.ngi_2g_cells` / `app.ngi_3g_cells` 在 2026-12-07 被一次性脚本按 Excel 原始表头
导入，表里还是 `siteid` / `nodebid` / `latitude` / `azimuth` 等旧列名。而
`ngi_store.ensure_schema()` 的 `CREATE TABLE IF NOT EXISTS` 遇到已存在的表是空操作，
不会补列，于是：

* `ngi_param_coverage_sync` 在 `ensure_schema()` 建索引时报 `enodeb_id` 不存在；
* `ngi_composite_build` 读 `site_lat` / `site_lon` 时同样报错。

## 升级做法

只把「没有 `cell_uid`、但旧列齐全」的表认作旧表：

1. 同一个事务里把旧表改名成 `<表名>_legacy_raw`（原样保留，供人工回退/对账）；
2. 用当前 `ngi_store._param_ddl` 建出归一化后的新表；
3. 把旧行先还原成 Excel 表头，再走 `ngi_legacy_import.normalize_rows` 与
   `ngi_store.normalize_param_records` —— **与人工导入共用同一套归一化逻辑**；
4. `pg_advisory_xact_lock` 串行化，两个 worker 同时进 `ensure_schema()` 也只有一个会搬。

迁移失败会回滚整个事务并抛错，不会留下半张表。新表已有 `cell_uid` 时直接跳过，
重复执行幂等；已存在的 `_legacy_raw` 备份不会被覆盖。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

logger = logging.getLogger("ngi_schema_repair")

_MIGRATION_LOCK_ID = 720731002
_BACKUP_SUFFIX = "_legacy_raw"

# 旧表列名（PG 小写） → Excel 原始表头（归一化函数按这个键取值）
_LEGACY_TO_RAW_2G: dict[str, str] = {
    "networkno": "NetworkNo", "bscid": "BSCID", "siteid": "SiteID",
    "cellid": "CellID", "directionid": "DirectionID", "sitename": "SiteName",
    "cellname": "CellName", "cluster": "Cluster", "gu900": "GU900",
    "mcc": "MCC", "mnc": "MNC", "lac": "LAC", "ci": "CI", "bsic": "BSIC",
    "bcch": "BCCH", "tch": "TCH", "maio": "MAIO", "hsn": "HSN", "ma": "MA",
    "trxnumber": "TrxNumber", "cellula_type": "Cellula Type",
    "frequency_band": "Frequency Band", "longitude": "longitude",
    "latitude": "Latitude", "antenna_height": "Antenna Height",
    "antenna_azimuth": "Antenna Azimuth", "antenna_downtilt": "Antenna Downtilt",
    "dirlongitude": "Dirlongitude", "dirlatitude": "DirLatitude",
}

_LEGACY_TO_RAW_3G: dict[str, str] = {
    "rncid": "RNCID", "nodebname": "NodeBNAME", "nodebid": "NodeBID",
    "sectorid": "SectorID", "cellid": "CellID", "cluster": "Cluster",
    "status": "STATUS", "cellname": "CellName", "lac": "LAC", "sacpc": "SACPC",
    "rac": "RAC", "psc": "PSC", "nodeblon": "NodeBLON", "nodeblat": "NodeBLAT",
    "celllon": "CellLON", "celllat": "CellLAT", "azimuth": "Azimuth",
    "anttype": "ANTType", "antheight": "ANTHeight", "mtilt": "MTILT",
    "etilt": "ETILT", "hbwd": "HBWD", "scenariotype": "ScenarioType",
    "uuarfcn": "UUARFCN", "duarfcn": "DUARFCN", "band": "BAND",
}

_LEGACY_TO_RAW = {"2G": _LEGACY_TO_RAW_2G, "3G": _LEGACY_TO_RAW_3G}

# 判定旧表必须同时具备的列 —— 避免把碰巧同名的无关表当旧表改掉
_LEGACY_REQUIRED = {
    "2G": {"siteid", "cellid", "cellname", "frequency_band", "latitude", "longitude"},
    "3G": {"nodebid", "cellid", "cellname", "band", "nodeblat", "nodeblon"},
}

_SKIP_RAW_COLS = {"_source_file", "_source_sheet", "_import_time"}


def classify_table(rat: str, columns: set[str]) -> str:
    """返回 `missing` / `current` / `legacy`；列形状不认识就抛错，绝不猜着改。"""
    if not columns:
        return "missing"
    if "cell_uid" in columns:
        return "current"
    if _LEGACY_REQUIRED[rat] <= columns:
        return "legacy"
    raise RuntimeError(
        f"app.ngi_{rat.lower()}_cells 的列形状无法识别（既没有 cell_uid，也不像旧原始表）："
        f"{sorted(columns)[:20]}…"
    )


def raw_rows_from_legacy(rat: str, rows) -> list[dict]:
    """旧表行（PG 列名）→ 仿 Excel 原始行（表头键名），供复用归一化函数。"""
    mapping = _LEGACY_TO_RAW[rat]
    out: list[dict] = []
    for row in rows:
        keys = row.keys() if hasattr(row, "keys") else list(row)
        raw = {}
        for col in keys:
            if col in _SKIP_RAW_COLS:
                continue
            raw[mapping.get(col, col)] = row[col]
        out.append(raw)
    return out


def records_from_legacy(rat: str, rows, fetched_at: datetime) -> list[dict]:
    """旧表行 → `normalize_param_records` 风格的入库记录（含 raw_json / cell_uid）。"""
    from backend.services.ngi_data import ngi_legacy_import, ngi_store

    normalized = ngi_legacy_import.normalize_rows(rat, raw_rows_from_legacy(rat, rows))
    return ngi_store.normalize_param_records(
        rat, normalized, fetched_at.date(), fetched_at
    )


def _table_columns(cur, table_name: str) -> set[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'app' AND table_name = ?",
        (table_name,),
    )
    return {str(r["column_name"]) for r in cur.fetchall()}


def migrate_legacy_tables(conn) -> dict[str, str]:
    """在单个事务里升级两张旧表；返回每张表的状态（missing/current/migrated:N）。"""
    from backend.services.ngi_data import ngi_store

    out: dict[str, str] = {}
    cur = conn.cursor()
    cur.execute("BEGIN")
    try:
        cur.execute("SELECT pg_advisory_xact_lock(?)", (_MIGRATION_LOCK_ID,))
        for rat in ("2G", "3G"):
            table, fields = ngi_store._FIELD_SETS[rat]
            name = table.split(".", 1)[1]
            state = classify_table(rat, _table_columns(cur, name))
            if state != "legacy":
                out[rat] = state
                continue
            backup = f"{name}{_BACKUP_SUFFIX}"
            if _table_columns(cur, backup):
                raise RuntimeError(
                    f"{table} 仍是旧形状，但备份表 {backup} 已存在；"
                    "不覆盖旧备份，请人工核对后处理"
                )
            rows = cur.execute(f"SELECT * FROM {table}").fetchall()
            fetched_at = datetime.now(timezone.utc)
            records = records_from_legacy(rat, rows, fetched_at)
            cols = ["cell_uid"] + [c for c, _h, _k in fields] + [
                "sector_source", "snapshot_date", "fetched_at", "first_seen_at", "raw_json",
            ]
            logger.warning(
                "[NGI] 检测到 %s 旧形状（%d 行），正在迁移为归一化表；"
                "原表将改名为 %s 留作快照", table, len(rows), backup,
            )
            cur.execute(f"ALTER TABLE {table} RENAME TO {backup}")
            cur.execute(ngi_store._param_ddl(table, fields))
            ngi_store._bulk_insert(cur, table, cols, records)
            out[rat] = f"migrated:{len(records)}"
            logger.warning(
                "[NGI] %s 迁移完成：%d 行 → %s（旧表保留在 %s）",
                table, len(records), table, backup,
            )
        cur.execute("COMMIT")
    except Exception:
        try:
            cur.execute("ROLLBACK")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NGI] 回滚旧表迁移失败，事务可能悬挂: %s", exc)
        raise
    return out


__all__ = [
    "classify_table", "raw_rows_from_legacy", "records_from_legacy",
    "migrate_legacy_tables",
]
