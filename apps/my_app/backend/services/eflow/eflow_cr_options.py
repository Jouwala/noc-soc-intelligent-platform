# -*- coding: utf-8 -*-
"""eFlow CR 类别字典：把上游选项编码翻成页面显示名。

背景（2026-12-15/16）：
    CR 直查接口 `base/list` 的 changeCategory / subCategory 返回的是选项 `_id`
    （如 1022006 / 1022604），不是旧异步导出里的显示名（RAN / ZTE_BTS）。
    同步此前只转换了 status，这两个字段原样入库，导致 CR 变更分析页面、
    导出和筛选都显示数字编码。

字典来源（2026-12-16 实测）：
    eFlow 场景配置 `/api/eflow-asset/v1/scene/ui/conf` 里
    `eflow-cr-List.columns[].modelName` 声明：
      changeCategory -> ChangeCategory
      subCategory    -> ChangeSubCategory
    对应 CMDB 选项接口：
      POST /api/eflow-asset/v1/cmdb/data/search/ChangeCategory
      POST /api/eflow-asset/v1/cmdb/data/search/ChangeSubCategory
    返回 [{"_id": "1022006", "Name": "RAN"}, ...]（共 8 + 57 项）。

策略：
    - 每次同步优先拉上游完整字典，新增选项无需再改代码；
    - 拉取失败回退内置快照（同样来自上游），避免一次网络抖动又把编码写进库；
    - 未知数字编码保留原值并只告警一次，不猜、不伪造名称；
    - 已经是显示名的旧导出值原样保留（仅清理首尾/连续空白）。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from backend.services.eflow.eflow_api_client import _headers_extra, _http_request

logger = logging.getLogger(__name__)

#: API 字段 → eFlow CMDB 选项模型名
CR_OPTION_MODELS = {
    "changeCategory": "ChangeCategory",
    "subCategory": "ChangeSubCategory",
}

#: 上游 ChangeCategory 字典快照（2026-12-16 取数并规范化显示空白）
CR_CATEGORY_FALLBACK = {
    "1022001": "VAS/OCS",
    "1022002": "CS Core",
    "1022003": "PS Core",
    "1022004": "IP-DWDM Network",
    "1022005": "MW",
    "1022006": "RAN",
    "1022007": "ZTE Energy",
    "1022008": "other",
}

#: 上游 ChangeSubCategory 字典快照（2026-12-16 取数并规范化显示空白）
CR_SUBCATEGORY_FALLBACK = {
    "1022101": "OCS ZSmart",
    "1022102": "OCS ZCM",
    "1022103": "OSG",
    "1022104": "ZMC",
    "1022105": "ZMQ",
    "1022106": "OLC",
    "1022201": "MSC.V4",
    "1022202": "MSC.V5",
    "1022203": "MGWV.4",
    "1022204": "MGWV.5",
    "1022205": "USPP.V5",
    "1022206": "DSCV.5",
    "1022207": "DSCV.7",
    "1022301": "CG.V4",
    "1022302": "CG.V6",
    "1022303": "CG.V7",
    "1022304": "uMAC.V4",
    "1022305": "uMAC.V7",
    "1022306": "xGW.V4",
    "1022307": "xGW-C.V7",
    "1022308": "xGW-U.V7",
    "1022309": "RCP.V7",
    "1022401": "ZENIC ONE R22",
    "1022402": "NETUMEN U31 R20",
    "1022403": "ZXCTN 6120H-A",
    "1022404": "ZXCTN 6120H-S",
    "1022405": "ZXCTN 6180H-A",
    "1022406": "ZXCTN 9000-3EA",
    "1022407": "ZXCTN 9000-8EA",
    "1022408": "ZXR10 M6000-2S16",
    "1022409": "ZXR10 M6000-8S Plus router",
    "1022410": "9904S-Spine switch",
    "1022411": "ZXR10 8902E switch",
    "1022412": "ZXR10 5960X-56QU-HF leaf",
    "1022413": "5960X-54DU-HF leaf",
    "1022414": "5960 switch",
    "1022415": "5950 switch",
    "1022416": "ZXR10 5900 STACK",
    "1022417": "ZXR10 5928E switch",
    "1022418": "ZXONE9700",
    "1022419": "C600",
    "1022420": "C610",
    "1022421": "C620",
    "1022501": "UME",
    "1022502": "ZTE MW",
    "1022503": "NEC MW",
    "1022601": "ZTE_BSC",
    "1022602": "ZTE_RNC",
    "1022603": "ZTE_eNodeB",
    "1022604": "ZTE_BTS",
    "1022605": "NGI/NDS",
    "1022606": "Netmax",
    "1022607": "Vmax",
    "1022608": "UME",
    "1022609": "other",
    "1022701": "Power UME",
    "1022702": "Power_BTS",
}

_FALLBACK_BY_FIELD = {
    "changeCategory": CR_CATEGORY_FALLBACK,
    "subCategory": CR_SUBCATEGORY_FALLBACK,
}
_UNMAPPED_SEEN: set[tuple[str, str]] = set()


def _clean_label(value: Any) -> str:
    """规范化显示名：NBSP → 普通空格，换行/连续空白折叠为单空格并去首尾。"""
    return " ".join(str(value).replace("\xa0", " ").split())


def _extract_rows(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "result", "rows"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                for inner in ("list", "rows", "records", "result"):
                    if isinstance(value.get(inner), list):
                        return value[inner]
    raise ValueError("eFlow 选项字典响应不是列表")


def parse_option_rows(payload: Any) -> dict[str, str]:
    """把 CMDB 选项响应解析为 {编码: 显示名}，并清理显示空白。"""
    rows = _extract_rows(payload)
    out: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("_id") or row.get("id") or "").strip()
        label = _clean_label(row.get("Name") or row.get("name") or "")
        if code and label:
            out[code] = label
    if not out:
        raise ValueError("eFlow 选项字典为空")
    return out


def _fetch_option_map(model: str, referer: str) -> dict[str, str]:
    """拉取一个 CMDB 选项模型（只读查询）。"""
    body = json.dumps({"sort": {"cmdb#create-time": False}, "condition": {}})
    status, _headers, _raw_headers, resp = _http_request(
        "POST",
        f"/api/eflow-asset/v1/cmdb/data/search/{model}",
        headers_extra=_headers_extra(referer),
        body=body,
    )
    if "200" not in status:
        raise RuntimeError(f"eFlow 选项字典 {model} 返回 {status}")
    return parse_option_rows(json.loads(resp.decode("utf-8")))


def load_cr_option_maps(referer: str) -> dict[str, dict[str, str]]:
    """拉取 CR 两套选项字典；失败时回退内置上游快照，保证同步不写回编码。"""
    out: dict[str, dict[str, str]] = {}
    for field, model in CR_OPTION_MODELS.items():
        fallback = _FALLBACK_BY_FIELD[field]
        try:
            fetched = _fetch_option_map(model, referer)
            if len(fetched) < len(fallback):
                logger.warning(
                    "CR 选项字典 %s 仅返回 %s 项（内置快照 %s 项），仍按并集使用",
                    model, len(fetched), len(fallback),
                )
            out[field] = {**fallback, **fetched}
        except Exception as exc:  # noqa: BLE001 - 字典增强失败不能阻断 CR 同步
            logger.warning("CR 选项字典 %s 拉取失败（%s），回退内置上游快照", model, exc)
            out[field] = dict(fallback)
    return out


def cr_option_display(
    field: str, value: Any, option_maps: dict[str, dict[str, str]],
) -> str:
    """把一个 CR 选项值翻成显示名；已是显示名则只清理空白。"""
    raw = "" if value is None else str(value)
    code = raw.strip()
    if not code:
        return ""
    mapping = option_maps.get(field) or _FALLBACK_BY_FIELD.get(field, {})
    label = mapping.get(code)
    if label:
        return label
    cleaned = _clean_label(raw)
    if cleaned in set(mapping.values()):
        return cleaned
    if cleaned.isdigit():
        key = (field, cleaned)
        if key not in _UNMAPPED_SEEN:
            _UNMAPPED_SEEN.add(key)
            logger.warning(
                "CR %s 出现未映射的选项编码 %r，暂保留原值（请检查 eFlow 字典）",
                field, cleaned,
            )
    return cleaned or raw
