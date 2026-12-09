# -*- coding: utf-8 -*-
"""把 ``fw_native`` 里缺失的历史行补进本机 PG 的 ``fw`` schema。

为什么需要
----------
``fw_kpi_sync`` 自 2026-11-25 起**只写本机 PG 的 fw schema**，不再写
192.168.100.19 的远端 fw_db.sqlite；而 ``fw`` 表在 2026-08-05 ~ 2026-10-05
有一段断档（旧逻辑只在远端写入失败时才兜底写本地）。同期历史只存在于
``fw_native.device_whole_throughput``（远端 fw_db 的镜像）。

2026-12-07 起 ``?page=finebi_fw_daily`` 改读 ``fw``。不补这段历史的话，
默认全历史趋势会在 8~10 月出现空洞。本脚本按 ``(device_id, time_full)``
**只补缺失行**，不覆盖 ``fw`` 已有的值；重复执行幂等。

用法::

    python -m backend.scripts.backfill_fw_pg --dry-run
    python -m backend.scripts.backfill_fw_pg

只支持 PG 模式；SQLite 模式下 ``fw_native`` 与 ``fw`` 这两个 schema 概念
都不存在，脚本会直接报错退出。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.database import DB_MODE, get_raw_connection  # noqa: E402

DB = "fw_db.sqlite"
TABLE = "device_whole_throughput"
TARGET = f"fw.{TABLE}"
SOURCE = f"fw_native.{TABLE}"


def _missing_stats(cur):
    cur.execute(
        f"""
        SELECT count(*), min(n.time_full), max(n.time_full)
        FROM {SOURCE} n
        WHERE NOT EXISTS (
            SELECT 1 FROM {TARGET} f
            WHERE f.device_id = n.device_id AND f.time_full = n.time_full
        )
        """
    )
    return cur.fetchone()


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 fw schema 的缺失历史行")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写入")
    args = parser.parse_args()

    if DB_MODE != "pg":
        print(f"[FAIL] 当前 MY_APP_DB_MODE={DB_MODE}，本脚本只支持 pg 模式")
        return 2

    conn = get_raw_connection(DB, logical_name="fw_db", timeout=30)
    try:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass(?)", (SOURCE,))
        if cur.fetchone()[0] is None:
            print(f"[FAIL] 找不到 {SOURCE}（本机镜像未建立？）")
            return 2

        cur.execute(f"SELECT count(*), min(time_full), max(time_full) FROM {TARGET}")
        before = cur.fetchone()
        missing, lo, hi = _missing_stats(cur)
        print(f"[INFO] {TARGET} 现有 {before[0]} 行（{before[1]} ~ {before[2]}）")
        print(f"[INFO] 缺失 {missing} 行（{lo} ~ {hi}）")
        if args.dry_run:
            print("[DRY-RUN] 未写入")
            return 0
        if not missing:
            print("[OK] 没有需要回填的行")
            return 0

        cur.execute(
            f"""
            INSERT INTO {TARGET} (device_id, time_full, time_label, in_bps, out_bps)
            SELECT n.device_id, n.time_full, n.time_label,
                   n.in_bps::bigint, n.out_bps::bigint
            FROM {SOURCE} n
            WHERE NOT EXISTS (
                SELECT 1 FROM {TARGET} f
                WHERE f.device_id = n.device_id AND f.time_full = n.time_full
            )
            """
        )
        inserted = cur.rowcount
        conn.commit()
        cur.execute(f"SELECT count(*), min(time_full), max(time_full) FROM {TARGET}")
        after = cur.fetchone()
        print(f"[OK] 写入 {inserted} 行；{TARGET} 现在 {after[0]} 行"
              f"（{after[1]} ~ {after[2]}）")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
