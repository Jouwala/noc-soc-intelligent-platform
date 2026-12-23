# -*- coding: utf-8 -*-
"""站点 PM Snag Tracker：只读读取 eFlow Punchlist 的检查问题与附件。

数据口径：
- 列表：Punchlist `base/list`，按创建时间窗口筛选，只保留父单为 PMT 的记录。
- 问题：逐条读取 `base/detail`，每个 `relationEntities` 是一行检查项；
  其 `remark` 才是 Snag 描述，`processRemark` 等仅在有值时作为整改备注。
- 照片：`attachmentEntities` 只暴露元数据；字节由后端按已核验的附件 ID
  代取，不把 eFlow Cookie、联系人电话或原始响应透传给浏览器。

eFlow 的 Punchlist 接口没有备件字段；审计人、实际整改动作也不是所有记录
都有。没有值的字段返回 None，由前端显示 “—”，不从工单状态反推。
这里不写上游、不建库表；仅做短期内存缓存，避免翻页时重复读取。
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from backend.database import get_raw_connection
from backend.services.eflow import eflow_api_client as eflow
from backend.services.pm import pm_caliber as cal
from backend.services.pm.pm_snag_normalize import (
    FILTER_FIELDS, _ATTACHMENT_ID, _image_mime, _matches_search, _positive_int,
    _is_system_principal, _range_ms, _row_from_detail, _sanitize_detail,
    _search_row, _text,
)

LIST_PATH = "/api/eflow-punchlist/v1/eflow-punchlist/base/list"
DETAIL_PATH = "/api/eflow-punchlist/v1/eflow-punchlist/base/detail"
ATTACHMENT_PATH = "/api/eflow-punchlist/v1/attachment/download/eflow-punchlist"
MAX_PAGE_SIZE = 50
MAX_LIST_ROWS = 5000
_LIST_PAGE_SIZE = 500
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


class SnagUpstreamError(RuntimeError):
    """上游读取失败；消息不包含 Cookie、响应正文或人员联系方式。"""


class SnagNotFoundError(LookupError):
    """附件不属于已核验的 Punchlist 记录，或上游未返回图片。"""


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


_LIST_CACHE = _TTLCache(30, 12)
_DETAIL_CACHE = _TTLCache(300, 512)
# 人员目录与明细缓存同寿命；clear_cache 一并失效，避免改名后仍回退旧工号。
_PERSON_CACHE = _TTLCache(300, 2)
_PERSON_CACHE_KEY = "person_directory"


def clear_cache():
    _LIST_CACHE.clear()
    _DETAIL_CACHE.clear()
    _PERSON_CACHE.clear()


def _person_names() -> dict[str, str]:
    """读取本机人员目录（person.objectid → 姓名），兼容 PG / SQLite。

    目录可能尚未同步或暂不可用：查询失败由调用方降级处理，不阻断 Snag 列表。
    `name` 与 `objectid` 相同的占位行不是真实姓名，不进入目录。
    """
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


def _get_list(start_ms: int, end_ms: int) -> tuple[list[dict], int, bool]:
    cache_key = (start_ms, end_ms)
    cached = _LIST_CACHE.get(cache_key)
    if cached is not None:
        return cached
    rows: list[dict] = []
    seen: set[str] = set()
    total = 0
    offset = 0
    exhausted = False
    while offset < MAX_LIST_ROWS:
        requested = min(_LIST_PAGE_SIZE, MAX_LIST_ROWS - offset)
        payload = {
            "field": _LIST_FIELDS, "start": offset,
            "length": requested,
            "order": "createTime desc",
            "filter": (
                f"{_STATUS_FILTER} and (createTime ge {start_ms}) "
                f"and (createTime le {end_ms})"
            ),
            "relationFilter": {"eflow_punchlist_punchlist_asset": ""},
            "customInfo": {"pageType": "allTicket"},
        }
        data = _post_json(LIST_PATH, payload)
        page = data.get("result")
        if not isinstance(page, list):
            raise SnagUpstreamError("eFlow Punchlist 列表结构异常")
        # total 只作元数据；缺省或低估它都不能作为提前停止的依据。
        total = max(total, _positive_int(data.get("total")))
        if not page:
            exhausted = True
            break
        for item in page:
            if not isinstance(item, dict):
                continue
            wo_id = _text(item.get("woId"))
            parent = _text(item.get("parentWoNum"))
            if not wo_id or not parent.startswith("PMT") or wo_id in seen:
                continue
            seen.add(wo_id)
            rows.append(item)
        offset += len(page)
        # 只有上游明确返回不足一页时才确认取完；到硬上限仍有下一页则显式截断。
        if len(page) < requested:
            exhausted = True
            break
    truncated = not exhausted
    value = (rows, total, truncated)
    _LIST_CACHE.put(cache_key, value)
    return value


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


def _get_detail(wo_id: int | str) -> dict:
    key = str(wo_id)
    cached = _DETAIL_CACHE.get(key)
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
    _DETAIL_CACHE.put(key, detail)
    return detail


def list_site_snags(
    start: str = "", end: str = "", page: int = 1, page_size: int = 20,
    plans: list[str] | None = None, q: str = "", filters: dict[str, str] | None = None,
) -> dict:
    """返回当前页的 Snag 行；模糊搜索/列过滤先用列表字段筛全量，再取该页明细。"""
    start_ms, end_ms, start_day, end_day = _range_ms(start, end)
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), MAX_PAGE_SIZE))
    list_rows, _reported_total, truncated = _get_list(start_ms, end_ms)
    warnings: list[str] = []
    if truncated:
        warnings.append("snag_list_truncated")
    plan_values = [p for p in (plans or []) if _text(p)]
    if plan_values:
        pmts = _pmts_for_plans(plan_values)
        list_rows = [row for row in list_rows if _text(row.get("parentWoNum")) in pmts]
    base_total = len(list_rows)
    active_filters = {
        key: _text(value).strip() for key, value in (filters or {}).items()
        if _text(value).strip()
    }
    unknown = sorted(set(active_filters) - set(FILTER_FIELDS))
    if unknown:
        raise ValueError(f"不支持的列过滤字段：{', '.join(unknown)}")
    # 在取当前页明细之前完成筛选，保证 total、页码、序号与全量命中一致。
    try:
        index = _site_index()
    except Exception:  # noqa: BLE001 - 站点目录不可用时仍展示上游 Snag
        index = {}
        warnings.append("snag_site_reference_unavailable")
    if q.strip() or active_filters:
        matched = [
            raw for raw in list_rows
            if _matches_search(_search_row(raw, index), q, active_filters)
        ]
    else:
        matched = list_rows
    total = len(matched)
    begin = (page - 1) * page_size
    chosen = matched[begin:begin + page_size]
    rows: list[dict] = []
    failed = 0
    if chosen:
        def one(row: dict):
            try:
                detail = _get_detail(row.get("woId"))
                return _row_from_detail(detail, row, index)
            except Exception:  # noqa: BLE001 - 单条失败不拖垮整页
                return None
        with ThreadPoolExecutor(max_workers=min(4, len(chosen))) as pool:
            for pos, part in enumerate(pool.map(one, chosen)):
                if part is None:
                    failed += 1
                else:
                    rows.append({**part, "serial": begin + pos + 1})
    if failed:
        warnings.append("snag_detail_failed")
    return {
        "meta": {
            "start": start_day, "end": end_day, "page": page, "page_size": page_size,
            "source_rows": base_total, "matched_rows": total,
            "warnings": warnings, "failed_details": failed,
            "time_field": "createTime", "list_source": "punchlist",
        },
        "total": total, "rows": rows,
    }


def get_attachment(wo_id: int, attachment_id: str) -> tuple[bytes, str]:
    """按已核验的附件元数据代取照片；只返回允许的图片类型。"""
    if not _ATTACHMENT_ID.fullmatch(attachment_id):
        raise SnagNotFoundError("无效的附件 ID")
    detail = _get_detail(wo_id)
    att = next((a for a in detail["attachments"] if a["id"] == attachment_id), None)
    if att is None:
        raise SnagNotFoundError("附件不属于该 Punchlist")
    payload = {
        "id": attachment_id, "tableType": "eflow-punchlist",
        "ftpFilePath": att["_ftp_path"], "fileName": att.get("name") or attachment_id,
    }
    _headers, raw_body = _post_raw(ATTACHMENT_PATH, payload)
    mime = _image_mime(raw_body)
    if not mime:
        raise SnagNotFoundError("上游附件不是受支持的图片")
    return raw_body, mime
