# -*- coding: utf-8 -*-
"""Site PM Snag 定时同步：eFlow Punchlist → 本机 pm_site_snags。

- 增量：按上游 `lastModifiedTime` 水位取变化工单，只重取这些工单的明细；
- 全量对账：首次运行或距上次全量满 24 小时，扫描全部受关注状态的 Punchlist，
  列表里已消失的本地工单删除、修改时间变化的工单重取明细、其余只校验不重取；
- 失败安全：全量列表未取完不删任何数据；单条明细失败保留旧行且不把水位越过
  失败项，下一次自动重试，状态表记录失败数供页面告警。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from backend.database import SessionLocal
from backend.models.pm_snag import PmSiteSnag, PmSiteSnagSyncState
from backend.services.pm import pm_snag_service as svc
from backend.services.pm.pm_snag_normalize import (
    _positive_int, _row_from_detail, _text,
)

logger = logging.getLogger(__name__)

LIST_PATH = "/api/eflow-punchlist/v1/eflow-punchlist/base/list"
_LIST_PAGE_SIZE = 500
MAX_INCREMENTAL_ROWS = 5000
MAX_FULL_ROWS = 50000
FULL_RECONCILE_INTERVAL = timedelta(hours=24)
CLOCK_SKEW_MS = 60_000
_RUN_LOCK = threading.Lock()
_DETAIL_WORKERS = 4

_LIST_FIELDS = (
    "woId,woNum,parentWoNum,status,completionStatus,displayName,assetName,"
    "assetId,siteId,plannedStartTime,plannedEndTime,createTime,lastModifiedTime,"
    "candidateOperatorRealName,opName,contentName,creator,"
    "remark,processRemark,processResult,result,severity,contentId,"
    "contentName,contentTypeName,handlingResult,processImplementationResult,review"
)
_STATUS_FILTER = (
    '(status eq "WaitApprove" or status eq "WaitProcess" or status eq "WaitUpdate" '
    'or status eq "Closed")'
)


def _fetch_list_window(
    start_ms: int | None, end_ms: int | None, *,
    order: str, max_rows: int,
) -> tuple[list[dict], int, bool]:
    """按 lastModifiedTime 窗口分页读取上游列表；返回 (行, 上游total, 是否截断)。

    上游 total 只作元数据，缺省或低估都不提前停止；只有明确返回短页才认定取完。
    达到本次读取上限仍有下一页时显式返回截断标记，调用方决定如何处理。
    """
    rows: list[dict] = []
    total = 0
    offset = 0
    exhausted = False
    filter_expr = _STATUS_FILTER
    if start_ms is not None:
        filter_expr += f" and (lastModifiedTime ge {int(start_ms)})"
    if end_ms is not None:
        filter_expr += f" and (lastModifiedTime le {int(end_ms)})"
    while offset < max_rows:
        requested = min(_LIST_PAGE_SIZE, max_rows - offset)
        payload = {
            "field": _LIST_FIELDS, "start": offset, "length": requested, "order": order,
            "filter": filter_expr,
            "relationFilter": {"eflow_punchlist_punchlist_asset": ""},
            "customInfo": {"pageType": "allTicket"},
        }
        data = svc._post_json(LIST_PATH, payload)
        page = data.get("result")
        if not isinstance(page, list):
            raise svc.SnagUpstreamError("eFlow Punchlist 列表结构异常")
        total = max(total, _positive_int(data.get("total")))
        if not page:
            exhausted = True
            break
        rows.extend(item for item in page if isinstance(item, dict))
        offset += len(page)
        if len(page) < requested:
            exhausted = True
            break
    return rows, total, not exhausted


def _pmt_rows(raw_rows: list[dict]) -> list[dict]:
    """只保留父单为 PMT 的 Punchlist，并按 woId 去重（保持上游顺序）。"""
    out: list[dict] = []
    seen: set[int] = set()
    for raw in raw_rows:
        wo_id = _positive_int(raw.get("woId"))
        parent = _text(raw.get("parentWoNum"))
        if not wo_id or not parent.startswith("PMT") or wo_id in seen:
            continue
        seen.add(wo_id)
        out.append(raw)
    return out


def _modified_ms(raw: dict) -> int:
    return _positive_int(raw.get("lastModifiedTime"))


def _status_of(raw: dict) -> str | None:
    return _text(raw.get("status")) or None


def _unchanged(row: PmSiteSnag | None, raw: dict) -> bool:
    modified = _modified_ms(raw)
    return (
        row is not None and modified > 0
        and int(row.source_modified_ms or 0) == modified
        and (row.status or None) == _status_of(raw)
    )


def _model_values(raw: dict, detail: dict, index: dict, now: datetime) -> dict:
    row = _row_from_detail(detail, raw, index)
    wo_id = _positive_int(row.get("wo_id") or raw.get("woId"))
    if not wo_id:
        raise ValueError("Punchlist 工单缺少 woId")
    flow = detail.get("flow") if isinstance(detail.get("flow"), dict) else {}
    attachments = [dict(item) for item in detail.get("attachments", []) if isinstance(item, dict)]
    return {
        "wo_id": wo_id, "row_key": row["row_key"],
        "wo_num": row.get("wo_num"), "parent_wo_num": row.get("parent_wo_num"),
        "site_name": row.get("site_name"), "site_id": row.get("site_id"),
        "county": row.get("county"), "category": row.get("category"),
        "site_matched": bool(row.get("site_matched")),
        "created_ms": _positive_int(flow.get("createTime") or raw.get("createTime")),
        "source_modified_ms": _modified_ms(raw) or _positive_int(flow.get("lastModifiedTime")),
        "pm_date": row.get("pm_date"), "plan_date": row.get("plan_date"),
        "status": row.get("status"), "completion_status": row.get("completion_status"),
        "check_item_id": row.get("check_item_id"), "check_item": row.get("check_item"),
        "check_item_type": row.get("check_item_type"),
        "snag_description": row.get("snag_description"),
        "result": row.get("result"),
        "action_taken": row.get("action_taken"), "severity": row.get("severity"),
        "auditor": row.get("auditor"), "spare_needed": row.get("spare_needed"),
        "assigned_to_json": json.dumps(row.get("assigned_to") or [], ensure_ascii=False),
        "processed_by_json": json.dumps(row.get("processed_by") or [], ensure_ascii=False),
        "attachments_json": json.dumps(attachments, ensure_ascii=False),
        "synced_at": now,
    }


def _upsert(session, values: dict) -> None:
    row = session.get(PmSiteSnag, values["wo_id"])
    if row is None:
        row = PmSiteSnag(wo_id=values["wo_id"])
    for key, value in values.items():
        if key != "wo_id":
            setattr(row, key, value)
    session.add(row)


def _apply_rows(
    session, raw_rows: list[dict], existing: dict[int, PmSiteSnag],
    index: dict, now: datetime,
) -> tuple[int, int, list[int]]:
    """对变化的工单取明细并 upsert；返回 (成功变更数, 失败数, 失败项 modified 列表)。"""
    pending = [
        raw for raw in raw_rows
        if _positive_int(raw.get("woId")) and not _unchanged(
            existing.get(_positive_int(raw.get("woId"))), raw,
        )
    ]

    def fetch(raw: dict) -> tuple[dict, dict | None, Exception | None]:
        wo_id = _positive_int(raw.get("woId"))
        try:
            # 同步必须绕过明细缓存：列表已给出新水位，旧缓存会把旧内容
            # 标上新 source_modified_ms，之后被 _unchanged 永久跳过。
            return raw, _model_values(
                raw, svc._get_detail(wo_id, use_cache=False), index, now,
            ), None
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响其余工单
            return raw, None, exc

    changed = 0
    failed = 0
    failed_mods: list[int] = []
    if pending:
        with ThreadPoolExecutor(max_workers=min(_DETAIL_WORKERS, len(pending))) as pool:
            for raw, values, error in pool.map(fetch, pending):
                if error is not None or values is None:
                    failed += 1
                    failed_mods.append(_modified_ms(raw))
                    logger.warning(
                        "[pm-snag-sync] 工单 %s 明细读取失败: %s",
                        _positive_int(raw.get("woId")), type(error).__name__,
                    )
                    continue
                _upsert(session, values)
                changed += 1
                if changed % 200 == 0:
                    session.flush()
    return changed, failed, failed_mods


def _sync_full(session, state: PmSiteSnagSyncState, now: datetime, now_ms: int) -> dict:
    raw_rows, reported, truncated = _fetch_list_window(
        None, None, order="lastModifiedTime desc", max_rows=MAX_FULL_ROWS,
    )
    if truncated:
        raise RuntimeError(
            f"eFlow Punchlist 全量超过本次上限 {MAX_FULL_ROWS} 条，未改动本地数据"
        )
    current = _pmt_rows(raw_rows)
    existing = {int(row.wo_id): row for row in session.query(PmSiteSnag).all()}
    if existing and not current:
        # 上游全量列表异常为空（接口故障/异常短列表）时禁止把本地表删空。
        # 在取明细、删除、改状态之前直接抛错回滚：本地行与水位保持原样，
        # last_full_at 不推进，下一轮 auto 会继续按全量重试。
        raise RuntimeError(
            f"eFlow Punchlist 全量列表没有 PMT 工单（本地已有 {len(existing)} 行），"
            "拒绝删空本地数据，未改动本地数据"
        )
    index = svc._site_index()
    changed, failed, failed_mods = _apply_rows(session, current, existing, index, now)

    current_ids = {_positive_int(raw.get("woId")) for raw in current}
    deleted = 0
    for wo_id, row in existing.items():
        if wo_id not in current_ids:
            session.delete(row)
            deleted += 1

    mods = [_modified_ms(raw) for raw in current]
    prior_watermark = state.watermark_ms or 0
    if failed_mods:
        positive_failed = [m for m in failed_mods if m > 0]
        fallback = min(positive_failed) - 1 if positive_failed else prior_watermark
        # 全量水位不得低于既有水位：更早的失败项不能把增量窗口拉回一年前；
        # 它们靠下一轮全量重试（见下方 last_full_at 不推进）。
        watermark = max(prior_watermark, fallback)
    else:
        watermark = max([prior_watermark, *mods])
    state.watermark_ms = watermark
    state.last_synced_at = now
    if failed == 0:
        state.last_full_at = now
    # 有明细失败时不推进 last_full_at：下一轮 auto 仍按全量重试失败项，
    # 同时保留 last_failed_details 告警，避免把旧失败项永久留在本地。
    state.last_rows_total = len(current)
    state.last_failed_details = failed
    session.commit()
    return {
        "mode": "full", "source_rows": len(raw_rows), "reported_total": reported,
        "rows": len(current), "changed": changed, "deleted": deleted,
        "failed_details": failed, "watermark_ms": watermark,
    }


def _sync_incremental(session, state: PmSiteSnagSyncState, now: datetime, now_ms: int) -> dict:
    start_ms = int(state.watermark_ms or 0)
    raw_rows, reported, truncated = _fetch_list_window(
        start_ms, now_ms + CLOCK_SKEW_MS,
        order="lastModifiedTime asc", max_rows=MAX_INCREMENTAL_ROWS,
    )
    current = _pmt_rows(raw_rows)
    ids = [_positive_int(raw.get("woId")) for raw in current]
    existing = {
        int(row.wo_id): row for row in
        session.query(PmSiteSnag).filter(PmSiteSnag.wo_id.in_(ids)).all()
    } if ids else {}
    index = svc._site_index()
    changed, failed, failed_mods = _apply_rows(session, current, existing, index, now)

    mods = [_modified_ms(raw) for raw in raw_rows]
    max_seen = max(mods) if mods else 0
    if failed_mods:
        positive_failed = [m for m in failed_mods if m > 0]
        watermark = max(0, min(positive_failed) - 1) if positive_failed else start_ms
    else:
        watermark = max(start_ms, max_seen)
    state.watermark_ms = watermark
    state.last_synced_at = now
    session.flush()
    state.last_rows_total = session.query(PmSiteSnag).count()
    state.last_failed_details = failed
    session.commit()
    return {
        "mode": "incremental", "source_rows": len(raw_rows), "reported_total": reported,
        "rows": len(current), "changed": changed, "deleted": 0,
        "failed_details": failed, "watermark_ms": watermark, "truncated": truncated,
    }


def sync_site_snags(
    mode: str = "auto", *, now_ms: int | None = None, session=None,
) -> dict:
    """执行一次同步。mode: auto（按状态决定是否全量）/ full / incremental。"""
    mode = (mode or "auto").strip().lower()
    if mode not in ("auto", "full", "incremental"):
        raise ValueError("mode 必须是 auto / full / incremental")
    if session is None and not _RUN_LOCK.acquire(blocking=False):
        logger.info("[pm-snag-sync] 已有同步在运行，本次跳过")
        return {"skipped": True, "reason": "already_running"}
    own_session = session is None
    if own_session:
        session = SessionLocal()
    try:
        now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        now = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).replace(tzinfo=None)
        state = session.get(PmSiteSnagSyncState, 1)
        if state is None:
            state = PmSiteSnagSyncState(id=1)
            session.add(state)
            session.flush()
        full_due = (
            state.watermark_ms is None or state.last_full_at is None
            or now - state.last_full_at >= FULL_RECONCILE_INTERVAL
        )
        use_full = mode == "full" or (state.watermark_ms is None) or (
            mode == "auto" and full_due
        )
        result = (
            _sync_full(session, state, now, now_ms) if use_full
            else _sync_incremental(session, state, now, now_ms)
        )
        result["ok"] = True
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        if own_session:
            session.close()
            _RUN_LOCK.release()


def run_pm_site_snag_sync() -> dict:
    """任务执行入口：自动按水位增量，满 24 小时做一次全量对账。"""
    result = sync_site_snags("auto")
    logger.info("[pm-snag-sync] %s", result)
    return result
