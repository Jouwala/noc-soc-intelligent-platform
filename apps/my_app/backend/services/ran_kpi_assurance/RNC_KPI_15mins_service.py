# -*- coding: utf-8 -*-
"""RNC KPI 小时看板数据服务（?page=ran_kpi_15mins 的 CPU/DSP/USP/EGPB 页签）。

数据来自远端 `ran_kpi_daily.sqlite3.rnc_kpi_hourly`（由 `RNC_KPI_15mins_query.py`
按 1 小时粒度同步），页面读取最近 **7 天** 的数据，按 BSC/RNC（ManagedElement）
展开多条折线，每张卡对应模板里的一个指标：

  CPU   2 指标   每次对象层默认：Rack→Shelf→Board→Physical
  DSP   3 指标   默认层：SubSystem→Unit→UpSlaveSunit
  USP   6 指标   默认层：Rack→Shelf→Board→Physical
  EGPB  2 指标   默认层：SubSystem→Unit→LogicalEthPort

聚合口径（页面卡头 ⓘ 也按这里写）：

  * 同一时刻、同一 BSC/RNC 下可能有多个物理对象（CPU/DSP/Unit/端口）。
  * 指标名以 Max / Peak / Maximum 开头或包含 ` max ` 的，按对象取 **最大值**
    （例如「Max ratio of CPU usage」= 该 RNC 下最忙 CPU 的小时峰值）。
  * 其余 Mean/Utilization 指标按对象取 **算术平均**。
  * 每个 BSC/RNC 在每个整点最多一个值；缺数据留空，不补 0。
  * 百分比指标库内是 0~1 比例（is_pct=1），接口保持原值，前端 ×100 展示。

缓存 / 单飞与 RAN 15 分钟服务一致：按类别 TTL 300s，同类别同一时刻只查一轮。
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from backend.services.db.pg_query import query_data
from backend.services.ran_kpi_assurance import RNC_KPI_15mins_query as q

logger = logging.getLogger("rnc_kpi_hourly")

CACHE_TTL = 300
EXPORT_LIMIT = 300000
WINDOW_DAYS = 7


def run_rnc_kpi_hourly_sync(full_backfill: bool = False) -> Dict[str, Any]:
    """任务入口：CPU/DSP/USP/EGPB 四个模板并行同步。"""
    return q.run_sync(full_backfill=full_backfill)


def _agg_mode(metric_name: str) -> str:
    low = (metric_name or "").lower()
    if low.startswith("max") or " peak " in f" {low} " or "maximum" in low or " max " in f" {low} ":
        return "max"
    return "avg"


def _query_category(category: str) -> Dict[str, Any]:
    t0 = time.time()
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    # 先在 SQL 里按 (指标, BSC/RNC, 小时) 聚合：原始对象明细一周可达 25 万行/类别，
    # 远端 /api/query 单次上限 50,000 行（直接 SELECT 会被截断丢指标）。
    # MAX/AVG 同时返回，由 Python 按指标名选 MAX（Max/Peak）或 AVG；
    # 只 group 原始文本列、不聚合文本列，避免 PG 读通道把 unit 当 safe_num。
    sql = (
        f'SELECT metric_key, metric_name, metric_order, unit, is_pct, '
        f'me_name, begin_time, MAX(value) AS mx, AVG(value) AS av, '
        f'MAX(end_time) AS latest_end '
        f'FROM "{q.TABLE}" WHERE category = \'{category}\' AND begin_time >= \'{cutoff}\' '
        f'GROUP BY metric_key, metric_name, metric_order, unit, is_pct, me_name, begin_time '
        f'ORDER BY metric_order, metric_key, begin_time, me_name'
    )
    res = query_data(sql, db=q.REMOTE_DB, limit=EXPORT_LIMIT)
    if not res.get("success", True):
        raise RuntimeError(res.get("error") or "远端返回 success=false")
    rows = res.get("rows") or []

    metric_info: Dict[str, dict] = {}
    latest = ""
    for r in rows:
        if len(r) < 10:
            continue
        key, name, order, unit, is_pct, me_name, begin, mx, av, end = r[:10]
        if not key or not begin or not me_name:
            continue
        me = str(me_name)
        key = str(key)
        begin_s = str(begin)
        if str(end or "") > latest:
            latest = str(end)
        if key not in metric_info:
            metric_info[key] = {
                "id": key, "title": str(name or key), "metric_name": str(name or key),
                "unit": unit or "", "order": int(order) if order is not None else 9999,
                "pct": bool(int(is_pct or 0)), "agg": _agg_mode(str(name or key)),
                "columns": ["Time", "Managed Element", "Value"], "rows": [],
                "error": "", "empty": False, "empty_reason": "",
            }
        raw_val = mx if metric_info[key]["agg"] == "max" else av
        try:
            agg_val = float(raw_val)
        except (TypeError, ValueError):
            continue
        metric_info[key]["rows"].append([begin_s[:16], me, round(agg_val, 6)])

    out = sorted(metric_info.values(), key=lambda w: (w["order"], w["title"]))
    for w in out:
        w["rows"].sort(key=lambda r: (r[0], r[1]))
        if not w["rows"]:
            w["empty"] = True
            w["empty_reason"] = "最近 7 天内暂无该指标的小时数据。"

    return {
        "meta": {
            "db": q.REMOTE_DB,
            "table": q.TABLE,
            "tech": category,
            "template": q.TEMPLATE_NAMES[category],
            "kind": "rnc",
            "gr": q.GR_HOUR,
            "gr_name": q.GR_NAME,
            "object_scope": "ALL",
            "object_group": q.OBJECT_GROUPS.get(category, ""),
            "window": {
                "start": cutoff[:16],
                "end": now.strftime("%Y-%m-%d %H:%M"),
                "days": WINDOW_DAYS,
            },
            "days": {},
            "count": len(out),
            "failed": sum(1 for w in out if w["error"]),
            "empty": sum(1 for w in out if w["empty"]),
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "cached": False,
            "latest": latest,
        },
        "tech": category,
        "title": f"RNC_KPI_Hourly_{category}",
        "widgets": out,
    }


_cache_lock = threading.Lock()
_cache: Dict[str, Dict[str, Any]] = {}
_flight: Dict[str, dict] = {}


def get_overview(category: str, force: bool = False) -> Dict[str, Any]:
    """单个 RNC 模板页签的整页数据（TTL 缓存 + 单飞）。"""
    category = category.upper()
    if category not in q.TEMPLATES:
        raise ValueError(f"不支持的 RNC 类别：{category}")
    now = time.time()
    if not force:
        with _cache_lock:
            hit = _cache.get(category)
            if hit is not None and (now - hit["at"]) < CACHE_TTL:
                data = copy.deepcopy(hit["data"])
                data["meta"]["cached"] = True
                return data

    with _cache_lock:
        fl = _flight.get(category)
        if fl is not None:
            ev, box = fl["ev"], fl["box"]
            leader = False
        else:
            ev, box = threading.Event(), {}
            _flight[category] = {"ev": ev, "box": box}
            leader = True

    if not leader:
        if not ev.wait(timeout=q.POLL_TIMEOUT + 60):
            raise RuntimeError(f"{category} 仍在取数，请稍后重试")
        if "error" in box:
            raise box["error"]
        return copy.deepcopy(box["data"])

    try:
        data = _query_category(category)
        box["data"] = data
        with _cache_lock:
            _cache[category] = {"at": time.time(), "data": data}
        return copy.deepcopy(data)
    except Exception as e:
        box["error"] = e
        raise
    finally:
        ev.set()
        with _cache_lock:
            cur = _flight.get(category)
            if cur is not None and cur["ev"] is ev:
                _flight.pop(category, None)


def health() -> Dict[str, Any]:
    """远端 rnc_kpi_hourly 表连通性与最新数据时间。"""
    try:
        res = query_data(
            f'SELECT COUNT(*) AS n, MAX("end_time") AS mx FROM "{q.TABLE}"',
            db=q.REMOTE_DB, limit=1)
        rows = res.get("rows") or []
        n, mx = (rows[0][0], rows[0][1]) if rows else (0, None)
        return {"ok": True, "db": q.REMOTE_DB, "table": q.TABLE,
                "rows": int(n or 0), "latest": mx}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "db": q.REMOTE_DB, "table": q.TABLE, "error": str(e)}


if __name__ == "__main__":
    import json
    import sys
    full = "--full" in sys.argv
    print(json.dumps(run_rnc_kpi_hourly_sync(full_backfill=full), ensure_ascii=False, indent=2))
