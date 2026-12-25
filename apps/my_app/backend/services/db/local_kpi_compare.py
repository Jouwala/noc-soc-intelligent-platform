# -*- coding: utf-8 -*-
"""本机 PG 与远程 .19 SQLite 的只读对账。

用法（双写上线后，跑一轮再比）：
    python -m backend.services.db.local_kpi_compare --db db_ps_cs_cn.sqlite3
    python -m backend.services.db.local_kpi_compare --db ran_kpi_daily.sqlite3 --table ran_kpi_15mins
    python -m backend.services.db.local_kpi_compare --db db.sqlite3 --json

只发 SELECT。对每张两边都有的表，比 COUNT(*) 和可选时间列的 MIN/MAX。
行数相等且时间水位相等 → 该表 ok；否则打印差异并以非零退出，供部署后判定。
fw 库已本地化（远端停在 2026-11-18），不在默认对账范围。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger("local_kpi_compare")

# 参与对账的逻辑库。fw 已本地化、远端已停更，不参与。
DEFAULT_COMPARE_DBS: tuple = (
    "db_ps_cs_cn.sqlite3",
    "ran_kpi_daily.sqlite3",
    "db.sqlite3",
    "ipran_ume_kpi.sqlite3",
    "ran_kpi_daily_202606.sqlite3",
    "lbr_ms_sla_kpi.sqlite3",
)


def verdict(local_n: int, remote_n: int, local_max: Optional[str] = None,
            remote_max: Optional[str] = None, local_min: Optional[str] = None,
            remote_min: Optional[str] = None, local_days=None, remote_days=None) -> str:
    """相等 → ok；本机少 → lag；本机多 → extra；
    行数相等但 MIN/MAX 不同 → diff；行数与水位相同但覆盖的天数不同 → gap。"""
    if local_n < remote_n:
        return "lag"
    if local_n > remote_n:
        return "extra"
    if local_min is not None and (local_min or "") != (remote_min or ""):
        return "diff"
    if (local_max or "") != (remote_max or ""):
        return "diff"
    if local_days is not None and remote_days is not None and int(local_days) != int(remote_days):
        return "gap"
    return "ok"


def _time_col(pg_cols: Sequence[str]) -> str:
    from backend.services.db.pg_mirror import _TIME_COLS

    for c in _TIME_COLS:
        if c in pg_cols:
            return c
    lower = {c.lower(): c for c in pg_cols}
    for c in _TIME_COLS:
        if c.lower() in lower:
            return lower[c.lower()]
    return ""


def _since_where(tcol: str, since: str) -> str:
    if not since:
        return ""
    safe = since.replace("'", "''")
    return f' WHERE "{tcol}" >= \'{safe}\''


def compare_table(db: str, table: str, since: str = "") -> Dict[str, Any]:
    """对一张表做本机 / 远程只读比对。失败不抛，放在 error 里。

    ``since`` 非空时只比该时间点之后的切片（部署后对上一轮用，避开历史遗留差异）。
    """
    from backend.services.db.pg_mirror import _connect, _q
    from backend.services.cn.cn_kpi_service import query_remote
    from backend.services.db.local_kpi_write import schema_for

    schema = schema_for(db)
    out: Dict[str, Any] = {"db": db, "schema": schema, "table": table}
    if not schema:
        out["error"] = "库未映射到本机 schema"
        return out
    try:
        conn = _connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s", (schema, table))
            cols = [r[0] for r in cur.fetchall()]
            if not cols:
                out["error"] = "本机无此表"
                return out
            tcol = _time_col(cols)
            if since and not tcol:
                out["error"] = "该表无时间列，不能按 since 过滤"
                return out
            where = _since_where(tcol, since) if tcol else ""
            if tcol:
                cur.execute(
                    f"SELECT COUNT(*), MIN({_q(tcol)})::text, MAX({_q(tcol)})::text, "
                    f"COUNT(DISTINCT substr({_q(tcol)}::text, 1, 10)) "
                    f"FROM {_q(schema)}.{_q(table)}{where}")
            else:
                cur.execute(f"SELECT COUNT(*), NULL, NULL, NULL FROM {_q(schema)}.{_q(table)}")
            local_n, local_min, local_max, local_days = cur.fetchone()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"本机读取失败: {exc}"
        return out

    try:
        rtcol = tcol
        rwhere = _since_where(rtcol, since) if rtcol else ""
        if rtcol:
            sql = (f'SELECT COUNT(*), MIN("{rtcol}"), MAX("{rtcol}"), '
                   f'COUNT(DISTINCT substr("{rtcol}", 1, 10)) '
                   f'FROM "{table}"{rwhere}')
        else:
            sql = f'SELECT COUNT(*), NULL, NULL, NULL FROM "{table}"'
        res = query_remote(sql, db=db, limit=1, timeout=180)
        rows = res.get("rows") or []
        if not rows:
            out["error"] = "远程无结果"
            return out
        remote_n, remote_min, remote_max, remote_days = rows[0]
        remote_n = int(remote_n or 0)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"远程读取失败: {exc}"
        return out

    out.update({
        "local_rows": int(local_n or 0), "remote_rows": remote_n,
        "local_min": local_min, "remote_min": remote_min,
        "local_max": local_max, "remote_max": remote_max,
        "local_days": local_days, "remote_days": remote_days,
        "time_col": tcol,
        "verdict": verdict(int(local_n or 0), remote_n,
                           str(local_max) if local_max else "",
                           str(remote_max) if remote_max else "",
                           str(local_min) if local_min else None,
                           str(remote_min) if remote_min else None,
                           local_days, remote_days),
    })
    return out


def remote_tables(db: str) -> List[str]:
    from backend.services.cn.cn_kpi_service import query_remote
    from backend.services.db.pg_mirror import _SKIP_TABLES

    res = query_remote("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name",
                       db=db, limit=500, timeout=60)
    return [str(r[0]) for r in (res.get("rows") or [])
            if not str(r[0]).startswith("sqlite_") and str(r[0]) not in _SKIP_TABLES]


def local_tables(schema: str) -> List[str]:
    from backend.services.db.pg_mirror import _connect

    conn = _connect()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY 1", (schema,))
        return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


def covered_tables(db: str) -> List[str]:
    """默认对账清单：本机 schema 已有、并且远端也有的表（看板在用的覆盖范围）。

    本机没有的远端表（如 db.sqlite3 里看板不用的 cell/hourly）不参与，避免默认全表
    必然 failed；要查单表可显式 --table。
    """
    from backend.services.db.local_kpi_write import schema_for

    schema = schema_for(db)
    if not schema:
        return []
    try:
        local = set(local_tables(schema))
    except Exception:  # noqa: BLE001
        return []
    try:
        remote = set(remote_tables(db))
    except Exception:  # noqa: BLE001
        return sorted(local)
    return sorted(local & remote)


def compare_db(db: str, tables: Optional[Sequence[str]] = None,
               since: str = "") -> List[Dict[str, Any]]:
    names = list(tables) if tables else covered_tables(db)
    return [compare_table(db, t, since) for t in names]


def summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    out = {"ok": 0, "lag": 0, "extra": 0, "diff": 0, "gap": 0, "error": 0}
    for r in rows:
        key = "error" if r.get("error") else r.get("verdict", "diff")
        out[key] = out.get(key, 0) + 1
    return out


def format_report(rows: Sequence[Dict[str, Any]]) -> str:
    lines = []
    for r in rows:
        if r.get("error"):
            lines.append(f"ERROR {r.get('db')}/{r.get('table')}: {r['error']}")
            continue
        lines.append(
            f"{r['verdict']:5} {r.get('db')}/{r.get('table')} "
            f"local={r['local_rows']} remote={r['remote_rows']} "
            f"max={r.get('local_max')} vs {r.get('remote_max')}"
        )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="本机 PG vs 远程 .19 只读对账")
    parser.add_argument("--db", default="", help=f"逻辑库名，缺省=全部 {list(DEFAULT_COMPARE_DBS)}")
    parser.add_argument("--table", default="", help="只比一张表")
    parser.add_argument("--since", default="",
                        help="只比该时间之后的切片，如 2026-12-25 11:00:00（部署后对上一轮用）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    dbs = [args.db] if args.db else list(DEFAULT_COMPARE_DBS)
    all_rows: List[Dict[str, Any]] = []
    for db in dbs:
        tables = [args.table] if args.table else None
        all_rows.extend(compare_db(db, tables, since=args.since))
    if args.json:
        print(json.dumps({"rows": all_rows, "summary": summary(all_rows)},
                         ensure_ascii=False, default=str))
    else:
        print(format_report(all_rows))
        print(f"\n总结: {summary(all_rows)}")
    return 0 if summary(all_rows).get("error", 0) == 0 and \
        summary(all_rows).get("ok", 0) == len(all_rows) and all_rows else 1


if __name__ == "__main__":
    sys.exit(main())
