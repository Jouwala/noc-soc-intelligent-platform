# -*- coding: utf-8 -*-
"""PostgreSQL 大表保留期清理（2026-12-29 新增，每日定时任务 pg_retention_cleanup）。

保留口径（2026-12-29 用户确认）
------------------------------
  * ipran_ume 10 张 15 分钟原始表保留 **35 天**（原生看板默认回看 31 天 + 4 天缓冲）；
  * ran_kpi.rnc_kpi_hourly 保留 **30 天**（RNC 看板只取最近 7 天）；
  * cn_kpi 的 8 张 5 分钟原始表保留 **90 天**（2026-12-29 用户确认）；
  * app.prtg_historical_samples / prtg_channel_samples 的 30 天由 PRTG 采集器自己的
    prune 执行（settings.DEFAULT_RAW_RETENTION_DAYS=30），5m/1h 聚合保留 180/400 天
    也由 collector.prune 执行，本模块不重复删；
  * app.ipt_power_snapshots 的 7→3 天由 ipt_power_collector 自己执行，本模块不重复删。

为什么单独做一个任务
--------------------
本机 PG 自 2026-12-26 起是唯一权威（KPI_REMOTE_WRITE=0），删掉的历史补不回来。
此前 IPRAN 15 分钟表与 rnc_kpi_hourly 没有任何清理，前者约 11 GB/月、后者约 1.4 GB/月。
规则写死在代码里（不读可编辑配置），只作用显式列出的表，避免「配置写错删空整表」。

安全边界
--------
  * 只删 RULES 显式列出的表；按时间列 `< cutoff` **分批**删（默认 5 万行/批，
    每表单次最多 100 万行），避免长事务、大 WAL 与表锁；
  * 时间列是 TEXT 且各表格式不统一：Metro_ring 是 `YYYY-MM-DDTHH:MM:SS+00:00`，
    其余 IPRAN 表与 rnc 是 `YYYY-MM-DD HH:MM:SS` —— 每张表用**自己的格式**生成
    cutoff，并加下界（2000-01-01 同格式）与整串格式正则，空串/脏值/另一种格式
    不会被当成「比 cutoff 老」而误删；不用函数包列，保索引范围；
  * 目标表/时间列不存在 → 记为该表失败，不猜测、不建表；
  * 仅 PG 模式执行；SQLite 回退模式直接跳过（这些大表在 PG）；
  * `PG_RETENTION_DRY_RUN=1` 只统计不删除；`PG_RETENTION_BATCH_ROWS` /
    `PG_RETENTION_MAX_ROWS` 可调批次与单表单次上限。

注意：DELETE 只释放页给后续复用，磁盘真正变小还需要低峰 VACUUM / REINDEX
（或 pg_repack）。本任务不自动执行 VACUUM FULL（会长时间锁表）。
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Sequence

logger = logging.getLogger("pg_retention")

ENV_DRY_RUN = "PG_RETENTION_DRY_RUN"
ENV_BATCH_ROWS = "PG_RETENTION_BATCH_ROWS"
ENV_MAX_ROWS = "PG_RETENTION_MAX_ROWS"
DEFAULT_BATCH_ROWS = 50_000
DEFAULT_MAX_ROWS_PER_TABLE = 1_000_000

# 下界 + 格式正则：避免把空串/脏值/另一种格式误判为「比 cutoff 老」而删掉。
# 下界用与表内时间列相同的文本格式，配合 `< cutoff` 走 (Begin Time, ...) 索引范围。
_MIN_TIME_BY_STYLE = {
    "space": "2000-01-01 00:00:00",
    "iso_t": "2000-01-01T00:00:00+00:00",
}
_TIME_PATTERN_BY_STYLE = {
    "space": r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$",
    "iso_t": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+00:00$",
}


@dataclass(frozen=True)
class RetentionRule:
    """一张表的保留期规则。schema/table/time_column 都是代码内常量，方可拼 SQL。"""

    schema: str
    table: str
    time_column: str
    time_style: str  # space | iso_t
    retention_days: int


# IPRAN 15 分钟表：Metro_ring 的历史格式是 ISO-T+00:00，其余是空格格式。
# 新增 IPRAN 15 分钟表时要先核对时间格式再登记这里，否则会漏删或误删。
IPRAN_15MIN_TABLES: tuple[tuple[str, str], ...] = (
    ("Banjor_ELWA_me_15mins", "space"),
    ("DWDM_OPTICAL_me_15mins", "space"),
    ("Gbarnga_Buchanna_RIA_Kakata_me_15mins", "space"),
    ("HQ_M6K_FW_bnctp_15mins", "space"),
    ("IPCORE_HQ_ODC_bnctp_15mins", "space"),
    ("IPCORE_ROUTERS_me_15mins", "space"),
    ("IPCORE_SWITCHES_ip_interface_15mins", "space"),
    ("IPRAN_ALL_me_15mins", "space"),
    ("Metro_ring_me_15mins", "iso_t"),
    ("OLT_bnctp_15mins", "space"),
)

RULES: tuple[RetentionRule, ...] = tuple(
    RetentionRule("ipran_ume", table, "Begin Time", style, 35)
    for table, style in IPRAN_15MIN_TABLES
) + tuple(
    RetentionRule("cn_kpi", table, "Begin Time", "space", 90)
    for table in (
        "5mins_3G_FDD_DATA_TRAFFIC_TEMPLATE_OSS_UME",
        "5mins_4G_FDD_DATA_TRAFFIC_TEMPLATE_OSS_UME",
        "5mins_DATA_SUBSCRIBERS_TEMPLATE_OSS_UME",
        "5mins_FREE_RATING_GROUP_TEMPLATE_OSS_update_UME",
        "5mins_VLR_SUBSCRIBERS_TEMPLATE_OSS_UME",
        "5mins_VOICE_TRAFFIC_TEMPLATE_OSS_UME",
        "5mins_xGW_CPU_USAGE_TEMPLATE_OSS_UME_UME",
        "5mins_xGW_LICENSE_OCCUPANCY_TEMPLATE_OSS_UME",
    )
) + (
    RetentionRule("ran_kpi", "rnc_kpi_hourly", "begin_time", "space", 30),
)


def _env_positive_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _q(name: str) -> str:
    """双引号标识符；只接受代码常量，仍做转义兜底。"""
    return '"' + str(name).replace('"', '""') + '"'


def cutoff_text(now: datetime, retention_days: int, time_style: str) -> str:
    """生成与目标表时间列**同格式**的截断值（UTC）。"""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.astimezone(timezone.utc) - timedelta(days=retention_days)
    if time_style == "iso_t":
        return cutoff.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    if time_style == "space":
        return cutoff.strftime("%Y-%m-%d %H:%M:%S")
    raise ValueError(f"未知时间格式: {time_style}")


def _count_eligible(conn: Any, rule: RetentionRule, cutoff: str) -> int:
    sql = (
        f"SELECT COUNT(*) FROM {_q(rule.schema)}.{_q(rule.table)} "
        f"WHERE {_q(rule.time_column)} >= ? AND {_q(rule.time_column)} < ? "
        f"AND {_q(rule.time_column)} ~ ?"
    )
    row = conn.execute(sql, (
        _MIN_TIME_BY_STYLE[rule.time_style], cutoff, _TIME_PATTERN_BY_STYLE[rule.time_style],
    )).fetchone()
    return int(row[0] or 0) if row else 0


def _delete_batch(conn: Any, rule: RetentionRule, cutoff: str, limit: int) -> int:
    """删一批；用 ctid 子查询限制每批行数，不锁整表、不产生超长事务。"""
    full = f"{_q(rule.schema)}.{_q(rule.table)}"
    sql = (
        f"DELETE FROM {full} WHERE ctid IN ("
        f"SELECT ctid FROM {full} WHERE {_q(rule.time_column)} >= ? "
        f"AND {_q(rule.time_column)} < ? AND {_q(rule.time_column)} ~ ? LIMIT ?)"
    )
    cur = conn.execute(sql, (
        _MIN_TIME_BY_STYLE[rule.time_style], cutoff,
        _TIME_PATTERN_BY_STYLE[rule.time_style], int(limit),
    ))
    deleted = cur.rowcount
    return int(deleted) if deleted and deleted > 0 else 0


def clean_rule(
    conn: Any,
    rule: RetentionRule,
    *,
    now: datetime,
    dry_run: bool,
    batch_rows: int,
    max_rows: int,
) -> dict[str, Any]:
    """处理单张表，返回审计信息；异常上抛由调用方记为该表失败。"""
    cutoff = cutoff_text(now, rule.retention_days, rule.time_style)
    full = f"{rule.schema}.{rule.table}"
    if dry_run:
        eligible = _count_eligible(conn, rule, cutoff)
        return {
            "table": full,
            "retention_days": rule.retention_days,
            "cutoff": cutoff,
            "eligible_rows": eligible,
            "deleted_rows": 0,
            "would_delete_rows": min(eligible, max_rows),
            "dry_run": True,
        }

    deleted_total = 0
    while deleted_total < max_rows:
        limit = min(batch_rows, max_rows - deleted_total)
        deleted = _delete_batch(conn, rule, cutoff, limit)
        if deleted <= 0:
            break
        deleted_total += deleted
    return {
        "table": full,
        "retention_days": rule.retention_days,
        "cutoff": cutoff,
        "deleted_rows": deleted_total,
        "dry_run": False,
    }


def run_pg_retention_cleanup(
    *,
    now: Optional[datetime] = None,
    rules: Optional[Sequence[RetentionRule]] = None,
    dry_run: Optional[bool] = None,
    batch_rows: Optional[int] = None,
    max_rows: Optional[int] = None,
    connect: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    """定时任务入口：返回汇总 dict，禁止 sys.exit / 抛到 runner。"""
    start = time.time()
    now = now or datetime.now(timezone.utc)
    rules = tuple(rules or RULES)
    if dry_run is None:
        dry_run = os.environ.get(ENV_DRY_RUN, "0").strip() == "1"
    batch_rows = batch_rows or _env_positive_int(ENV_BATCH_ROWS, DEFAULT_BATCH_ROWS)
    max_rows = max_rows or _env_positive_int(ENV_MAX_ROWS, DEFAULT_MAX_ROWS_PER_TABLE)

    try:
        from backend.database import DB_MODE
    except Exception as e:  # noqa: BLE001
        logger.warning("读取数据库模式失败: %s", e)
        return {
            "success": False,
            "skipped": "db-mode-unavailable",
            "errors": [f"读取 DB_MODE 失败: {e}"],
            "message": "PG 保留期清理未执行：无法读取数据库模式",
            "elapsed_seconds": round(time.time() - start, 2),
        }
    if DB_MODE != "pg":
        return {
            "success": True,
            "skipped": "not-pg",
            "dry_run": bool(dry_run),
            "tables": [],
            "deleted_rows": 0,
            "errors": [],
            "message": f"PG 保留期清理跳过：当前 DB_MODE={DB_MODE}（这些大表只在 PG）",
            "elapsed_seconds": round(time.time() - start, 2),
        }

    if connect is None:
        from backend.database import get_raw_connection

        def connect():
            return get_raw_connection(logical_name="app", timeout=30)

    details: list[dict[str, Any]] = []
    errors: list[str] = []
    for rule in rules:
        try:
            with connect() as conn:
                # 单批删除应有界；锁等待过久宁可这批失败、下轮再来，不堵住采集写入。
                conn.execute("SET statement_timeout = '300s'")
                conn.execute("SET lock_timeout = '10s'")
                details.append(clean_rule(
                    conn, rule, now=now, dry_run=bool(dry_run),
                    batch_rows=batch_rows, max_rows=max_rows,
                ))
        except Exception as e:  # noqa: BLE001 - 单表失败不拖垮其它表
            logger.warning("PG 保留期清理失败 %s.%s: %s", rule.schema, rule.table, e)
            errors.append(f"{rule.schema}.{rule.table}: {type(e).__name__}: {e}")

    total = sum(int(d.get("deleted_rows") or 0) for d in details)
    mode = "DRY RUN 只统计" if dry_run else "已删除"
    summary = {
        "success": not errors,
        "dry_run": bool(dry_run),
        "tables": details,
        "deleted_rows": total,
        "errors": errors,
        "batch_rows": batch_rows,
        "max_rows_per_table": max_rows,
        "message": (
            f"PG 保留期清理（{mode}）：{len(details)} 张表，共删除 {total} 行"
            + (f"，{len(errors)} 张表失败" if errors else "")
        ),
        "elapsed_seconds": round(time.time() - start, 2),
    }
    logger.info(summary["message"])
    return summary


if __name__ == "__main__":
    import json
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    t0 = time.time()
    print(json.dumps(run_pg_retention_cleanup(), ensure_ascii=False, indent=2, default=str))
    print(f"总运行时间: {time.time() - t0:.2f} 秒")
