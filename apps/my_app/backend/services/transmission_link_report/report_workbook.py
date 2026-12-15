# -*- coding: utf-8 -*-
"""把链路日报数据渲染为 UNIFIED_EXCEL_V1 工作簿（6 个英文 sheet）。

⚠ 用户 2026-12-15 要求：Excel 内所有可见文字必须为英文，不得出现中文。
本文件的 sheet 名、标题、副标题、列名、状态/占位文字全部写英文；catalog 的
status / match_level / note / source 也必须是英文；task 的 info_rows 同样英文。
没有数据的项保留整行，仅数值列留空（不是 0、不是「-」）。原因见「Status」「Link List」。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .catalog import DWDM, IPRAN, MW
from .excel_v1 import write_workbook

SHEET_UTIL = "Utilization Overview"
SHEET_FLOW = "Traffic Overview"
SHEET_MW = "MW Daily Detail"
SHEET_IPRAN = "IPRAN Daily Detail"
SHEET_LINKS = "Link List"
SHEET_INFO = "Notes"


def _day_max(values) -> float | None:
    vals = [v for v in values if v is not None]
    return round(max(vals), 2) if vals else None


def _link_day(row: dict[str, Any], day: str) -> dict[str, Any] | None:
    data = row.get("data") or {}
    return data.get(day)


def _status(row: dict[str, Any]) -> str:
    if row.get("available"):
        return row.get("status") or "Available"
    return row.get("status") or "Blank (no data)"


def _target(row: dict[str, Any]) -> Any:
    if not row.get("available"):
        if row.get("domain") == DWDM and row.get("dwdm_span"):
            return f"{row['dwdm_span']} (topology span only)"
        return None
    return row.get("display_target") or row.get("ume_target")


def _overview_sheet(report: dict[str, Any], *, kind: str) -> dict[str, Any]:
    days = report["days"]
    is_util = kind == "util"
    cols = ["Domain", "Seq", "Link (as provided)", "UME Match"] + days + [
        "7-Day Max (%)" if is_util else "7-Day Max (Mbps)", "Status",
    ]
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
                # MW uses tx_mbps/rx_mbps; IPRAN uses tx_peak_mbps/rx_peak_mbps
                vv = [v for v in (x.get("tx_peak_mbps"), x.get("rx_peak_mbps")) if v is not None]
                if not vv:
                    vv = [v for v in (x.get("tx_mbps"), x.get("rx_mbps")) if v is not None]
                vals.append(_day_max(vv))
        rows.append([r["domain"], r["seq"], r["label"], _target(r)] + vals +
                    [_day_max(vals), _status(r)])
    ncol = len(cols)
    fmts = {i: "0.00" for i in range(4, ncol - 1)}
    widths = [8, 6, 27, 34] + [11] * len(days) + [13, 32]
    title = ("7-Day Peak Utilization Overview (%)" if is_util
             else "7-Day Peak Throughput Overview (Mbps, busiest direction)")
    subtitle = ("Generated: %s    |    Sheet: %s    |    UTC %s ~ %s    |    "
                "Blank = no data (see Status / Link List); 0.00 = reported zero"
                % (report["generated_at"], SHEET_UTIL if is_util else SHEET_FLOW, days[0], days[-1]))
    return {
        "name": SHEET_UTIL if is_util else SHEET_FLOW, "title": title, "subtitle": subtitle,
        "columns": cols, "rows": rows, "number_formats": fmts, "widths": widths,
        "wrap_columns": {2, 3, 12}, "header_height": 36,
    }


def _mw_detail_sheet(report: dict[str, Any]) -> dict[str, Any]:
    days = report["days"]
    cols = [
        "Date", "Seq", "Link (as provided)", "Status", "Match Level",
        "UME Main Direction (sender -> receiver)", "Main-direction KPI Rows",
        "Capacity (Mbps)", "Peak Utilization (%)", "TX Utilization (%)", "RX Utilization (%)",
        "TX Peak Throughput (Mbps)", "RX Peak Throughput (Mbps)",
    ]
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
        "name": SHEET_MW, "title": "MW Daily Detail (UME daily KPI - daily maximum, not daily average)",
        "subtitle": "Generated: %s    |    Sheet: %s    |    Single direction selected by zte_mw_links; blank day = no data"
                    % (report["generated_at"], SHEET_MW),
        "columns": cols, "rows": rows,
        "number_formats": {6: "0", 7: "0.00", 8: "0.00", 9: "0.00", 10: "0.00", 11: "0.00", 12: "0.00"},
        "widths": [11, 6, 26, 30, 32, 34, 13, 12, 12, 11, 11, 14, 14],
        "wrap_columns": {2, 3, 4, 5}, "header_height": 48,
    }


def _ipran_detail_sheet(report: dict[str, Any]) -> dict[str, Any]:
    days = report["days"]
    cols = [
        "Date", "Seq", "Link (as provided)", "Status", "Match Level",
        "UME Source Device", "UME Sink Device", "Min Port Speed (Gbps)", "Physical Links",
        "Samples / 96", "Peak Utilization (%)", "TX Peak Utilization (%) source -> sink",
        "RX Peak Utilization (%) sink -> source", "Daily Avg Utilization (%) busier direction",
        "TX Daily Avg Utilization (%)", "RX Daily Avg Utilization (%)",
        "TX Peak Throughput (Mbps)", "RX Peak Throughput (Mbps)",
        "TX Daily Avg Throughput (Mbps)", "RX Daily Avg Throughput (Mbps)",
    ]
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
        "name": SHEET_IPRAN,
        "title": "IPRAN Daily Detail (15-minute KPI aggregated by day; 96 samples per full day)",
        "subtitle": "Generated: %s    |    Sheet: %s    |    TX = source -> sink, RX = sink -> source; peak = daily max, avg = arithmetic mean of daily samples; blank = no data"
                    % (report["generated_at"], SHEET_IPRAN),
        "columns": cols, "rows": rows, "number_formats": fmts,
        "widths": [11, 6, 24, 34, 28, 31, 31, 12, 10, 10, 12, 16, 16, 17, 14, 14, 14, 14, 15, 15],
        "wrap_columns": {2, 3, 4, 5, 6}, "header_height": 62,
    }


def _links_sheet(report: dict[str, Any]) -> dict[str, Any]:
    cols = ["Domain", "Seq", "Link (as provided)", "Output Status", "UME Match",
            "Match Level", "Notes", "Data Source"]
    rows = []
    for r in report["rows"]:
        rows.append([r["domain"], r["seq"], r["label"], _status(r), _target(r), r.get("match_level"),
                     r.get("note"), r.get("source")])
    return {
        "name": SHEET_LINKS, "title": "Link List & Matching Notes (41 links)",
        "subtitle": "Generated: %s    |    Sheet: %s    |    Per-link UME object, alias/gap notes and blank reasons"
                    % (report["generated_at"], SHEET_LINKS),
        "columns": cols, "rows": rows, "widths": [8, 6, 26, 32, 38, 34, 90, 44],
        "wrap_columns": {2, 3, 4, 5, 6, 7}, "header_height": 36,
        "row_height": lambda ri, row: max(18, min(150, (len(str(row[6] or "")) // 38 + 1) * 15)),
    }


def _info_sheet(report: dict[str, Any]) -> dict[str, Any]:
    rows = report.get("info_rows") or []
    return {
        "name": SHEET_INFO,
        "title": "MW / IPRAN / DWDM Link Daily Report - Scope & Coverage",
        "subtitle": "Generated: %s    |    Sheet: %s" % (report["generated_at"], SHEET_INFO),
        "columns": ["Item", "Content"], "rows": rows, "widths": [30, 100],
        "wrap_columns": {1}, "auto_filter": False, "header_height": 28,
        "row_height": lambda ri, row: max(18, min(160, (len(str(row[1] or "")) // 40 + 1) * 15)),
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
