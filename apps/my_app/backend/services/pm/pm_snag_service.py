# -*- coding: utf-8 -*-
"""站点 PM Snag Tracker：读取本地同步表，附件按需从 eFlow 代取。

数据口径：
- 本地 `pm_site_snags` 一张 Punchlist 工单一行，由 `pm_snag_sync` 定时增量同步；
  明细的多个 `relationEntities` 在同步时合并进同一行。
- 页面搜索、列过滤、分页、总数和全量导出都只读本机数据库，不再实时扫 eFlow。
- 照片字节仍在上游；后端只从本地行校验附件归属与 ftpPath，再下载并识别图片类型。
- 本地只存脱敏后的规范化字段，不存联系人、电话、审核备注或原始响应。
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.database import SessionLocal, get_raw_connection
from backend.models.pm_snag import PmSiteSnag, PmSiteSnagSyncState
from backend.services.eflow import eflow_api_client as eflow
from backend.services.pm import pm_caliber as cal
from backend.services.pm.pm_snag_normalize import (
    FILTER_FIELDS, _ATTACHMENT_ID, _image_mime, _matches_search, _positive_int,
    _is_system_principal, _range_ms, _search_row_from_stored, _text,
)

DETAIL_PATH = "/api/eflow-punchlist/v1/eflow-punchlist/base/detail"
ATTACHMENT_PATH = "/api/eflow-punchlist/v1/attachment/download/eflow-punchlist"
MAX_PAGE_SIZE = 50
STALE_AFTER = timedelta(hours=1)


class SnagUpstreamError(RuntimeError):
    """上游读取失败；消息不包含 Cookie、响应正文或人员联系方式。"""


class SnagNotFoundError(LookupError):
    """附件不属于本地已同步的 Punchlist 记录，或上游未返回图片。"""


class _TTLCache:
    def __init__(self, ttl: int, limit: int):
        self.ttl = ttl
        self.limit = limit
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Any):
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            if time.monotonic() - hit[0] >= self.ttl:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return hit[1]

    def put(self, key: Any, value: Any):
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.limit:
                self._data.popitem(last=False)

    def clear(self):
        with self._lock:
            self._data.clear()


_DETAIL_CACHE = _TTLCache(300, 512)
# 人员目录与明细缓存同寿命；clear_cache 一并失效，避免改名后仍回退旧工号。
_PERSON_CACHE = _TTLCache(300, 2)
_PERSON_CACHE_KEY = "person_directory"


def clear_cache():
    _DETAIL_CACHE.clear()
    _PERSON_CACHE.clear()


def _person_names() -> dict[str, str]:
    """读取本机人员目录（person.objectid → 姓名），兼容 PG / SQLite。"""
    cached = _PERSON_CACHE.get(_PERSON_CACHE_KEY)
    if cached is not None:
        return cached
    conn = get_raw_connection()
    try:
        rows = conn.cursor().execute("SELECT objectid, name FROM person").fetchall()
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    out: dict[str, str] = {}
    for ident, raw_name in rows:
        key, name = _text(ident), _text(raw_name)
        if (
            not key or not name or key.casefold() == name.casefold()
            or _is_system_principal(key) or _is_system_principal(name)
        ):
            continue
        out[key] = name
    _PERSON_CACHE.put(_PERSON_CACHE_KEY, out)
    return out


def _referer() -> str:
    return f"https://{eflow.HOST}:{eflow.PORT}/iui/punchlist-mgt/v1/"


def _post_raw(path: str, payload: Any, retry: int = 0):
    try:
        eflow.ensure_login()
        body = payload if isinstance(payload, (str, bytes)) else json.dumps(
            payload, ensure_ascii=False).encode("utf-8")
        status, headers, _raw_headers, raw_body = eflow._http_request(  # noqa: SLF001
            "POST", path, headers_extra=eflow._headers_extra(_referer()),  # noqa: SLF001
            body=body, max_retries=retry,
        )
    except Exception as exc:  # noqa: BLE001 - 统一去掉可能含凭据的底层异常文本
        raise SnagUpstreamError("eFlow Punchlist 请求失败") from exc
    parts = status.split()
    if len(parts) < 2 or not parts[1].startswith("2"):
        raise SnagUpstreamError("eFlow Punchlist 返回非成功状态")
    return headers, raw_body


def _post_json(path: str, payload: Any, retry: int = 0) -> dict:
    try:
        _headers, raw_body = _post_raw(path, payload, retry)
        result = json.loads(raw_body.decode("utf-8"))
    except SnagUpstreamError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SnagUpstreamError("eFlow Punchlist 返回格式异常") from exc
    if not isinstance(result, dict):
        raise SnagUpstreamError("eFlow Punchlist 返回格式异常")
    return result


def _pmts_for_plans(plans: list[str]) -> set[str]:
    """把 PM 页面的计划号筛选带到 Punchlist 的 parentWoNum；仅读本机 PM 表。"""
    values = list(dict.fromkeys(p for p in (_text(x) for x in plans) if p))[:30]
    if not values:
        return set()
    marks = ",".join("?" for _ in values)
    conn = get_raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"SELECT DISTINCT TRIM(COALESCE(pmt_no,'')) FROM {cal.TABLE} "
            f"WHERE TRIM(COALESCE({cal.PMP_COL},'')) IN ({marks})", values,
        )
        return {_text(row[0]) for row in cur.fetchall() if _text(row[0])}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _site_index() -> dict[str, set[tuple[str, str, str]]]:
    conn = get_raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT site_id, site_name, province_county, sitesubtype FROM eflow_site"
        )
        out: dict[str, set[tuple[str, str, str]]] = {}
        for sid, name, county, category in cur.fetchall():
            key = _text(sid)
            if key:
                out.setdefault(key, set()).add((
                    _text(name).casefold(), _text(county), _text(category),
                ))
        return out
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _get_detail(wo_id: int | str, *, use_cache: bool = True) -> dict:
    """同步任务使用的 Punchlist 明细读取（默认 5 分钟进程内缓存）。

    同步路径必须传 use_cache=False：上游列表的 lastModifiedTime 已前进时，
    旧缓存明细若被写上新水位，之后会被当成「未变化」永久跳过修正。
    绕缓存时既不读也不写，避免把旧响应重新塞回缓存。
    """
    from backend.services.pm.pm_snag_normalize import _sanitize_detail

    key = str(wo_id)
    cached = _DETAIL_CACHE.get(key) if use_cache else None
    if cached is not None:
        return cached
    if not key.isdigit():
        raise SnagNotFoundError("无效的 Punchlist 工单")
    raw = _post_json(f"{DETAIL_PATH}?woId={key}", "")
    try:
        try:
            person_names = _person_names()
        except Exception:  # noqa: BLE001 - 人员目录不可用时仍返回上游可读字段
            person_names = {}
        detail = _sanitize_detail(raw, person_names)
    except ValueError as exc:
        raise SnagUpstreamError("eFlow Punchlist 明细结构异常") from exc
    if use_cache:
        _DETAIL_CACHE.put(key, detail)
    return detail


def _json_list(value: str | None) -> list:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def _stored_to_dict(row: PmSiteSnag) -> dict:
    """ORM 行 → 内部字典；附件保留 `_ftp_path`，只在 API 输出时剥离。"""
    return {
        "row_key": row.row_key, "wo_id": int(row.wo_id), "wo_num": row.wo_num or "",
        "parent_wo_num": row.parent_wo_num or "",
        "site_name": row.site_name, "site_id": row.site_id,
        "county": row.county, "category": row.category,
        "site_matched": bool(row.site_matched),
        "pm_date": row.pm_date, "plan_date": row.plan_date,
        "status": row.status, "completion_status": row.completion_status,
        "check_item_id": row.check_item_id, "check_item": row.check_item,
        "check_item_type": row.check_item_type, "snag_description": row.snag_description,
        "result": row.result,
        "action_taken": row.action_taken, "severity": row.severity,
        "auditor": row.auditor, "spare_needed": row.spare_needed,
        "assigned_to": [str(x) for x in _json_list(row.assigned_to_json)],
        "processed_by": [str(x) for x in _json_list(row.processed_by_json)],
        "attachments": _json_list(row.attachments_json),
        "created_ms": row.created_ms, "source_modified_ms": row.source_modified_ms,
    }


def _public_row(row: dict) -> dict:
    """API/导出输出前去掉服务端内部字段（附件 `_ftp_path`、同步时间戳）。"""
    out = dict(row)
    out.pop("created_ms", None)
    out.pop("source_modified_ms", None)
    out["attachments"] = [
        {k: v for k, v in att.items() if not str(k).startswith("_")}
        for att in row.get("attachments", []) if isinstance(att, dict)
    ]
    return out


def _sync_warnings(state: PmSiteSnagSyncState | None) -> list[str]:
    if state is None or state.last_synced_at is None:
        return ["snag_sync_not_ready"]
    warnings: list[str] = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if now - state.last_synced_at > STALE_AFTER:
        warnings.append("snag_sync_stale")
    if int(state.last_failed_details or 0) > 0:
        warnings.append("snag_detail_failed")
    return warnings


def _query_site_snags(
    start: str, end: str, page: int = 1, page_size: int = 20,
    plans: list[str] | None = None, q: str = "", filters: dict[str, str] | None = None,
    *, include_all: bool = False, session=None,
) -> dict:
    start_ms, end_ms, start_day, end_day = _range_ms(start, end)
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), MAX_PAGE_SIZE))
    active_filters = {
        key: _text(value).strip() for key, value in (filters or {}).items()
        if _text(value).strip()
    }
    unknown = sorted(set(active_filters) - set(FILTER_FIELDS))
    if unknown:
        raise ValueError(f"不支持的列过滤字段：{', '.join(unknown)}")

    own_session = session is None
    if own_session:
        session = SessionLocal()
    try:
        state = session.get(PmSiteSnagSyncState, 1)
        warnings = _sync_warnings(state)
        rows = (
            session.query(PmSiteSnag)
            .filter(PmSiteSnag.created_ms >= start_ms, PmSiteSnag.created_ms <= end_ms)
        )
        plan_values = [p for p in (plans or []) if _text(p)]
        if plan_values:
            pmts = _pmts_for_plans(plan_values)
            if not pmts:
                rows = rows.filter(False)
            else:
                rows = rows.filter(PmSiteSnag.parent_wo_num.in_(pmts))
        stored = [
            _stored_to_dict(row) for row in
            rows.order_by(PmSiteSnag.created_ms.desc(), PmSiteSnag.wo_id.desc()).all()
        ]
        base_total = len(stored)
        matched: list[dict] = []
        for row in stored:
            if active_filters or q.strip():
                if not _matches_search(_search_row_from_stored(row), q, active_filters):
                    continue
            matched.append(row)
        total = len(matched)
        begin = 0 if include_all else (page - 1) * page_size
        chosen = matched if include_all else matched[begin:begin + page_size]
        public_rows = []
        for index, row in enumerate(chosen):
            out = _public_row(row)
            out["serial"] = begin + index + 1
            public_rows.append(out)
        return {
            "meta": {
                "start": start_day, "end": end_day, "page": page, "page_size": page_size,
                "source_rows": base_total, "matched_rows": total,
                "warnings": warnings,
                "failed_details": int(state.last_failed_details or 0) if state else 0,
                "time_field": "createTime", "list_source": "local_pg",
                "last_synced_at": (
                    state.last_synced_at.strftime("%Y-%m-%d %H:%M:%S")
                    if state and state.last_synced_at else None
                ),
            },
            "total": total, "rows": public_rows,
        }
    finally:
        if own_session:
            session.close()


def list_site_snags(
    start: str = "", end: str = "", page: int = 1, page_size: int = 20,
    plans: list[str] | None = None, q: str = "", filters: dict[str, str] | None = None,
    *, session=None,
) -> dict:
    """返回本地同步表中当前页的 Snag 行；搜索/过滤在分页前对完整结果集执行。"""
    return _query_site_snags(
        start, end, page, page_size, plans, q, filters,
        include_all=False, session=session,
    )


def list_all_site_snags(
    start: str = "", end: str = "", plans: list[str] | None = None,
    q: str = "", filters: dict[str, str] | None = None, *, session=None,
) -> dict:
    """全量导出口径：同日期/计划/搜索/列过滤条件，但不分页、不丢任何命中行。"""
    return _query_site_snags(
        start, end, 1, MAX_PAGE_SIZE, plans, q, filters,
        include_all=True, session=session,
    )


def _find_stored_attachment(wo_id: int, attachment_id: str) -> dict | None:
    session = SessionLocal()
    try:
        row = session.get(PmSiteSnag, int(wo_id))
        if row is None:
            return None
        for att in _stored_to_dict(row)["attachments"]:
            if isinstance(att, dict) and _text(att.get("id")) == attachment_id:
                return att
        return None
    finally:
        session.close()


def get_attachment(wo_id: int, attachment_id: str) -> tuple[bytes, str]:
    """按本地已核验的附件元数据代取照片；仍只接受受支持的图片字节目录。"""
    if not _ATTACHMENT_ID.fullmatch(attachment_id):
        raise SnagNotFoundError("无效的附件 ID")
    att = _find_stored_attachment(wo_id, attachment_id)
    if att is None:
        raise SnagNotFoundError("附件不属于该 Punchlist")
    path = _text(att.get("_ftp_path"))
    if not path.startswith("/attachment/") or ".." in path or any(c in path for c in "\r\n"):
        raise SnagNotFoundError("附件路径无效")
    payload = {
        "id": attachment_id, "tableType": "eflow-punchlist",
        "ftpFilePath": path, "fileName": att.get("name") or attachment_id,
    }
    _headers, raw_body = _post_raw(ATTACHMENT_PATH, payload)
    mime = _image_mime(raw_body)
    if not mime:
        raise SnagNotFoundError("上游附件不是受支持的图片")
    return raw_body, mime
