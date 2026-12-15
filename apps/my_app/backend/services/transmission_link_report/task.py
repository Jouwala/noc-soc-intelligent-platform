# -*- coding: utf-8 -*-
"""MW / IPRAN / DWDM 链路日利用率与流量邮件任务。

入口：``run_transmission_link_daily_email``（task_id = transmission_link_daily_email，
默认 cron ``0 8 * * *``，按服务器/UTC 每天早上 8 点）。

- 每天生成「最近 7 个完整自然日（截止昨天，UTC）」的 UNIFIED_EXCEL_V1 Excel：
  利用率一览 / 流量一览 / MW日明细 / IPRAN日明细 / 链路清单 / 说明；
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
TASK_NAME = "MW/IPRAN/DWDM 链路日利用率与流量日报"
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
        return row.get("status") or "空白（无数据）"
    return "空白（本次无数据/映射缺失）"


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
            row["status"] = row.get("status") or "空白（DWDM仅光功率）"
        rows.append(row)

    mw_all = len([x for x in LINKS if x["domain"] == MW])
    ip_all = len([x for x in LINKS if x["domain"] == IPRAN])
    dwdm_all = len([x for x in LINKS if x["domain"] == DWDM])
    total_ok = mw_ok + ipran_ok
    missing_mw = [x["label"] for x in rows if x["domain"] == MW and not x["available"]]
    missing_ip = [x["label"] for x in rows if x["domain"] == IPRAN and not x["available"]]

    info_rows = [
        ["统计区间", f"{days_s[0]} ~ {days_s[-1]}（UTC，7 个完整自然日；不含运行当天未完成日）"],
        ["生成时间", generated_at],
        ["清单总数", f"{len(LINKS)} 条（MW {mw_all} / IPRAN {ip_all} / DWDM {dwdm_all}）"],
        ["本期有数据", f"{total_ok}/{len(LINKS)} 条：MW {mw_ok}/{mw_all}、IPRAN {ipran_ok}/{ip_all}、DWDM 0/{dwdm_all}；没有数据的链路在表内保留整行、数值列留空（不是 0）。"],
        ["缺失名单（MW）", "、".join(missing_mw) or "无"],
        ["缺失名单（IPRAN）", "、".join(missing_ip) or "无"],
        ["MW 数据源与口径", "app.mw_ume_bw_ultilazation（UME MW 日 KPI）。指标本身是当天最大值，不是日均。同一物理链路有 A→B/B→A 两条反向行：优先按 zte_mw_links 的 A→B 方向只取单向（无记录时按 7 天累计发送吞吐较大端为主发送方向）；TX/RX 利用率取所选行最大，吞吐取所选行之和，容量取最大。"],
        ["IPRAN 数据源与口径", "ipran_ume 15 分钟 KPI 表（IPRAN_ALL_me_15mins 为本次主体，另合并 Metro_ring_me_15mins 等重叠表；端口映射取当前 UME IPRAN 拓扑）。每天满 96 个采样点：日峰值=当天 15 分钟采样最大，日均=当天各采样算术平均；TX=UME 拓扑边源设备→宿设备，RX=反向；折叠边含多物理端口时每时刻取组内最大（最忙端口），多表同端口重复取最大值去重。"],
        ["DWDM 说明", "当前 DWDM 只有收/发光功率（dBm），没有流量/利用率计数器或 KPI 表（DWDM 拓扑 traffic=1 也提示 23 条边 0 条匹配到流量）。光功率不能当作流量/利用率，因此 DWDM 全部留空。若以后需要，请先在 UME/网管侧确认并采集 OTN/OTU/OCH 性能计数器。"],
        ["0 与空白", "空白 = 无数据（见状态/链路清单）；IPRAN 日明细中样本数 96/96 的 0.00 是 UME 实报 0，不是缺数。"],
        ["别名待确认", "IPRAN 的 R.I.A-Luwein 按旧站点表 Luwein(Bokaytown) 推断为 UME 的 Bokay Town–RIA（10G）直连边，状态列已标「别名推断（待确认）」；确认不是同一条链路时请在 catalog.py 改回缺失或替换设备名。"],
        ["收件人配置", "Settings → 邮件收件人 → MW/IPRAN/DWDM 链路日利用率与流量日报邮件（key=transmission_link_daily_email）；默认主送 dong.xinmin@zte.com.cn，可增删主送/抄送，保存后最迟 30 秒生效，无需重启或改代码。"],
        ["调度与产物", "task_id=transmission_link_daily_email，默认 cron 0 8 * * *（服务器/UTC 每天早上 8 点）；附件同时落盘 apps/my_app/data/transmission_link_report/<截止日>/ 保留 30 天。手工补跑：python -m backend.services.transmission_link_report.task --end-date YYYY-MM-DD --no-send（先核对待发附件）。"],
    ]
    if warnings:
        info_rows.append(["本期告警", "；".join(dict.fromkeys(str(w) for w in warnings))])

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
        return {"success": False, "error": "收件人为空（Settings → 邮件收件人 → transmission_link_daily_email）"}
    if not script.is_file():
        return {"success": False, "error": f"邮件脚本不存在: {script}"}
    if not excel.is_file():
        return {"success": False, "error": f"附件不存在: {excel}"}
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
        return {"success": False, "error": "发送超时(>300s)"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc)[-4000:]}
    if proc.returncode == 0:
        return {"success": True, "message": (proc.stdout or "")[-500:]}
    return {"success": False, "error": (proc.stderr or proc.stdout or "owa_mail_report 返回非 0")[-4000:]}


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
        return {"success": False, "error": "收件人为空（Settings → 邮件收件人 → MW/IPRAN/DWDM 链路日利用率与流量日报）",
                "task_id": TASK_ID}

    report = build_report(end_date=end_date, now_utc=now)
    s = report["summary"]
    if s["mw_available"] == 0 or s["ipran_available"] == 0:
        return {"success": False, "task_id": TASK_ID,
                "error": f"数据为空，拒绝发送空表：MW可输出 {s['mw_available']} 条、IPRAN可输出 {s['ipran_available']} 条；请检查 MW 日同步 / IPRAN KPI / UME 拓扑",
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
        f"<p>附件是 MW / IPRAN / DWDM 链路最近 7 个完整自然日（<b>{report['days'][0]} ~ {report['days'][-1]}</b>，UTC）"
        "的利用率与峰值吞吐日报（项目统一 UNIFIED_EXCEL_V1 模板）。</p>"
        f"<p>本期有数据 <b>{s['available_links']}/{s['total_links']}</b> 条："
        f"MW <b>{s['mw_available']}/{s['mw_total']}</b>、IPRAN <b>{s['ipran_available']}/{s['ipran_total']}</b>、"
        f"DWDM <b>0/{s['dwdm_total']}</b>（当前仅采光功率，无流量/利用率）。"
        "没有数据的链路保留整行、数值列留空，原因见「链路清单」；空白不是 0。</p>"
        "<p>明细见附件：利用率一览 / 流量一览 / MW日明细 / IPRAN日明细 / 链路清单 / 说明。</p>"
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
            result["error"] = email_result.get("error") or "邮件发送失败"
    else:
        result["email"] = {"success": True, "skipped": True, "reason": "send_email=False（仅生成附件）"}
    _cleanup_old(root, now)
    logger.info("[LINK-REPORT] task done success=%s excel=%s available=%s/%s",
                result["success"], excel, s["available_links"], s["total_links"])
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MW/IPRAN/DWDM 链路最近 7 个完整自然日日报（Excel + 邮件）")
    parser.add_argument("--end-date", help="截止日 YYYY-MM-DD（含）；缺省=UTC 昨天")
    parser.add_argument("--no-send", action="store_true", help="只生成附件、不发送邮件（手工核对）")
    parser.add_argument("--to", help="临时覆盖主送（分号分隔）；缺省走 Settings → 邮件收件人")
    parser.add_argument("--cc", help="临时覆盖抄送；缺省走 Settings → 邮件收件人")
    parser.add_argument("--output-dir", help="临时输出根目录（缺省 data/transmission_link_report）")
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
