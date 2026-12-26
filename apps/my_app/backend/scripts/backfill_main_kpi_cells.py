# -*- coding: utf-8 -*-
"""把远端 db.sqlite3 的 3 张 Main KPI Cell 日表一次性回填到本机 PG native_db。

背景：2026-12-26 本地权威收口。Site/Group 6 表已有本机直写，Cell 3 表此前由
远端独占；本脚本先把历史全量搬到本机（远端只读），之后 main_kpi_sync 的 Excel
上传由 local_kpi_excel.write_excel_upload_local 按切片替换写入本机。

用法（生产 Python，读取 backend/.env 的 PG 配置）::

    cd apps/my_app
    python -m backend.scripts.backfill_main_kpi_cells --dry-run
    python -m backend.scripts.backfill_main_kpi_cells
    python -m backend.scripts.backfill_main_kpi_cells --table 2G_Main_Kpi_Cell_Daily
    python -m backend.scripts.backfill_main_kpi_cells --replace   # 已有半成品时重来

设计要点
- 远端只读：只发 SELECT（经 cn_kpi_service.query_remote，只读守卫在远端 API）。
- 行序稳定：按 SQLite rowid 分页（SELECT rowid, ... WHERE rowid > ? ORDER BY rowid），
  避免大 OFFSET；每页提交，advisory lock 与 pg_mirror / 本机直写互斥。
- 保留重复：3G/4G 远端历史里有完全重复行（SQLite 表无主键）；本机表与远端同构
  （列名顺序相同、全部 TEXT、无唯一索引），回填时逐行插入、不去重。
- 幂等：本机表行数已等于远端行数时跳过；部分写入需 --replace 清空重来。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Dict, List, Sequence

TABLES = (
    "2G_Main_Kpi_Cell_Daily",
    "3G_Main_Kpi_Cell_Daily",
    "4G_Main_Kpi_Cell_Daily",
)
SRC_DB = "db.sqlite3"
SCHEMA = "native_db"


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _remote_query(sql: str, limit: int = 1, timeout: int = 300) -> Dict[str, Any]:
    from backend.services.cn.cn_kpi_service import query_remote

    res = query_remote(sql, db=SRC_DB, limit=limit, timeout=timeout)
    if res.get("error"):
        raise RuntimeError(f"远端查询失败: {res.get('error')}")
    return res


def _local_table_info(cur, table: str):
    cur.execute(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema=%s AND table_name=%s", (SCHEMA, table))
    if not cur.fetchone():
        return None
    cur.execute(f"SELECT count(*) FROM {_q(SCHEMA)}.{_q(table)}")
    return int((cur.fetchone() or [0])[0] or 0)


def backfill_table(table: str, *, replace: bool = False, batch: int = 20000,
                   dry_run: bool = False, timeout: int = 300) -> Dict[str, Any]:
    from backend.services.db.pg_mirror import (
        MIRROR_LOCK_KEY, _connect, _ensure_schema, _ensure_table, _upsert,
    )

    t0 = time.time()
    cols = [str(c) for c in (_remote_query(f"SELECT * FROM {_q(table)} LIMIT 0").get("columns") or [])]
    if not cols:
        raise RuntimeError(f"{table}: 读不到远端列名")
    res = _remote_query(f"SELECT count(*), min(rowid), max(rowid) FROM {_q(table)}")
    remote_n, min_rid, max_rid = (int(res["rows"][0][0]), int(res["rows"][0][1]), int(res["rows"][0][2]))
    print(f"[{table}] remote rows={remote_n} cols={len(cols)} rowid={min_rid}..{max_rid}", flush=True)
    if dry_run:
        return {"table": table, "dry_run": True, "remote_rows": remote_n, "columns": len(cols)}

    conn = _connect()
    cur = conn.cursor()
    locked = False
    try:
        cur.execute("SET lock_timeout = '120s'")
        cur.execute("SELECT pg_advisory_lock(%s)", (MIRROR_LOCK_KEY,))
        locked = True
        _ensure_schema(cur, SCHEMA)
        conn.commit()
        local_n = _local_table_info(cur, table)
        if local_n == remote_n and local_n is not None and not replace:
            print(f"[{table}] local already {local_n} rows == remote, skip", flush=True)
            return {"table": table, "skipped": "already-complete", "remote_rows": remote_n,
                    "local_rows": local_n}
        if local_n is not None:
            if local_n and not replace:
                raise RuntimeError(f"{table}: 本机已有 {local_n} 行（远端 {remote_n}），"
                                   f"疑似半成品；确认后加 --replace 重来")
            cur.execute(f"DROP TABLE {_q(SCHEMA)}.{_q(table)}")
            conn.commit()
        _ensure_table(cur, SCHEMA, table, cols, [])
        conn.commit()
        # INSERT 语句按列名；_upsert 内部把值转为 TEXT/NULL，并按 batch 分批。
        select_cols = ", ".join(_q(c) for c in cols)
        last_rid = (min_rid or 1) - 1
        written = 0
        pages = 0
        while True:
            sql = (f"SELECT rowid, {select_cols} FROM {_q(table)} "
                   f"WHERE rowid > {int(last_rid)} ORDER BY rowid LIMIT {int(batch)}")
            res = _remote_query(sql, limit=batch, timeout=timeout)
            rows = res.get("rows") or []
            if not rows:
                break
            page_rid = [int(r[0]) for r in rows]
            data = [r[1:] for r in rows]
            _upsert(cur, SCHEMA, table, cols, [], data, batch=1000)
            conn.commit()
            written += len(data)
            pages += 1
            last_rid = max(page_rid)
            if pages % 5 == 0 or len(rows) < batch:
                print(f"[{table}] page {pages} rid={last_rid} written={written} "
                      f"{time.time()-t0:.1f}s", flush=True)
            if len(rows) < batch:
                break
        cur.execute(f"SELECT count(*) FROM {_q(SCHEMA)}.{_q(table)}")
        local_final = int((cur.fetchone() or [0])[0] or 0)
        if local_final != remote_n:
            raise RuntimeError(f"{table}: 回填后本机 {local_final} 行 != 远端 {remote_n} 行")
        print(f"[{table}] done local={local_final} remote={remote_n} pages={pages} "
              f"{time.time()-t0:.1f}s", flush=True)
        return {"table": table, "remote_rows": remote_n, "local_rows": local_final,
                "columns": len(cols), "pages": pages, "seconds": round(time.time() - t0, 1)}
    finally:
        try:
            if locked:
                cur.execute("SELECT pg_advisory_unlock(%s)", (MIRROR_LOCK_KEY,))
        except Exception:  # noqa: BLE001 — 连接断开时锁随 session 释放
            pass
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回填 Main KPI Cell 日表到本机 native_db")
    ap.add_argument("--table", action="append", choices=TABLES, default=None)
    ap.add_argument("--batch", type=int, default=20000)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    tables = args.table or list(TABLES)
    out: List[Dict[str, Any]] = []
    for table in tables:
        out.append(backfill_table(table, replace=args.replace, batch=args.batch,
                                  dry_run=args.dry_run, timeout=args.timeout))
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
