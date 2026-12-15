# -*- coding: utf-8 -*-
"""把链路日报数据渲染为 UNIFIED_EXCEL_V1 工作簿（6 个 sheet）。

所有 41 条用户清单项都会出现在「利用率一览」「流量一览」「MW日明细」「IPRAN日明细」：
没有数据的项保留整行，仅数值列留空（不是 0、不是「—」）。原因见「状态」「链路清单」。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .catalog import DWDM, IPRAN, MW
from .excel_v1 import write_workbook

SHEET_UTIL = "利用率一览"
SHEET_FLOW = "流量一览"
SHEET_MW = "MW日明细"
SHEET_IPRAN = "IPRAN日明细"
SHEET_LINKS = "链路清单"
SHEET_INFO = "说明"


def _day_max(values) -> float | None:
    vals = [v for v in values if v is not None]
    return round(max(vals), 2) if vals else None


def _link_day(row: dict[str, Any], day: str) -> dict[str, Any] | None:
    data = row.get("data") or {}
    return data.get(day)


def _status(row: dict[str, Any]) -> str:
    if row.get("available"):
        return row.get("status") or "可输出"
    return row.get("status") or "空白（无数据）"


def _target(row: dict[str, Any]) -> Any:
    if not row.get("available"):
        if row.get("domain") == DWDM and row.get("dwdm_span"):
            return f"{row['dwdm_span']}（仅拓扑 span）"
        return None
    return row.get("display_target") or row.get("ume_target")


def _overview_sheet(report: dict[str, Any], *, kind: str) -> dict[str, Any]:
    days = report["days"]
    is_util = kind == "util"
    cols = ["领域", "序号", "用户链路", "UME匹配对象"] + days + [f"7日最高({'(%)' if is_util else '(Mbps)'})", "状态"]
    rows = []
    for r in report["rows"]:
        vals = []
        for d in days:
            x = _link_day(r, d)
            if not x:
                vals.append(None)
                continue
            if is_util:
                vals.append(x.get("peak_util"))
            else:
                # MW 用 tx_mbps/rx_mbps；IPRAN 用 tx_peak_mbps/rx_peak_mbps
                vv = [v for v in (x.get("tx_peak_mbps"), x.get("rx_peak_mbps")) if v is not None]
                if not vv:
                    vv = [v for v in (x.get("tx_mbps"), x.get("rx_mbps")) if v is not None]
                vals.append(_day_max(vv))
        rows.append([r["domain"], r["seq"], r["label"], _target(r)] + vals +
                    [_day_max(vals), _status(r)])
    ncol = len(cols)
    fmts = {i: "0.00" for i in range(4, ncol - 1)}
    widths = [8, 6, 27, 34] + [11] * len(days) + [13, 24]
    title = "7 日峰值利用率一览（%）" if is_util else "7 日日峰值吞吐一览（Mbps）"
    subtitle = ("Generated: %s    |    Sheet: %s    |    UTC %s ~ %s；空白=无数据（见状态/链路清单），0.00=实报0"
                % (report["generated_at"], SHEET_UTIL if is_util else SHEET_FLOW, days[0], days[-1]))
    return {
        "name": SHEET_UTIL if is_util else SHEET_FLOW, "title": title, "subtitle": subtitle,
        "columns": cols, "rows": rows, "number_formats": fmts, "widths": widths,
        "wrap_columns": {2, 3, 12},
    }


def _mw_detail_sheet(report: dict[str, Any]) -> dict[str, Any]:
    days = report["days"]
    cols = ["日期", "序号", "用户链路", "状态", "匹配级别", "UME主方向(发→收)", "主方向KPI行数",
            "容量(Mbps)", "峰值利用率(%)", "TX利用率(%)", "RX利用率(%)", "TX峰值吞吐(Mbps)", "RX峰值吞吐(Mbps)"]
    rows = []
    for r in report["rows"]:
        if r["domain"] != MW:
            continue
        for d in days:
            x = _link_day(r, d)
            rows.append([
                d, r["seq"], r["label"], _status(r), r.get("match_level"),
                (r.get("display_target") if x else None), (x or {}).get("rows"),
                (x or {}).get("capacity_mbps"), (x or {}).get("peak_util"), (x or {}).get("tx_util"),
                (x or {}).get("rx_util"), (x or {}).get("tx_mbps"), (x or {}).get("rx_mbps"),
            ])
    return {
        "name": SHEET_MW, "title": "MW 日明细（UME 日 KPI，当天最大值，非日均）",
        "subtitle": "Generated: %s    |    Sheet: %s    |    只取 zte_mw_links 主方向单向行；空白天=无数据"
                    % (report["generated_at"], SHEET_MW),
        "columns": cols, "rows": rows,
        "number_formats": {6: "0", 7: "0.00", 8: "0.00", 9: "0.00", 10: "0.00", 11: "0.00", 12: "0.00"},
        "widths": [11, 6, 26, 23, 25, 26, 11, 12, 12, 11, 11, 14, 14],
        "wrap_columns": {2, 3, 4, 5}, "header_height": 42,
    }


def _ipran_detail_sheet(report: dict[str, Any]) -> dict[str, Any]:
    days = report["days"]
    cols = ["日期", "序号", "用户链路", "状态", "匹配级别", "UME源设备", "UME宿设备", "最小端口速率(Gbps)",
            "物理链路数", "样本数/96", "峰值利用率(%)", "TX峰值利用率(%) 源→宿", "RX峰值利用率(%) 宿→源",
            "日均利用率(%) 收发较大方向", "TX日均利用率(%)", "RX日均利用率(%)", "TX峰值吞吐(Mbps)",
            "RX峰值吞吐(Mbps)", "TX日均吞吐(Mbps)", "RX日均吞吐(Mbps)"]
    rows = []
    for r in report["rows"]:
        if r["domain"] != IPRAN:
            continue
        for d in days:
            x = _link_day(r, d)
            meta = r.get("_meta") or {}
            rows.append([
                d, r["seq"], r["label"], _status(r), r.get("match_level"),
                (meta.get("source_device") if x else None), (meta.get("dest_device") if x else None),
                (meta.get("gb") if x else None), (meta.get("port_count") if x else None),
                (x or {}).get("samples_util"), (x or {}).get("peak_util"), (x or {}).get("tx_peak_util"),
                (x or {}).get("rx_peak_util"), (x or {}).get("avg_util_maxdir"), (x or {}).get("tx_avg_util"),
                (x or {}).get("rx_avg_util"), (x or {}).get("tx_peak_mbps"), (x or {}).get("rx_peak_mbps"),
                (x or {}).get("tx_avg_mbps"), (x or {}).get("rx_avg_mbps"),
            ])
    fmts = {i: "0.00" for i in range(10, 20)}
    fmts.update({7: "0", 8: "0", 9: "0"})
    return {
        "name": SHEET_IPRAN, "title": "IPRAN 日明细（15 分钟 KPI 按日聚合，每天满 96 个采样）",
        "subtitle": "Generated: %s    |    Sheet: %s    |    TX=源→宿，RX=宿→源；峰值=当日最大，日均=当日各采样算术平均；空白=无数据"
                    % (report["generated_at"], SHEET_IPRAN),
        "columns": cols, "rows": rows, "number_formats": fmts,
        "widths": [11, 6, 24, 23, 20, 31, 31, 12, 10, 10, 12, 14, 14, 15, 12, 12, 14, 14, 14, 14],
        "wrap_columns": {2, 3, 4, 5, 6}, "header_height": 48,
    }


def _links_sheet(report: dict[str, Any]) -> dict[str, Any]:
    cols = ["领域", "序号", "用户提供链路", "输出状态", "UME匹配对象", "匹配级别", "说明", "数据来源"]
    rows = []
    for r in report["rows"]:
        rows.append([r["domain"], r["seq"], r["label"], _status(r), _target(r), r.get("match_level"),
                     r.get("note"), r.get("source")])
    return {
        "name": SHEET_LINKS, "title": "链路清单与匹配说明（41 条）",
        "subtitle": "Generated: %s    |    Sheet: %s    |    空白原因、UME 对象、别名/缺口说明逐条列明"
                    % (report["generated_at"], SHEET_LINKS),
        "columns": cols, "rows": rows, "widths": [8, 6, 26, 25, 34, 26, 78, 36],
        "wrap_columns": {2, 3, 4, 5, 6, 7},
        "row_height": lambda ri, row: max(18, min(120, (len(str(row[6] or "")) // 34 + 1) * 15)),
    }


def _info_sheet(report: dict[str, Any]) -> dict[str, Any]:
    rows = report.get("info_rows") or []
    return {
        "name": SHEET_INFO, "title": "MW / IPRAN / DWDM 链路日报 — 口径与覆盖",
        "subtitle": "Generated: %s    |    Sheet: %s" % (report["generated_at"], SHEET_INFO),
        "columns": ["项目", "内容"], "rows": rows, "widths": [26, 96],
        "wrap_columns": {1}, "auto_filter": False,
        "row_height": lambda ri, row: max(18, min(150, (len(str(row[1] or "")) // 40 + 1) * 15)),
    }


def build_sheets(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        _overview_sheet(report, kind="util"),
        _overview_sheet(report, kind="flow"),
        _mw_detail_sheet(report),
        _ipran_detail_sheet(report),
        _links_sheet(report),
        _info_sheet(report),
    ]


def write_report_workbook(report: dict[str, Any], path: str | Path) -> Path:
    return write_workbook(path, build_sheets(report), report["generated_at"])
