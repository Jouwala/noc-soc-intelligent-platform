# -*- coding: utf-8 -*-
"""International Traffic by Trunk 页面 API（?page=international_traffic_by_trunk）。

GET /api/international-traffic/by-trunk
    ?start=YYYY-MM-DD&end=YYYY-MM-DD   含端点的日期区间（默认最近 7 天，上限 31 天）
    ?days=N                            未给 start/end 时的窗口天数（1..31，默认 7）
    -> {meta:{source,start,end,latest,row_count,mo_count,days,metrics,truncated},
        rows:[[Start Time, MO Location, 7 个指标...], ...]}
"""
import logging

from fastapi import APIRouter, HTTPException, Query

from backend.services import international_traffic_service as svc

logger = logging.getLogger("international_traffic")

router = APIRouter(prefix="/api/international-traffic", tags=["international-traffic"])


@router.get("/by-trunk")
def by_trunk(start: str = Query(None, description="起始日期 YYYY-MM-DD（含）"),
             end: str = Query(None, description="结束日期 YYYY-MM-DD（含）"),
             days: int = Query(svc.DEFAULT_DAYS, ge=1, le=svc.MAX_DAYS,
                               description="未给 start/end 时的窗口天数")):
    try:
        return svc.fetch_traffic(start=start, end=end, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001 — 页面要看到明确失败，不静默空白
        logger.error("读取 International_Traffic 失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"读取 cn_kpi.International_Traffic 失败: {exc}")
