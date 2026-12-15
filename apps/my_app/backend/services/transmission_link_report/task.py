# -*- coding: utf-8 -*-
"""MW / IPRAN / DWDM 链路日利用率与流量邮件任务。

入口：``run_transmission_link_daily_email``（task_id = transmission_link_daily_email，
默认 cron ``0 8 * * *``，按服务器/UTC 每天早上 8 点）。

- 每天生成「最近 7 个完整自然日（截止昨天，UTC）」的 UNIFIED_EXCEL_V1 Excel：
  Utilization Overview / Traffic Overview / MW Daily Detail / IPRAN Daily Detail / Link List / Notes；
  **用户要求 Excel 内全部英文、不出现中文**（邮件正文也英文）；改文字后跑测试的 CJK 扫描守卫；
- 41 条用户清单全部保留；没有数据的链路整行保留、数值列空白（不是 0/破折号）；
- 收件人走「Settings → 邮件收件人 → MW/IPRAN/DWDM 链路日利用率与流量日报邮件」
  （key=transmission_link_daily_email），默认 dong.xinmin@zte.com.cn；改完最迟 30 秒
  生效，无需重启/改代码；
- 发信复用项目统一的 ``email_reports/owa_mail_report.py``（Orange EWS），
  失败时只返回错误结果（由任务系统重试 / email_recovery 按 daily 策略补发）。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .catalog import DWDM, IPRAN, LINKS, MW
from .kpi_collector import collect_ipran, collect_mw
from .report_workbook import write_report_workbook

logger = logging.getLogger("transmission_link_report.task")

TASK_ID = "transmission_link_daily_email"
EMAIL_GROUP_KEY = "transmission_link_daily_email"
TASK_NAME = "MW/IPRAN/DWDM Link Daily Utilization & Traffic Report"
SUBJECT_PREFIX = "MW/IPRAN/DWDM Link Daily Report"

MY_APP_DIR = Path(__file__).resolve().parents[3]
EMAIL_REPORTS_DIR = MY_APP_DIR / "email_reports"
OUTPUT_ROOT = MY_APP_DIR / "data" / "transmission_link_report"
KEEP_DAYS = 30

_SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_MANAGED_VENV_PY = os.environ.get("MY_APP_REPORT_PY") or sys.executable


def _split_addrs(text: str | None) -> list[str]:
    out: list[str] = []
    for a in re.split(r"[;,\s]+", text or ""):
        a = a.strip()
        if a and a not in out:
            out.append(a)
    return out


def _coerce_day(value: date | str | None) -> date:
    if value is None:
        return datetime.now(timezone.utc).date() - timedelta(days=1)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _status_when_not_available(row: dict[str, Any]) -> str:
    if row.get("kind", "").endswith("_missing"):
        return row.get("status") or "Blank (no data)"
    return "Blank (no data in this run / mapping missing)"


def build_report(end_date: date | str | None = None, now_utc: datetime | None = None) -> dict[str, Any]:
    """生成指定截止日（含）的最近 7 个完整自然日的日报数据包（不写文件、不发信）。"""
    end = _coerce_day(end_date)
    now = now_utc or datetime.now(timezone.utc)
    days = [end - timedelta(days=6 - i) for i in range(7)]
    days_s = [d.isoformat() for d in days]
    generated_at = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    mw_data = collect_mw(days)
    ipran_data = collect_ipran(days)

    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    mw_ok = ipran_ok = 0
    for item in LINKS:
        row = dict(item)
        row["available"] = False
        row["data"] = {}
        if row["domain"] == MW:
            res = mw_data.get(row["id"]) or {}
            row["available"] = bool(res.get("available"))
            row["data"] = res.get("days") or {}
            if res.get("ume_target"):
                row["display_target"] = res["ume_target"]
            warnings.extend(res.get("warnings") or [])
            if row["available"]:
                mw_ok += 1
            else:
                row["status"] = _status_when_not_available(row)
        elif row["domain"] == IPRAN:
            res = ipran_data.get(row["id"]) or {}
            row["available"] = bool(res.get("available"))
            row["data"] = res.get("days") or {}
            row["_meta"] = {
                "source_device": res.get("source_device"), "dest_device": res.get("dest_device"),
                "gb": res.get("gb"), "port_count": res.get("port_count"),
            }
            warnings.extend(res.get("warnings") or [])
            if row["available"]:
                ipran_ok += 1
            else:
                row["status"] = _status_when_not_available(row)
        else:  # DWDM：当前没有任何流量/利用率，保留空行
            row["status"] = row.get("status") or "Blank (DWDM optical power only)"
        rows.append(row)

    mw_all = len([x for x in LINKS if x["domain"] == MW])
    ip_all = len([x for x in LINKS if x["domain"] == IPRAN])
    dwdm_all = len([x for x in LINKS if x["domain"] == DWDM])
    total_ok = mw_ok + ipran_ok
    missing_mw = [x["label"] for x in rows if x["domain"] == MW and not x["available"]]
    missing_ip = [x["label"] for x in rows if x["domain"] == IPRAN and not x["available"]]

    info_rows = [
        ["Reporting Window", f"{days_s[0]} ~ {days_s[-1]} (UTC; 7 complete calendar days ending yesterday; today is excluded as incomplete)"],
        ["Generated At", generated_at],
        ["Catalog", f"{len(LINKS)} links (MW {mw_all} / IPRAN {ip_all} / DWDM {dwdm_all})"],
        ["Available This Period", f"{total_ok}/{len(LINKS)} links: MW {mw_ok}/{mw_all}, IPRAN {ipran_ok}/{ip_all}, DWDM 0/{dwdm_all}. Links without data keep their row and all metric cells stay blank (not zero)."],
        ["Missing Links (MW)", ", ".join(missing_mw) or "None"],
        ["Missing Links (IPRAN)", ", ".join(missing_ip) or "None"],
        ["MW Source & Method", "app.mw_ume_bw_ultilazation (UME MW daily KPI). The metric is the daily maximum reported by UME, not a daily average. Each physical MW link has two reverse rows (A->B and B->A); this report keeps only the A->B direction from zte_mw_links (when absent, the endpoint with larger 7-day cumulative TX throughput is the main sender). TX/RX utilization = max over selected rows; throughput = sum over selected rows; capacity = max over selected rows."],
        ["IPRAN Source & Method", "15-minute KPI tables in ipran_ume (IPRAN_ALL_me_15mins is the main table; overlapping tables such as Metro_ring_me_15mins are also merged; port mapping comes from the current UME IPRAN topology). A full day has 96 samples: daily peak = max 15-minute sample; daily average = arithmetic mean of that day's samples. TX = UME topology source device -> sink device; RX = reverse. For folded edges with multiple physical ports, each timestamp takes the group maximum (busiest port); duplicate rows for the same port across tables take the maximum to de-duplicate."],
        ["DWDM", "Local DWDM data currently has only input/output optical power (dBm), with no traffic/utilization counters or KPI tables (DWDM topology traffic=1 also reports 0 of 23 edges matched to traffic). Optical power is not treated as traffic/utilization, so all DWDM metric cells are blank. To add DWDM traffic/utilization, first confirm and collect OTN/OTU/OCH performance counters on UME/NMS."],
        ["Zero vs. Blank", "Blank = no data (see Status / Link List). In IPRAN Daily Detail, 0.00 with 96/96 samples is a real zero reported by UME, not missing data."],
        ["Pending Alias", "IPRAN R.I.A-Luwein is inferred from the old site table entry Luwein(Bokaytown) as the UME Bokay Town-RIA (10G) direct edge; its status is marked 'Available (alias pending confirmation)'. If it is not the same link, change the entry back to missing or replace the device names in catalog.py."],
        ["Recipient Configuration", "Settings -> Email Recipients -> MW/IPRAN/DWDM Link Daily Utilization & Traffic Report (key=transmission_link_daily_email). Default To: dong.xinmin@zte.com.cn. Add/remove To and Cc; effective within 30 seconds without restart or code changes."],
        ["Schedule & Output", "task_id=transmission_link_daily_email; default cron 0 8 * * * (08:00 server/UTC daily). Attachment is saved under apps/my_app/data/transmission_link_report/<end-date>/ and kept for 30 days. Manual backfill: python -m backend.services.transmission_link_report.task --end-date YYYY-MM-DD --no-send (inspect the pending attachment first)."],
    ]
    if warnings:
        info_rows.append(["Warnings", "; ".join(dict.fromkeys(str(w) for w in warnings))])

    return {
        "generated_at": generated_at, "end_date": end.isoformat(), "days": days_s,
        "rows": rows, "warnings": list(dict.fromkeys(str(w) for w in warnings)), "info_rows": info_rows,
        "summary": {
            "total_links": len(LINKS), "available_links": total_ok,
            "mw_total": mw_all, "mw_available": mw_ok,
            "ipran_total": ip_all, "ipran_available": ipran_ok,
            "dwdm_total": dwdm_all, "dwdm_available": 0,
        },
    }


def _send_email(to_list: list[str], cc_list: list[str], subject: str, body: str,
                excel: Path, run_dir: Path) -> dict[str, Any]:
    """通过项目统一 OWA 脚本发 Excel 附件；pytest 中必须由用例 monkeypatch，禁止真发。"""
    script = EMAIL_REPORTS_DIR / "owa_mail_report.py"
    if not to_list:
        return {"success": False, "error": "Recipient list is empty (Settings -> Email Recipients -> transmission_link_daily_email)"}
    if not script.is_file():
        return {"success": False, "error": f"Mail script not found: {script}"}
    if not excel.is_file():
        return {"success": False, "error": f"Attachment not found: {excel}"}
    if "pytest" in sys.modules:
        raise AssertionError("pytest 中禁止真实发信（transmission_link_report._send_email）")
    cmd = [
        _MANAGED_VENV_PY, str(script),
        "--data-dir", str(run_dir),
        "--email-dir", str(EMAIL_REPORTS_DIR),
        "--excel", str(excel),
        "--subject", subject,
        "--body", body,
        "--html",
        "--to", ";".join(to_list),
        "--cc", ";".join(cc_list) if cc_list else "",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, cwd=str(MY_APP_DIR), creationflags=_SUBPROCESS_FLAGS,
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Send timeout (>300s)"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc)[-4000:]}
    if proc.returncode == 0:
        return {"success": True, "message": (proc.stdout or "")[-500:]}
    return {"success": False, "error": (proc.stderr or proc.stdout or "owa_mail_report returned non-zero")[-4000:]}


def _cleanup_old(root: Path, now: datetime) -> None:
    try:
        cutoff = now.timestamp() - KEEP_DAYS * 86400
        for child in root.iterdir():
            if child.is_dir() and child.name[:4].isdigit() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("清理旧链路日报告失败: %s", exc)


def run_transmission_link_daily_email(to_override: str | None = None, cc_override: str | None = None, *,
                                     end_date: date | str | None = None, send_email: bool = True,
                                     output_root: str | Path | None = None) -> dict[str, Any]:
    """任务入口：生成最近 7 个完整自然日日报 Excel → 按配置的收件人发邮件。"""
    from backend.services.email.email_recipient_store import get_email_recipients

    now = datetime.now(timezone.utc)
    to_arg, cc_arg = get_email_recipients(EMAIL_GROUP_KEY, to_override, cc_override)
    to_list, cc_list = _split_addrs(to_arg), _split_addrs(cc_arg)
    if send_email and not to_list:
        return {"success": False, "error": "Recipient list is empty (Settings -> Email Recipients -> MW/IPRAN/DWDM Link Daily Utilization & Traffic Report)",
                "task_id": TASK_ID}

    report = build_report(end_date=end_date, now_utc=now)
    s = report["summary"]
    if s["mw_available"] == 0 or s["ipran_available"] == 0:
        return {"success": False, "task_id": TASK_ID,
                "error": f"Empty data; refused to send a blank report: MW available {s['mw_available']}, IPRAN available {s['ipran_available']}. Check the MW daily sync / IPRAN KPI / UME topology.",
                "summary": s, "warnings": report["warnings"]}

    root = Path(output_root) if output_root else OUTPUT_ROOT
    end = date.fromisoformat(report["end_date"])
    run_dir = root / end.isoformat()
    run_dir.mkdir(parents=True, exist_ok=True)
    filename = f"MW_IPRAN_DWDM_Link_Daily_Report_{report['days'][0]}_to_{report['days'][-1]}.xlsx"
    excel = write_report_workbook(report, run_dir / filename)
    subject = f"{SUBJECT_PREFIX} {report['days'][0]} ~ {report['days'][-1]}"
    body = (
        "<p>Dear Team,</p>"
        f"<p>Attached is the MW / IPRAN / DWDM link daily report for the last 7 complete calendar days "
        f"(<b>{report['days'][0]} ~ {report['days'][-1]}</b>, UTC), showing utilization and peak throughput "
        "in the project's unified UNIFIED_EXCEL_V1 template. The workbook is fully in English.</p>"
        f"<p>Links with data this period: <b>{s['available_links']}/{s['total_links']}</b> - "
        f"MW <b>{s['mw_available']}/{s['mw_total']}</b>, IPRAN <b>{s['ipran_available']}/{s['ipran_total']}</b>, "
        f"DWDM <b>0/{s['dwdm_total']}</b> (optical power only, no traffic/utilization). "
        "Links without data keep their row and all metric cells stay blank; see the Link List for reasons. Blank is not zero.</p>"
        "<p>Sheets: Utilization Overview / Traffic Overview / MW Daily Detail / IPRAN Daily Detail / Link List / Notes.</p>"
        "<p>Best regards,<br>ZTENOC OLR</p>"
    )

    result: dict[str, Any] = {
        "task_id": TASK_ID, "success": True, "period": {"start": report["days"][0], "end": report["days"][-1]},
        "generated_at": report["generated_at"], "excel": str(excel), "rows": s["total_links"],
        "available_links": s["available_links"], "summary": s, "warnings": report["warnings"],
        "to_count": len(to_list), "cc_count": len(cc_list),
    }
    if send_email:
        email_result = _send_email(to_list, cc_list, subject, body, excel, run_dir)
        result["email"] = email_result
        result["success"] = bool(email_result.get("success"))
        if not result["success"]:
            result["error"] = email_result.get("error") or "Email send failed"
    else:
        result["email"] = {"success": True, "skipped": True, "reason": "send_email=False (attachment only)"}
    _cleanup_old(root, now)
    logger.info("[LINK-REPORT] task done success=%s excel=%s available=%s/%s",
                result["success"], excel, s["available_links"], s["total_links"])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MW/IPRAN/DWDM link daily report for the last 7 complete UTC days (Excel + email)")
    parser.add_argument("--end-date", help="inclusive end date YYYY-MM-DD; default = yesterday UTC")
    parser.add_argument("--no-send", action="store_true", help="generate the attachment only; do not send email")
    parser.add_argument("--to", help="temporary To override (semicolon separated); default uses Settings -> Email Recipients")
    parser.add_argument("--cc", help="temporary Cc override; default uses Settings -> Email Recipients")
    parser.add_argument("--output-dir", help="temporary output root (default data/transmission_link_report)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    res = run_transmission_link_daily_email(
        to_override=args.to, cc_override=args.cc, end_date=args.end_date,
        send_email=not args.no_send, output_root=args.output_dir,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
