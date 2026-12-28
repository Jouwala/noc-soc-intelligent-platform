# -*- coding: utf-8 -*-
"""Punchlist 明细 → 站点 Snag 行的纯映射（不访问网络或数据库）。

只搬运源字段；审核人、备件字段当前 eFlow 不提供，保留 None。原始响应中的
联系人、电话、候选人联系方式和审核备注不进入规范化结果，避免透传到浏览器。
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from backend.services.pm import pm_caliber as cal

_ATTACHMENT_ID = re.compile(r"^[A-Za-z0-9_-]{8,100}$")
# 列表扩展字段可支撑的列过滤键；只接受这些规范化后的视图字段，不暴露原始响应。
FILTER_FIELDS = (
    "site_name", "county", "site_id", "category", "pm_date",
    "snag_description", "result", "status", "plan_date", "work_order",
)

# Punchlist relation 的 result 原始编码 → 展示文本。保留原始编码，未知编码原样显示，
# 避免把上游新增枚举猜错；processResult 是整改后的另一字段，不能冒充初始 Result。
_RESULT_LABELS = {"1": "Pass", "2": "Fail"}


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _positive_int(value: Any) -> int:
    try:
        number = int(float(value))
        return number if number > 0 else 0
    except (TypeError, ValueError):
        return 0


def _date_from_ms(value: Any) -> str | None:
    ms = _positive_int(value)
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _range_ms(start: str, end: str) -> tuple[int, int, str, str]:
    """沿用 PM 页面的 YYYY-MM-DD 闭区间，转成 Punchlist 的毫秒时间戳。"""
    start_ts, end_ts = cal.normalize_window(start, end)
    fmt = "%Y-%m-%d %H:%M:%S"
    start_dt = datetime.strptime(start_ts, fmt).replace(tzinfo=timezone.utc)
    end_dt = datetime.strptime(end_ts, fmt).replace(tzinfo=timezone.utc)
    return (
        int(start_dt.timestamp() * 1000),
        int(end_dt.timestamp() * 1000) + 999,
        start_ts[:10], end_ts[:10],
    )


def _candidate_list(raw: Any) -> list[dict]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return [x for x in parsed if isinstance(x, dict)] if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _split_display(value: Any) -> list[str]:
    """仅保留指派对象的技术标识，去掉人员电话等无关敏感字段。"""
    out: list[str] = []
    for token in _text(value).split(","):
        name = token.strip()
        if name[:2] in ("P:", "G:"):
            name = name[2:].strip()
        if name and name not in out:
            out.append(name)
    return out[:12]


_SYSTEM_PRINCIPALS = ("admin", "auto_robot")


def _is_system_principal(value: Any) -> bool:
    """系统账号不是人员，不能进入指派/处理人列。"""
    return _text(value).casefold() in _SYSTEM_PRINCIPALS


def _directory_names(names_by_id: Any) -> dict[str, str]:
    """过滤人员目录：只认工号到真实姓名的映射，不把占位名当姓名。"""
    if not isinstance(names_by_id, dict):
        return {}
    out: dict[str, str] = {}
    for ident, raw_name in names_by_id.items():
        key, name = _text(ident), _text(raw_name)
        if (
            not key or not name or key.casefold() == name.casefold()
            or _is_system_principal(key) or _is_system_principal(name)
        ):
            continue
        out[key] = name
    return out


def _handlers(
    ops: list[Any], flow: dict, fallback: dict, person_names: Any = None,
) -> tuple[list[str], list[str], str | None]:
    """还原候选工程师和实际处理人。

    优先使用同一响应 `candidateOperator` 中的真实姓名；该字段常把 `name`
    回填成工号（实测 Process 节点如此），且实际处理人可能不在其他节点的
    候选人名单里，因此再合并本机 `person` 人员目录（`objectid` → `name`）
    兜底。目录与候选名单都没有可用姓名时才保留原始对象标识。
    """
    names_by_id = _directory_names(person_names)
    assigned: list[str] = []

    def add_assigned(value: str) -> None:
        if not value or _is_system_principal(value) or value in assigned:
            return
        assigned.append(value)

    for op in ops:
        if not isinstance(op, dict):
            continue
        for candidate in _candidate_list(op.get("candidateOperator")):
            cid, name = _text(candidate.get("id")), _text(candidate.get("name"))
            kind = _text(candidate.get("type")).lower()
            if (
                not cid or kind not in ("", "person")
                or _is_system_principal(cid)
            ):
                continue
            display = ""
            if name and name.casefold() != cid.casefold() and not _is_system_principal(name):
                display = name
            if not display:
                display = names_by_id.get(cid, "")
            if not display:
                continue
            names_by_id.setdefault(cid, display)
            add_assigned(display)
    if not assigned:
        for token in _split_display(
            flow.get("candidateOperatorRealName") or fallback.get("candidateOperatorRealName")
        ):
            add_assigned(names_by_id.get(token, token))
    processed: list[str] = []
    notes: list[str] = []
    for op in ops:
        if not isinstance(op, dict) or _text(op.get("opName")) == "Create":
            continue
        if _text(op.get("remark")) and op["remark"] not in notes:
            notes.append(_text(op["remark"]))
        operator = _text(op.get("operator"))
        if operator and not _is_system_principal(operator):
            display = names_by_id.get(operator, operator)
            if display not in processed:
                processed.append(display)
    return assigned[:12], processed[:12], (notes[0] if notes else None)


def _attachments(raw: Any) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        aid = _text(item.get("id"))
        path = _text(item.get("ftpPath"))
        if not _ATTACHMENT_ID.fullmatch(aid):
            continue
        # 代理只允许取上游附件目录，绝不把浏览器参数拼进上游 URL。
        if not path.startswith("/attachment/") or ".." in path or any(c in path for c in "\r\n"):
            continue
        raw_kind = _text(item.get("type") or item.get("pmTaskType")).lower()
        kind = "before" if raw_kind.startswith("before") else (
            "after" if raw_kind.startswith("after") else raw_kind or "other"
        )
        out.append({
            "id": aid, "kind": kind, "name": _text(item.get("name")) or None,
            "size": _positive_int(item.get("fileSize")) or None,
            "_ftp_path": path,
        })
    return out


def _sanitize_detail(raw: dict, person_names: Any = None) -> dict:
    raw_flow = raw.get("flowEntity")
    if not isinstance(raw_flow, dict):
        raise ValueError("eFlow Punchlist 明细结构异常")
    asset = raw.get("assetEntity") if isinstance(raw.get("assetEntity"), dict) else {}
    ops = raw.get("opEntities") if isinstance(raw.get("opEntities"), list) else []
    flow_keys = (
        "woId", "woNum", "parentWoNum", "status", "completionStatus", "displayName",
        "createTime", "plannedStartTime", "plannedEndTime", "lastModifiedTime",
        "handlingResult", "processImplementationResult", "resloveType", "severity",
        "candidateOperatorRealName", "opName", "siteId", "assetName", "creator",
        "contentName", "ticketType",
    )
    flow = {k: raw_flow.get(k) for k in flow_keys if raw_flow.get(k) is not None}
    asset_keys = ("assetId", "siteId", "assetName", "assetClass", "regionId", "circle")
    asset = {k: asset.get(k) for k in asset_keys if asset.get(k) not in (None, "")}
    assigned, processed, action_note = _handlers(ops, raw_flow, asset, person_names)
    relation_keys = (
        "id", "contentId", "itemNo", "contentName", "contentTypeName", "remark",
        "processRemark", "status", "result", "processResult", "severity", "review",
    )
    relations = [
        {k: source.get(k) for k in relation_keys if source.get(k) is not None}
        for source in (raw.get("relationEntities") or []) if isinstance(source, dict)
    ]
    return {
        "flow": flow, "asset": asset, "relations": relations,
        "attachments": _attachments(raw.get("attachmentEntities")),
        "assigned_to": assigned, "processed_by": processed, "action_note": action_note,
    }


def _site_for(asset_id: str, site_name: str, index: dict) -> tuple[str | None, str | None, bool]:
    hits = index.get(asset_id) or set()
    # 只在 ID 唯一且站名同时匹配时使用站点主数据，避免串县。
    matched = [h for h in hits if h[0] == site_name.casefold()]
    if len(matched) == 1:
        return matched[0][1] or None, matched[0][2] or None, True
    return None, None, False


def _first_text(*values: Any) -> str | None:
    for value in values:
        text = _text(value)
        if text:
            return text
    return None


def _result_text(value: Any) -> str | None:
    raw = _text(value)
    if not raw:
        return None
    label = _RESULT_LABELS.get(raw)
    return f"{label} ({raw})" if label else raw


def _normalize_remark(value: Any) -> str | None:
    """把自由填写的 Snag 备注规整成统一的一句话。

    - 连续空白/换行折叠为单个空格，去首尾空白；
    - 去掉开头的项目符号/数字编号（项目符号必须后跟空白）；
      数值开头的备注保持原样：-48V / 3.5kW / 48.2V 不能被当成列表符号改写；
    - 首字母大写（保留 FCE/RRU 等原有大写缩写，不整体小写）；
    - 去掉结尾重复标点，统一以一个英文句号结束。
    """
    text = re.sub(r"\s+", " ", _text(value)).strip()
    # 项目符号必须后跟空白（避免 -48V → 48V）；
    # 数字编号后若紧跟数字是数值（3.5kW / 48.2V），不能把前缀当编号剥掉。
    text = re.sub(r"^(?:[-*•·]\s+|\d+[.)、](?!\d)\s*)", "", text).strip()
    if not text:
        return None
    if text[0].isalpha():
        text = text[0].upper() + text[1:]
    text = re.sub(r"[.!?。！？,;:，；：\s]+$", "", text)
    return f"{text}." if text else None


def _relation_description(relation: dict) -> str | None:
    """单个检查项统一成 `检查项ID · 检查项名称: 规整后的问题描述`。"""
    item_id = _text(relation.get("contentId"))
    item_name = re.sub(r"\s+", " ", _text(relation.get("contentName"))).strip()
    label = " · ".join(part for part in (item_id, item_name) if part)
    remark = _normalize_remark(relation.get("remark"))
    if label and remark:
        return f"{label}: {remark}"
    return label or remark


def _row_from_detail(detail: dict, fallback: dict, index: dict) -> dict:
    """一张 Punchlist 工单对应一行；多个检查项合并到同一 Snag 单元格。"""
    flow, asset = detail["flow"], detail["asset"]
    wo_id = _positive_int(flow.get("woId") or fallback.get("woId"))
    site_name = _text(asset.get("assetName") or flow.get("assetName") or fallback.get("assetName"))
    asset_id = _text(asset.get("siteId") or flow.get("siteId") or fallback.get("siteId") or asset.get("assetId") or fallback.get("assetId"))
    county, category, matched = _site_for(asset_id, site_name, index)
    public_atts = [{k: v for k, v in a.items() if not k.startswith("_")} for a in detail["attachments"]]
    common = {
        "wo_id": wo_id, "wo_num": _text(flow.get("woNum") or fallback.get("woNum")),
        "parent_wo_num": _text(flow.get("parentWoNum") or fallback.get("parentWoNum")),
        "site_name": site_name or None, "site_id": asset_id or None,
        "county": county, "category": category, "site_matched": matched,
        "pm_date": _date_from_ms(flow.get("createTime") or fallback.get("createTime")),
        "plan_date": _date_from_ms(flow.get("plannedStartTime") or fallback.get("plannedStartTime")),
        "status": _text(flow.get("status") or fallback.get("status")) or None,
        "completion_status": _text(flow.get("completionStatus")) or None,
        "assigned_to": detail["assigned_to"], "processed_by": detail["processed_by"],
        "attachments": public_atts,
    }
    relations = detail["relations"] or [{}]

    def joined(key: str, sep: str = "\n") -> str | None:
        values: list[str] = []
        for relation in relations:
            value = _text(relation.get(key))
            if value and value not in values:
                values.append(value)
        return sep.join(values) or None

    descriptions: list[str] = []
    results: list[str] = []
    for relation in relations:
        line = _relation_description(relation)
        if line and line not in descriptions:
            descriptions.append(line)
        result = _result_text(relation.get("result"))
        if result and result not in results:
            results.append(result)

    return {
        **common, "row_key": f"{wo_id}:punchlist",
        "check_item_id": joined("contentId", ", "),
        "check_item": joined("contentName", "; "),
        "check_item_type": joined("contentTypeName", "; "),
        "snag_description": "\n".join(descriptions) or None,
        "result": ", ".join(results) or None,
        "action_taken": _first_text(
            joined("processRemark", "; "), flow.get("handlingResult"),
            flow.get("processImplementationResult"), detail.get("action_note"),
        ),
        "severity": joined("severity", ", ") or _text(flow.get("severity")) or None,
        # 以下字段当前 Punchlist 响应没有对应值，明确留空而不造数。
        "auditor": None, "spare_needed": None,
    }


def _fold_search(value: Any) -> str:
    """模糊匹配口径：NFKD + 去组合重音 + casefold，保留中文和数字。"""
    text = unicodedata.normalize("NFKD", _text(value)).casefold()
    folded = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(folded.split())


def _search_row(raw: dict, index: dict) -> dict:
    """从 eFlow 列表的扩展字段构造搜索/列过滤索引，不额外逐单请求明细。

    列表只提供安全的单行投影；最终页面仍以明细规范化结果为准。索引只覆盖
    列表能可靠给出的主列，不把需要明细才能确认的实际处理人、照片或操作备注
    混入列过滤，避免过滤结果与页面显示不一致。
    """
    site_name = _text(raw.get("assetName"))
    site_id = _text(raw.get("assetId") or raw.get("siteId"))
    county, category, _matched = _site_for(site_id, site_name, index)
    remark = _text(raw.get("remark"))
    item_id = _text(raw.get("contentId"))
    item_name = _text(raw.get("contentName"))
    check_item = " · ".join(part for part in (item_id, item_name) if part)
    snag_description = "\n".join(part for part in (remark, check_item) if part)
    row = {
        "site_name": site_name or None,
        "county": county,
        "site_id": site_id or None,
        "category": category,
        "pm_date": _date_from_ms(raw.get("createTime")),
        "snag_description": _relation_description({
            "contentId": item_id, "contentName": item_name, "remark": remark,
        }) or snag_description or None,
        "result": _result_text(raw.get("result")),
        "action_taken": _first_text(
            raw.get("processRemark"), raw.get("handlingResult"),
            raw.get("processImplementationResult"),
        ),
        "status": _text(raw.get("status")) or None,
        "plan_date": _date_from_ms(raw.get("plannedStartTime")),
        "work_order": " ".join(
            part for part in (_text(raw.get("woNum")), _text(raw.get("parentWoNum"))) if part
        ) or None,
    }
    row["_search_text"] = _fold_search(" ".join(_text(row.get(key)) for key in (
        *FILTER_FIELDS, "action_taken",
    )))
    return row


def _search_row_from_stored(row: dict) -> dict:
    """用本地已规范化的 Snag 行构造与页面显示一致的检索索引。

    页面把检查项名称与 ID 显示在 Snag 描述下方，因此检索索引把它们并入
    snag_description；其余字段与导出/列过滤的列键保持一一对应。
    """
    check_item = " · ".join(
        part for part in (_text(row.get("check_item_id")), _text(row.get("check_item"))) if part
    )
    out = {
        "site_name": row.get("site_name"),
        "county": row.get("county"),
        "site_id": row.get("site_id"),
        "category": row.get("category"),
        "pm_date": row.get("pm_date"),
        "snag_description": "\n".join(
            part for part in (_text(row.get("snag_description")), check_item) if part
        ) or None,
        "result": row.get("result"),
        "action_taken": row.get("action_taken"),
        "status": row.get("status"),
        "plan_date": row.get("plan_date"),
        "work_order": " ".join(
            part for part in (_text(row.get("wo_num")), _text(row.get("parent_wo_num"))) if part
        ) or None,
    }
    out["_search_text"] = _fold_search(" ".join(_text(out.get(key)) for key in (
        *FILTER_FIELDS, "action_taken",
    )))
    return out


def _matches_search(row: dict, query: str, filters: dict[str, str] | None = None) -> bool:
    """全局模糊搜索按空白拆词（所有词都命中）；列过滤逐列做包含匹配。"""
    tokens = _fold_search(query).split()
    haystack = row.get("_search_text") or ""
    if any(token not in haystack for token in tokens):
        return False
    for key, value in (filters or {}).items():
        if key not in FILTER_FIELDS:
            raise ValueError(f"不支持的列过滤字段：{key}")
        needle = _fold_search(value)
        if needle and needle not in _fold_search(row.get(key)):
            return False
    return True


def _image_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None
