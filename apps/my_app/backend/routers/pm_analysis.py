# -*- coding: utf-8 -*-
"""PM（预防性维护工单 PMT）执行与超期分析 API。

对应页面：前端「运维监控 / PM 执行分析」（`frontend/src/pages/PmExecutionAnalysis.tsx`）。

九个端点，全部只读：
  GET /api/pm-analysis/filters            筛选项（PM 计划 / 状态 / 站点 / 处理人 / 时间范围）
  GET /api/pm-analysis/overview           按 PM 计划 (pmp_no) 的聚合（KPI + 图表 + 表格）
  GET /api/pm-analysis/drilldown          明细下钻，卡片上的每个数字都能点进来
  GET /api/pm-analysis/workflow           里程碑到达量 / 滞留量 / 各环节停留耗时
  GET /api/pm-analysis/workflow-drilldown 里程碑下钻（走过 / 当前停在该节点）
  GET /api/pm-analysis/site-progress     最新实际计划季度的县级进度与站点工单
  GET /api/pm-analysis/site-snags        Punchlist 问题工单
  GET /api/pm-analysis/site-snags/export 当前筛选条件下的全部 Snag（全量导出）
  GET /api/pm-analysis/site-snags/{wo_id}/attachments/{attachment_id}  问题照片

口径说明（字段语义陷阱、超期定义、下钻与概览如何保持一致）
统一写在 `backend/services/pm/pm_caliber.py` 的模块 docstring —— 改口径只改那里。
里程碑顺序严格按 eFlow 的 Workflow History（`queryAllSteps`，payload
`eflow-pm-task`）：Create → Schedule → Accept → Process → PMManagerApprove
→ FLMLeaderApprove → Closed（**与 pm_caliber 里的「真实时序」相反**，见
`backend/services/pm/pm_workflow_service.py` 的模块 docstring）。
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Query, Response

from backend.services.pm import pm_analysis_service as svc
from backend.services.pm import pm_snag_service as snags
from backend.services.pm import pm_site_progress as progress
from backend.services.pm import pm_workflow_service as wfs

logger = logging.getLogger("pm_analysis")

router = APIRouter(prefix="/api/pm-analysis", tags=["pm-analysis"])


def _snag_query_args(plans: str, col_filters: str) -> tuple[list[str], dict[str, str]]:
    """解析并校验 Snag 列表/导出共用的计划号与列过滤参数。"""
    plan_values = [item.strip() for item in plans.split(",") if item.strip()]
    if len(plan_values) > 30:
        raise HTTPException(status_code=422, detail="计划号筛选最多 30 个")
    filters: dict[str, str] = {}
    if col_filters.strip():
        try:
            parsed = json.loads(col_filters)
        except (json.JSONDecodeError, TypeError) as exc:
            raise HTTPException(status_code=422, detail="列过滤条件格式错误") from exc
        if not isinstance(parsed, dict) or len(parsed) > len(snags.FILTER_FIELDS):
            raise HTTPException(status_code=422, detail="列过滤条件格式错误")
        for key, value in parsed.items():
            if key not in snags.FILTER_FIELDS:
                raise HTTPException(status_code=422, detail="不支持的列过滤字段")
            if not isinstance(value, str) or len(value) > 200:
                raise HTTPException(status_code=422, detail="列过滤值格式错误")
            if value.strip():
                filters[key] = value.strip()
    return plan_values, filters


@router.get("/filters")
def filters():
    """筛选项。失败不抛 500，回一份空壳 + 默认窗口，保证页面能渲染出来。"""
    try:
        return svc.get_filters()
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/filters] 失败: %s", exc)
        start, end = svc.default_window()
        return {
            "pmp_nos": [], "statuses": [], "sites": [], "handlers": [],
            "default_start": start, "default_end": end,
            "min_time": "", "max_time": "", "row_count": 0,
            "error": str(exc),
        }


@router.get("/overview")
def overview(
    start: str = Query("", description="起始日期 YYYY-MM-DD，空则用默认窗口"),
    end: str = Query("", description="结束日期 YYYY-MM-DD，空则用默认窗口"),
):
    """按 PM 计划 (pmp_no) 的执行与超期情况总览。"""
    try:
        return svc.build_overview(start, end)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/overview] 失败: %s", exc)
        return svc._empty_overview(  # noqa: SLF001 - 与服务层共用同一份空壳结构
            start, end, [f"load_failed: {exc}"]
        )


@router.get("/drilldown")
def drilldown(
    start: str = Query("", description="起始日期 YYYY-MM-DD"),
    end: str = Query("", description="结束日期 YYYY-MM-DD"),
    metric: str = Query(
        "total",
        description="下钻批次: total/closed/open/overdue/on_time/not_started/"
                    "closed_overdue/open_overdue/open_on_time",
    ),
    pmp_no: str = Query("", max_length=60, description="PM 计划号，空表示全部"),
    status: str = Query("", max_length=60, description="工单状态，空表示全部"),
    site_name: str = Query("", max_length=160, description="站点名，空表示全部"),
    handler: str = Query("", max_length=200, description="当前处理人，空表示全部"),
    month: str = Query("", max_length=7, description="生成月份 YYYY-MM，空表示全部"),
    limit: int = Query(svc.MAX_DETAIL_ROWS, ge=1, le=svc.MAX_DETAIL_ROWS,
                       description="取样上限，截断时 meta.warnings 会显式说明"),
):
    """下钻明细。

    ⚠️ metric 与各维度参数的组合必须与点击来源的卡片维度完全一致，
    否则明细行数与卡片数字对不上（见服务层 docstring）。
    """
    try:
        return svc.build_drilldown(start, end, metric=metric, pmp_no=pmp_no,
                                   status=status, site_name=site_name,
                                   handler=handler, month=month, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/drilldown] 失败: %s", exc)
        return {
            "meta": {"warnings": [f"load_failed: {exc}"], "metric": metric},
            "metric": metric, "pmp_no": pmp_no, "status": status,
            "site_name": site_name, "handler": handler, "month": month,
            "total": 0, "truncated": False,
            "rows": [], "columns": list(svc._DETAIL_COLUMNS),  # noqa: SLF001
        }


@router.get("/workflow")
def workflow(
    start: str = Query("", description="起始日期 YYYY-MM-DD"),
    end: str = Query("", description="结束日期 YYYY-MM-DD"),
    pmp_no: str = Query("", max_length=60, description="PM 计划号，空表示全部"),
):
    """里程碑到达量 / 滞留量 / 各环节停留耗时。

    ⚠️ 顺序按 eFlow Workflow History：Create → Schedule → Accept → Process
    → PM Manager Approve → FLM Leader Approve → Closed。
    `pmp_no` 与概览的计划筛选同口径（都走 `pm_caliber.base_where`），
    前端的计划号前端筛选会把它透传过来，保证里程碑与 KPI 用同一批工单。
    """
    try:
        return wfs.build_workflow(start, end, pmp_no=pmp_no)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/workflow] 失败: %s", exc)
        return {
            "meta": {"warnings": [f"load_failed: {exc}"], "pmp_no": pmp_no},
            "milestones": [], "total": 0, "closed": 0, "in_flight": 0,
        }


@router.get("/workflow-drilldown")
def workflow_drilldown(
    start: str = Query("", description="起始日期 YYYY-MM-DD"),
    end: str = Query("", description="结束日期 YYYY-MM-DD"),
    key: str = Query(
        "", max_length=32,
        description="里程碑 key：created/scheduled/accepted/processed/"
                    "pm_approved/flm_approved/closed",
    ),
    kind: str = Query(
        "arrived",
        description="arrived=走过该里程碑 / current=当前停在该里程碑 / done=已关闭（仅 closed）",
    ),
    pmp_no: str = Query("", max_length=60, description="PM 计划号，空表示全部"),
    limit: int = Query(svc.MAX_DETAIL_ROWS, ge=1, le=svc.MAX_DETAIL_ROWS,
                       description="取样上限，截断时 meta.warnings 会显式说明"),
):
    """里程碑下钻：走过 / 停在该节点的 PMT，按停留天数倒序。"""
    try:
        return wfs.drill_workflow(start, end, key=key, kind=kind,
                                  pmp_no=pmp_no, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/workflow-drilldown] 失败: %s", exc)
        return {
            "meta": {"warnings": [f"load_failed: {exc}"], "key": key},
            "key": key, "kind": kind, "pmp_no": pmp_no,
            "total": 0, "truncated": False, "rows": [],
        }


@router.get("/site-progress")
def site_progress():
    """最新实际计划季度的县级 PMT 进度及同口径站点工单投影，不受日历跨年影响。"""
    try:
        return progress.build_site_progress()
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/site-progress] 读取失败: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="Site PM Progress 读取失败，请稍后重试") from exc


@router.get("/site-snags")
def site_snags(
    start: str = Query("", description="Punchlist 创建起始日期 YYYY-MM-DD，空则用默认窗口"),
    end: str = Query("", description="Punchlist 创建结束日期 YYYY-MM-DD，空则用默认窗口"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=snags.MAX_PAGE_SIZE, description="每页 Punchlist 工单数"),
    plans: str = Query("", max_length=1200, description="逗号分隔的 PM 计划号，用于筛父 PMT"),
    q: str = Query("", max_length=200, description="模糊搜索：忽略大小写与重音，多词全部命中"),
    col_filters: str = Query("", max_length=4000, description="列过滤 JSON：列键 → 包含文本"),
):
    """Site PM Snag Tracker 当前页（读本机定时同步表，不再逐页请求 eFlow）。"""
    plan_values, filters = _snag_query_args(plans, col_filters)
    try:
        return snags.list_site_snags(
            start, end, page=page, page_size=page_size,
            plans=plan_values, q=q, filters=filters,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/site-snags] 读取失败: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Snag 本地数据读取失败，请稍后重试") from exc


@router.get("/site-snags/export")
def site_snags_export(
    start: str = Query("", description="Punchlist 创建起始日期 YYYY-MM-DD，空则用默认窗口"),
    end: str = Query("", description="Punchlist 创建结束日期 YYYY-MM-DD，空则用默认窗口"),
    plans: str = Query("", max_length=1200, description="逗号分隔的 PM 计划号，用于筛父 PMT"),
    q: str = Query("", max_length=200, description="模糊搜索：忽略大小写与重音，多词全部命中"),
    col_filters: str = Query("", max_length=4000, description="列过滤 JSON：列键 → 包含文本"),
):
    """按当前日期/计划/搜索/列过滤条件返回全部命中 Snag，不分页。"""
    plan_values, filters = _snag_query_args(plans, col_filters)
    try:
        return snags.list_all_site_snags(
            start, end, plans=plan_values, q=q, filters=filters,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/site-snags/export] 读取失败: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Snag 全量导出读取失败，请稍后重试") from exc


@router.get("/site-snags/{wo_id}/attachments/{attachment_id}")
def site_snag_attachment(wo_id: int, attachment_id: str):
    """代取 Punchlist 照片；仅返回经 magic bytes 验证的图片，不透传上游会话。"""
    try:
        content, mime = snags.get_attachment(wo_id, attachment_id)
    except snags.SnagNotFoundError as exc:
        raise HTTPException(status_code=404, detail="附件不存在或不是可预览图片") from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[pm-analysis/site-snags/attachment] 读取失败: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="eFlow 附件读取失败，请稍后重试") from exc
    return Response(
        content=content, media_type=mime,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )
