# -*- coding: utf-8 -*-
"""MW/IPRAN/DWDM 链路日报：目录、聚合口径、统一 Excel 模板、任务/收件人/发信闸门（全离线）。"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook

from backend.services.transmission_link_report import kpi_collector as kc
from backend.services.transmission_link_report import report_workbook as rw
from backend.services.transmission_link_report import task as T
from backend.services.transmission_link_report.catalog import LINKS


DAYS = [date(2026, 12, 8) + timedelta(days=i) for i in range(7)]
DAY_S = [d.isoformat() for d in DAYS]
CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _assert_no_cjk(value, where="workbook"):
    if value is None:
        return
    m = CJK_RE.search(str(value))
    assert m is None, f"CJK character {m.group(0)!r} found in {where}: {str(value)[:120]!r}"


def _mw_metrics(**over):
    m = {"rows": 1, "capacity_mbps": 2349.58, "peak_util": 64.45, "tx_util": 64.45,
         "rx_util": 61.85, "tx_mbps": 1514.4, "rx_mbps": 1453.34}
    m.update(over)
    return m


def _ip_metrics(**over):
    m = {"samples_util": 96, "samples_mbps": 96, "rx_peak_util": 14.86, "tx_peak_util": 2.73,
         "peak_util": 14.86, "avg_util_maxdir": 7.22, "rx_avg_util": 7.22, "tx_avg_util": 1.22,
         "rx_peak_mbps": 3715.0, "tx_peak_mbps": 682.3, "rx_avg_mbps": 1804.6, "tx_avg_mbps": 305.1}
    m.update(over)
    return m


def _mw_res():
    return {
        "mw-01": {"available": True, "ume_target": "Ricks → Klay", "direction_source": "zte_mw_links",
                  "days": {d: _mw_metrics() for d in DAY_S}, "warnings": []},
    }


def _ip_res():
    return {
        "ipran-07": {
            "available": True, "source_device": "6120H-S_Duport_Road_UPE11",
            "dest_device": "M6K_2s16_LBS_UPE59", "gb": 10, "port_count": 1,
            "ports": ["fake-port-pair"], "used_tables": ["IPRAN_ALL_me_15mins"],
            "days": {d: _ip_metrics() for d in DAY_S}, "warnings": [],
        },
    }


def _build_fake_report(monkeypatch):
    monkeypatch.setattr(T, "collect_mw", lambda days: _mw_res())
    monkeypatch.setattr(T, "collect_ipran", lambda days: _ip_res())
    return T.build_report(end_date=date(2026, 12, 14),
                          now_utc=datetime(2026, 12, 15, 8, 0, 0, tzinfo=timezone.utc))


def test_catalog_has_41_items_with_expected_availability():
    assert len(LINKS) == 41
    assert len({x["id"] for x in LINKS}) == 41
    assert {d: sum(1 for x in LINKS if x["domain"] == d) for d in ("MW", "IPRAN", "DWDM")} == {
        "MW": 15, "IPRAN": 15, "DWDM": 11,
    }
    assert sum(1 for x in LINKS if x["kind"] == "mw_kpi") == 13
    assert sum(1 for x in LINKS if x["kind"] in ("ipran_kpi", "ipran_alias")) == 9
    assert sum(1 for x in LINKS if x["kind"] == "ipran_alias") == 1
    assert sum(1 for x in LINKS if x["kind"].endswith("_missing")) == 19
    assert [x["label"] for x in LINKS if x["domain"] == "MW"][:3] == [
        "Klay-ricks", "Ricks-Banjor", "Tubmanburg-Compound su",
    ]
    # 写入 Excel 的目录字段必须全英文（用户 2026-12-15 要求）
    for x in LINKS:
        for k in ("status", "match_level", "note", "source", "ume_target", "dwdm_span", "label"):
            _assert_no_cjk(x.get(k), f"catalog {x['id']}.{k}")


def test_recipient_group_default_is_dong_and_editable():
    from backend.services.email import email_recipient_store as ers
    g = next(x for x in ers.EMAIL_RECIPIENT_GROUPS if x["key"] == "transmission_link_daily_email")
    assert g["default_loader"]() == (["dong.xinmin@zte.com.cn"], [])
    assert "邮件收件人" not in g["name"] and "日报" in g["name"]


def test_mw_aggregate_uses_zte_primary_direction_and_daily_max():
    raw = [
        {"Begin Time": "2026-12-14 00:00:00", "ME": "0036_Klay_NE01(10.17.241.3)",
         "Neighbor ME": "4035_Ricks_NE01(10.17.241.2)", "Max Ethernet Tx Capacity(Mbps)": "2349.58",
         "Max Ethernet Tx Throughput(Mbps)": "1444.0", "Max Ethernet Tx Utilization(%)": "61.8",
         "Max Ethernet Rx Throughput(Mbps)": "1523.96", "Max Ethernet Rx Utilization(%)": "64.86"},
        {"Begin Time": "2026-12-14 00:00:00", "ME": "4035_Ricks_NE01(10.17.241.22)",
         "Neighbor ME": "0036_Klay_NE01(10.17.241.3)", "Max Ethernet Tx Capacity(Mbps)": "2349.58",
         "Max Ethernet Tx Throughput(Mbps)": "1514.4", "Max Ethernet Tx Utilization(%)": "64.45",
         "Max Ethernet Rx Throughput(Mbps)": "1453.34", "Max Ethernet Rx Utilization(%)": "61.85"},
    ]
    # IP 应匹配成对；上面故意让 B 端 IP 不一致会拆成两个 ip 对，改成同一对
    raw[1]["ME"] = "4035_Ricks_NE01(10.17.241.2)"
    out = kc.aggregate_mw(DAYS, raw, [("Ricks", "Klay")])["mw-01"]
    assert out["available"] is True and out["direction_source"] == "zte_mw_links"
    assert out["ume_target"] == "Ricks → Klay"
    m = out["days"]["2026-12-14"]
    assert m == {"rows": 1, "capacity_mbps": 2349.58, "peak_util": 64.45, "tx_util": 64.45,
                 "rx_util": 61.85, "tx_mbps": 1514.4, "rx_mbps": 1453.34}
    assert out["days"]["2026-12-08"] is None


def test_ipran_aggregate_source_priority_and_max_across_tables():
    s_dev, t_dev = "6120H-S_Duport_Road_UPE11", "M6K_2s16_LBS_UPE59"
    port = "M6K_2s16_LBS_UPE59-RPN-04XGL-H-VIRTUAL[0-0-4-0]-10GE:4_6120H-S_Duport_Road_UPE11-SMGD[0-1-1]-25GE:20"
    graph = {
        "nodes": [{"id": "s", "name": s_dev}, {"id": "t", "name": t_dev}],
        "edges": [{"s": "s", "t": "t", "ports": [port], "gb": 10}],
    }
    ts = "2026-12-14 00:00:00"
    rows = {
        "T1": [(ts, s_dev, "SMGD[0-1-1]-25GE:20", 1250.0, 2500.0, None, None)],
        "T2": [(ts, s_dev, "SMGD[0-1-1]-25GE:20", 1000.0, 3000.0, None, None)],
        # 宿端行 rank=1，源端有数据时必须被丢弃（即使数值更大）
        "T3": [(ts, t_dev, "RPN-04XGL-H-VIRTUAL[0-0-4-0]-10GE:4", 99999.0, 99999.0, None, None)],
    }
    out = kc.aggregate_ipran(DAYS, graph, rows)["ipran-07"]
    assert out["available"] is True
    assert out["source_device"] == s_dev and out["dest_device"] == t_dev
    m = out["days"]["2026-12-14"]
    assert m["samples_util"] == 1 and m["samples_mbps"] == 1
    assert m["tx_peak_util"] == 12.0 and m["rx_peak_util"] == 5.0 and m["peak_util"] == 12.0
    assert m["tx_peak_mbps"] == 3000.0 and m["rx_peak_mbps"] == 1250.0
    assert m["avg_util_maxdir"] == 12.0
    # 拓扑边存在但窗口内没有任何 KPI 行时必须标为不可用（否则空数据也可能被当“可输出”发出去）
    empty = kc.aggregate_ipran(DAYS, graph, {})["ipran-07"]
    assert empty["available"] is False and empty["days"] == {}
    for w in empty["warnings"]:
        _assert_no_cjk(w, "IPRAN warning")


def test_build_report_keeps_all_41_rows_and_blanks(monkeypatch):
    rep = _build_fake_report(monkeypatch)
    assert len(rep["rows"]) == 41
    s = rep["summary"]
    assert (s["mw_available"], s["ipran_available"], s["available_links"]) == (1, 1, 2)
    by_id = {x["id"]: x for x in rep["rows"]}
    assert by_id["mw-01"]["available"] is True and by_id["ipran-07"]["available"] is True
    assert by_id["mw-07"]["available"] is False and by_id["ipran-01"]["available"] is False
    assert by_id["mw-07"]["data"] == {}
    for info in rep["info_rows"]:
        for val in info:
            _assert_no_cjk(val, "Notes sheet")
    for w in rep["warnings"]:
        _assert_no_cjk(w, "report warning")
    assert rep["days"] == ["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
                           "2026-12-12", "2026-12-13", "2026-12-14"]


def test_unified_workbook_template_and_missing_rows_blank(tmp_path, monkeypatch):
    rep = _build_fake_report(monkeypatch)
    out = rw.write_report_workbook(rep, tmp_path / "report.xlsx")
    wb = load_workbook(out)
    assert wb.sheetnames == ["Utilization Overview", "Traffic Overview", "MW Daily Detail",
                             "IPRAN Daily Detail", "Link List", "Notes"]
    for sname in wb.sheetnames:
        _assert_no_cjk(sname, "sheet name")

    ws = wb["Utilization Overview"]
    assert ws.max_row == 3 + 41 and ws.max_column == 13
    assert ws.freeze_panes == "A4"
    assert ws["A1"].font.name == "Calibri" and ws["A1"].font.size == 14 and ws["A1"].font.bold
    assert ws["A1"].font.color.rgb.endswith("1F3864")
    assert str(ws["A2"].value).startswith("Generated:") and "Sheet: Utilization Overview" in ws["A2"].value
    assert ws["A2"].font.size == 9 and ws["A2"].font.color.rgb.endswith("808080")
    assert ws["A3"].font.size == 11 and ws["A3"].font.bold
    assert ws["A3"].fill.fgColor.rgb.endswith("2F5496")
    assert ws["A3"].font.color.rgb.endswith("FFFFFF")
    assert ws["L3"].value == "7-Day Max (%)" and ws["M3"].value == "Status"
    assert wb["Traffic Overview"]["L3"].value == "7-Day Max (Mbps)"
    assert ws["A4"].fill.fgColor.rgb.endswith("F2F2F2")  # 偶数绝对行斑马纹
    assert ws["A5"].fill.fgColor.rgb.endswith("FFFFFF")
    assert ws["D4"].border.left.color.rgb.endswith("B4C6E7")
    # 有数据的 Klay-Ricks：7 天利用率都写入且为数值
    kl = next(r for r in range(4, ws.max_row + 1) if ws.cell(r, 3).value == "Klay-ricks")
    assert [ws.cell(kl, c).value for c in range(5, 12)] == [64.45] * 7
    assert ws.cell(kl, 12).value == 64.45
    assert ws.cell(kl, 9).alignment.horizontal == "right"
    # 没有数据的 Ganta-Kpein 2：仍占一行，指标列全空，不是 0/破折号
    gm = next(r for r in range(4, ws.max_row + 1) if ws.cell(r, 3).value == "Ganta-Kpein 2")
    assert all(ws.cell(gm, c).value is None for c in range(5, 13))
    assert "Blank" in str(ws.cell(gm, 13).value)
    # DWDM 也保留空白行
    dw = next(r for r in range(4, ws.max_row + 1) if ws.cell(r, 3).value == "HQ-ODC")
    assert ws.cell(dw, 1).value == "DWDM"
    assert all(ws.cell(dw, c).value is None for c in range(5, 13))

    assert wb["Traffic Overview"].max_row == 3 + 41
    mw_detail = wb["MW Daily Detail"]
    assert mw_detail.max_row == 3 + 15 * 7
    ip_detail = wb["IPRAN Daily Detail"]
    assert ip_detail.max_row == 3 + 15 * 7
    # IPRAN 明细：LBS-Duport road 第一天 96 样本/全部指标；缺失项保持空白
    row_ip = next(r for r in range(4, ip_detail.max_row + 1)
                  if ip_detail.cell(r, 3).value == "LBS-Duport road" and ip_detail.cell(r, 1).value == DAY_S[0])
    assert ip_detail.cell(row_ip, 10).value == 96
    assert ip_detail.cell(row_ip, 11).value == 14.86
    row_missing = next(r for r in range(4, ip_detail.max_row + 1)
                       if ip_detail.cell(r, 3).value == "HQ-Logan town" and ip_detail.cell(r, 1).value == DAY_S[0])
    assert all(ip_detail.cell(row_missing, c).value is None for c in range(6, 21))
    assert wb["Link List"].max_row == 3 + 41
    info = wb["Notes"]
    assert info.max_row > 5 and info["A1"].font.size == 14
    # 用户硬要求：Excel 内全部英文，不允许任何中文/CJK 全角字符（包括表名/标题/列头/数据/说明）
    for sname in wb.sheetnames:
        _assert_no_cjk(sname, "sheet name")
        sheet = wb[sname]
        for row in sheet.iter_rows(values_only=True):
            for val in row:
                if isinstance(val, str):
                    _assert_no_cjk(val, f"{sname} cell")


def test_task_generates_and_sends_to_configured_recipient(tmp_path, monkeypatch):
    from backend.services.email import email_recipient_store as ers
    monkeypatch.setattr(ers, "get_email_recipients", lambda key, to=None, cc=None: ("dong.xinmin@zte.com.cn", ""))
    monkeypatch.setattr(T, "collect_mw", lambda days: _mw_res())
    monkeypatch.setattr(T, "collect_ipran", lambda days: _ip_res())
    calls = []
    monkeypatch.setattr(T, "_send_email", lambda to, cc, subject, body, excel, run_dir: (
        calls.append({"to": to, "cc": cc, "subject": subject, "body": body, "excel": str(excel), "run_dir": str(run_dir)})
        or {"success": True, "message": "ok"}))
    res = T.run_transmission_link_daily_email(end_date="2026-12-14", send_email=True, output_root=tmp_path)
    assert res["success"] is True
    assert len(calls) == 1 and calls[0]["to"] == ["dong.xinmin@zte.com.cn"] and calls[0]["cc"] == []
    assert "2026-12-08 ~ 2026-12-14" in calls[0]["subject"]
    assert "UNIFIED_EXCEL_V1" in calls[0]["body"] and "fully in English" in calls[0]["body"]
    xlsx = tmp_path / "2026-12-14" / "MW_IPRAN_DWDM_Link_Daily_Report_2026-12-08_to_2026-12-14.xlsx"
    assert xlsx.is_file() and res["excel"] == str(xlsx)
    wb = load_workbook(xlsx)
    assert wb.sheetnames[0] == "Utilization Overview"


def test_task_empty_domain_guard_refuses_to_send(tmp_path, monkeypatch):
    from backend.services.email import email_recipient_store as ers
    monkeypatch.setattr(ers, "get_email_recipients", lambda key, to=None, cc=None: ("dong.xinmin@zte.com.cn", ""))
    monkeypatch.setattr(T, "collect_mw", lambda days: {})
    monkeypatch.setattr(T, "collect_ipran", lambda days: {})
    called = []
    monkeypatch.setattr(T, "_send_email", lambda *a, **k: called.append(1) or {"success": True})
    res = T.run_transmission_link_daily_email(end_date="2026-12-14", output_root=tmp_path)
    assert res["success"] is False and "refused to send a blank report" in res["error"] and not called
    assert not (tmp_path / "2026-12-14").exists()


def test_real_send_is_blocked_under_pytest(tmp_path):
    xlsx = tmp_path / "dummy.xlsx"
    xlsx.write_bytes(b"PK")
    with pytest.raises(AssertionError, match="pytest 中禁止真实发信"):
        T._send_email(["a@example.com"], [], "subject", "body", xlsx, tmp_path)


def test_task_registered_with_0800_and_in_email_recovery():
    from backend.task_registry import TASK_SPECS, EWS_DEFERRABLE_IDS
    from backend.services.email import email_recovery
    spec = next(s for s in TASK_SPECS if s["task_id"] == "transmission_link_daily_email")
    assert spec["default_cron"] == "0 8 * * *"
    assert spec["loader"] == ("backend.services.transmission_link_report.task", "run_transmission_link_daily_email")
    assert "transmission_link_daily_email" in EWS_DEFERRABLE_IDS
    assert "transmission_link_daily_email" in email_recovery._TASK_DISPATCH
