# -*- coding: utf-8 -*-
"""International Traffic by Trunk 页面 / 邮件的共用取数服务。

数据源：本机 PostgreSQL 的 ``cn_kpi."International_Traffic"`` 表。
该表由外部脚本 ``D:\\01_RPA\\Task\\PS_CS_CORE_Scripts\\international_traffic_hourly.py``
从 OSS 导出的 International_Traffic CSV 写入：只保留所有指标均不为 0 的行，
按 (Start Time, MO Location) upsert 累积，粒度为 1 小时。

口径
    · 每行 = 一个 MO Location 在一个小时的指标值；
    · 页面与邮件都只读这张表，不各自写 SQL，保证两边逐点同数；
    · 默认窗口 = 最近 7 个自然日（以表内最新数据日期为终点，最多 31 天）。
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

SCHEMA = "cn_kpi"
TABLE = "International_Traffic"

# 指标列（与 CSV 表头完全一致，顺序即页面/邮件中的展示顺序）
METRICS: List[str] = [
    "Outgoing MOU",
    "Incoming MOU",
    "Total MOU",
    "Times of Attempted Incoming Call",
    "Incoming Call Answer Duration(s)",
    "Times of Attempted Outgoing Call",
    "Times of Answered Outgoing Call",
]

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT_DAYS = 7
MAX_DAYS = 31


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _parse_date(text: Optional[str], field: str) -> Optional[date]:
    if not text:
        return None
    if not DATE_RE.match(text):
        raise ValueError(f"{field} 必须是 YYYY-MM-DD")
    return datetime.strptime(text, "%Y-%m-%d").date()


def fetch_traffic(start: Optional[str] = None, end: Optional[str] = None,
                  days: int = DEFAULT_DAYS) -> Dict[str, Any]:
    """读取 cn_kpi.International_Traffic 的时间窗口数据（PG 本机直读）。"""
    from backend.services.db.pg_query import query_pg

    days = max(1, min(int(days or DEFAULT_DAYS), MAX_DAYS))
    start_d = _parse_date(start, "start")
    end_d = _parse_date(end, "end")

    # 表内数据的时间边界：未指定区间时以最新数据日期为终点，避免页面停在旧日期
    bounds = query_pg(
        f'SELECT MIN({_q("Start Time")}) AS min_t, MAX({_q("Start Time")}) AS max_t '
        f'FROM {_q(TABLE)}',
        schema=SCHEMA, limit=5,
    )
    if not bounds.get("rows") or not bounds["rows"][0][1]:
        return {"meta": {"source": f"{SCHEMA}.{TABLE}", "start": "", "end": "",
                         "row_count": 0, "mo_count": 0, "days": days, "metrics": METRICS},
                "rows": []}
    max_t = str(bounds["rows"][0][1])
    max_d = datetime.strptime(max_t[:10], "%Y-%m-%d").date()
    if end_d is None:
        end_d = max_d if start_d is None else min(max_d, start_d + timedelta(days=MAX_DAYS - 1))
    if start_d is None:
        start_d = end_d - timedelta(days=days - 1)
    if start_d > end_d:
        raise ValueError("start 不能晚于 end")
    if (end_d - start_d).days + 1 > MAX_DAYS:
        raise ValueError(f"日期区间最多 {MAX_DAYS} 天")

    cols = '"Start Time", "MO Location", ' + ", ".join(_q(m) for m in METRICS)
    sql = (
        f"SELECT {cols} FROM {_q(TABLE)} "
        f"WHERE \"Start Time\" >= '{start_d.isoformat()} 00:00:00' "
        f"AND \"Start Time\" <= '{end_d.isoformat()} 23:59:59' "
        f'ORDER BY "Start Time", "MO Location"'
    )
    res = query_pg(sql, schema=SCHEMA, limit=200000)
    raw_rows = res.get("rows") or []
    rows: List[List[Any]] = []
    mos: set = set()
    for r in raw_rows:
        mo = str(r[1] or "")
        if not mo:
            continue
        mos.add(mo)
        rows.append([str(r[0]), mo] + [_to_float(v) for v in r[2:2 + len(METRICS)]])

    return {
        "meta": {
            "source": f"{SCHEMA}.{TABLE}",
            "start": start_d.isoformat(),
            "end": end_d.isoformat(),
            "latest": max_t,
            "row_count": len(rows),
            "mo_count": len(mos),
            "days": (end_d - start_d).days + 1,
            "metrics": METRICS,
            "truncated": bool(res.get("truncated")),
        },
        "rows": rows,
    }
