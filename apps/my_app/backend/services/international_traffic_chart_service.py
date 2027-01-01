# -*- coding: utf-8 -*-
"""International Traffic by Trunk 图表邮件（参考 MTN MOU Daily Traffic）。

数据源：本机 PG ``cn_kpi."International_Traffic"``（由外部
``international_traffic_hourly.py`` 从 OSS CSV 过滤入库）。与页面
``?page=international_traffic_by_trunk`` 共用 ``international_traffic_service.fetch_traffic``，
保证两边逐点同数。

按 by KPI 视图出图：每个 MO Location 一张图，每条线 = 一个指标。经项目统一 EWS
邮件脚本（email_reports/owa_mail_report.py）内嵌图片发送。

主题：``International Traffic by Trunk Daily Traffic <YYYY-MM-DD>``（按要求在末尾附带日期）。
收件人：Settings → 邮件收件人 → key=international_traffic_by_trunk_email，
未保存时回退 dong.xinmin@zte.com.cn。

调度：task_id = international_traffic_by_trunk_email，default_cron = 0 7 * * *
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import MaxNLocator

from backend.services.international_traffic_service import METRICS, fetch_traffic
from backend.services.mou_chart_common import (
    BG_COLOR,
    GRID_COLOR,
    INLINE_IMAGES_PLACEHOLDER,
    TEXT_COLOR,
    TITLE_COLOR,
    cleanup_old_run_dirs,
    compact_number,
    safe_savefig,
)

_SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

logger = logging.getLogger("international_traffic_chart_service")

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception as exc:  # noqa: BLE001
    logger.debug("设置 stdout 编码失败: %s", exc)

MY_APP_DIR = Path(__file__).resolve().parent.parent.parent
OUTPUT_DIR = MY_APP_DIR / "TMP" / "international_traffic_charts"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

EMAIL_REPORTS_DIR = MY_APP_DIR / "email_reports"
_MANAGED_VENV_PY = os.environ.get("MY_APP_REPORT_PY") or sys.executable

SUBJECT_BASE = "International Traffic by Trunk Daily Traffic"
EMAIL_GROUP_KEY = "international_traffic_by_trunk_email"
DISPLAY_DAYS = 7


def _dataframe(payload: Dict) -> pd.DataFrame:
    rows = payload.get("rows") or []
    cols = ["Start Time", "MO Location"] + METRICS
    df = pd.DataFrame(rows, columns=cols)
    if df.empty:
        return df
    df["Start Time"] = pd.to_datetime(df["Start Time"], errors="coerce")
    df = df.dropna(subset=["Start Time"])
    for m in METRICS:
        df[m] = pd.to_numeric(df[m], errors="coerce")
    return df.sort_values(["Start Time", "MO Location"]).reset_index(drop=True)


def _plot_mo(df: pd.DataFrame, mo: str, out_path: Path) -> Optional[Path]:
    """按 by KPI 视图画一个 MO Location：x=时间，每条线=一个指标。

    缺失小时的值为 NaN，并在折线/面积填充上保持断口（不跨空白强行连线）。
    """
    sub = df[df["MO Location"].astype(str) == str(mo)]
    if sub.empty:
        logger.warning("无 %s 数据，跳过出图", mo)
        return None
    # 连续小时轴：即使某个整小时全网无数据，也要保留该刻并显示空白
    all_times = pd.date_range(df["Start Time"].min(), df["Start Time"].max(), freq="h")
    pivot = (sub.pivot_table(index="Start Time", values=list(METRICS), aggfunc="mean")
             .sort_index().reindex(all_times))
    available = [m for m in METRICS if m in pivot.columns and pivot[m].notna().any()]
    if pivot.empty or not available:
        return None
    colors = list(plt.get_cmap("tab20").colors) + list(plt.get_cmap("tab20b").colors)
    fig, ax = plt.subplots(figsize=(13, 6))
    ax.set_facecolor(BG_COLOR)
    fig.patch.set_facecolor(BG_COLOR)
    for i, metric in enumerate(available):
        color = colors[i % len(colors)]
        series = pivot[metric]
        mask = series.notna()
        ax.plot(pivot.index, series, linewidth=1.6, color=color, label=metric)
        # 与 MTN MOU Daily Traffic 的 plot_series 同款面积图：折线下方填充半透明面积
        # 缺失小时不填充，保留空白断口
        ax.fill_between(pivot.index, series.fillna(0), color=color, alpha=0.12, where=mask)
    ax.set_title(f"{mo} (Hourly, by KPI)", fontsize=13,
                 fontweight="bold", color=TITLE_COLOR, pad=12)
    ax.set_ylabel("Value", fontsize=9, color=TEXT_COLOR)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(compact_number))
    ax.grid(axis="y", linestyle="--", color=GRID_COLOR, linewidth=0.6, alpha=0.6)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_color("#B0B0B0")
        spine.set_linewidth(0.5)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=12))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
    ax.tick_params(axis="both", labelsize=8)
    for label in ax.get_xticklabels():
        label.set_rotation(30)
        label.set_ha("right")
    ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5), fontsize=7,
              frameon=False, title="Metric", title_fontsize=8)
    plt.tight_layout()
    final_path = safe_savefig(fig, out_path)
    plt.close(fig)
    logger.info("图表已保存: %s", Path(final_path).name)
    return Path(final_path)


def _summary_table(df: pd.DataFrame) -> str:
    cells = []
    for m in METRICS:
        total = float(pd.to_numeric(df[m], errors="coerce").fillna(0).sum())
        cells.append(f"<tr><td>{m}</td><td align='right'>{total:,.2f}</td></tr>")
    return (
        "<table border='1' cellspacing='0' cellpadding='6' "
        "style='border-collapse:collapse;font-family:Segoe UI,Arial;font-size:12px'>"
        "<thead><tr style='background:#2F5496;color:#fff'>"
        "<th>Metric</th><th>Total (window)</th></tr></thead><tbody>"
        + "".join(cells) + "</tbody></table>"
    )


def _send_email(to: List[str], cc: List[str], subject: str, body: str,
                inline_images: List[Path], data_dir: Path) -> dict:
    """经统一 EWS 邮件脚本发送（内嵌图片，不带 Excel）。"""
    script = EMAIL_REPORTS_DIR / "owa_mail_report.py"
    if not script.is_file():
        return {"success": False, "error": f"邮件脚本不存在: {script}"}
    cmd = [
        _MANAGED_VENV_PY, str(script),
        "--data-dir", str(data_dir),
        "--email-dir", str(EMAIL_REPORTS_DIR),
        "--no-excel",
        "--subject", subject,
        "--body", body,
        "--html",
        "--to", ";".join(to),
        "--cc", ";".join(cc) if cc else "",
    ]
    for img in inline_images:
        cmd += ["--images", str(img)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, cwd=str(MY_APP_DIR), creationflags=_SUBPROCESS_FLAGS,
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "发送超时"}
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": str(e)}
    if proc.returncode == 0:
        return {"success": True, "message": (proc.stdout or "")[-500:]}
    return {"success": False, "error": (proc.stderr or proc.stdout or "")[-1000:]}


def run_international_traffic_email(to_override: Optional[str] = None,
                                    cc_override: Optional[str] = None) -> dict:
    """主入口：取数 → 每个 MO Location 一张 by KPI 图 → 发邮件。"""
    t0 = time.perf_counter()
    from backend.services.email.email_recipient_store import get_email_recipients

    to_arg, cc_arg = get_email_recipients(EMAIL_GROUP_KEY, to_override, cc_override)
    to_list = [a.strip() for a in (to_arg or "").split(";") if a.strip()]
    cc_list = [a.strip() for a in (cc_arg or "").split(";") if a.strip()]
    if not to_list:
        return {"success": False, "error": "收件人为空（Settings → 邮件收件人）"}
    logger.info("收件人: %d 主送, %d 抄送", len(to_list), len(cc_list))

    payload = fetch_traffic(days=DISPLAY_DAYS)
    df = _dataframe(payload)
    if df.empty:
        return {"success": False, "error": "cn_kpi.International_Traffic 无可用数据"}

    run_dir = OUTPUT_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    charts: List[Path] = []
    mo_names = sorted({str(m) for m in df["MO Location"].dropna()})
    for i, mo in enumerate(mo_names, 1):
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", mo).strip("_") or "MO"
        p = _plot_mo(df, mo, run_dir / f"{i:02d}_{safe_name}.png")
        if p:
            charts.append(p)
    if not charts:
        return {"success": False, "error": "没有生成任何图表，跳过发送"}

    meta = payload.get("meta") or {}
    first = df["Start Time"].min().strftime("%Y-%m-%d %H:%M")
    last = df["Start Time"].max().strftime("%Y-%m-%d %H:%M")
    subject = f"{SUBJECT_BASE} {datetime.now():%Y-%m-%d}"
    body = (
        "<p>Dear Team,</p>"
        f"<p>Please find the International Traffic by Trunk hourly charts for "
        f"<b>{meta.get('start')}</b> ~ <b>{meta.get('end')}</b> "
        f"(latest data point: <b>{last}</b>). Only rows whose MO Location metrics are all "
        f"non-zero are included ({meta.get('mo_count')} MO Locations, "
        f"{meta.get('row_count')} hourly rows).</p>"
        "<p>This email uses the <b>by KPI</b> view: one chart per MO Location, "
        "and each line represents one metric. Totals over the window (all MO Locations):</p>"
        + _summary_table(df)
        + INLINE_IMAGES_PLACEHOLDER
        + "<br><p>Best regards,<br>ZTENOC OLR</p>"
    )
    result = _send_email(to_list, cc_list, subject, body, charts, run_dir)
    result.update({
        "charts_generated": len(charts),
        "rows": len(df),
        "mo_count": meta.get("mo_count"),
        "window": f"{first} ~ {last}",
        "subject": subject,
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    })
    cleanup_old_run_dirs(OUTPUT_DIR, keep_days=14)
    logger.info("任务完成: %s", result)
    return result


def run_international_traffic_chart_email() -> dict:
    """供 Task Manager 调用的入口。"""
    logger.info("开始 International Traffic by Trunk 图表邮件任务")
    try:
        return run_international_traffic_email()
    except Exception as e:  # noqa: BLE001
        logger.error("任务异常: %s", e, exc_info=True)
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    print(run_international_traffic_chart_email())
