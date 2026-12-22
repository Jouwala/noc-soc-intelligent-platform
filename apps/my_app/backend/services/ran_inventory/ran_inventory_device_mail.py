# -*- coding: utf-8 -*-
"""RAN 资产台账「按设备」：导出 Excel + 截图 + 邮件。

与页面 `?page=ran_inventory` 下方「资产台账明细（按设备）」同一口径，
但**邮件固定只发 Online 网元**（页面工具栏的状态筛选可切到全部 / Disconnect）：
  · 只统计在线网元（connectionState = 1）；
  · 状态列与页面一致（online → Online，disconnect → Disconnect）；邮件固定只发
    Online，所以附件与截图里的状态列均为 Online；
  · 板卡 / 射频 / 天馈各按 vendorunittypename 一列一个细型号；
  · 站点 ID = 网元 nbiId（显示名括号里的数字）；
  · Site Type / 2G-5G Capacity 由 `ran_inventory_site_capacity.py` 按站点名从
    eflow_site 与四张 NGI 小区表补进 payload，取不到写 `-`；
  · BP 只收细型号名含 BP 的板卡，其余板卡进 BBU Other，RRU 仍是射频；
    三列都把型号压成 `数量*型号+…`。
Excel 与页面导出 `RAN_Asset_By_Device` 同列同序（含状态列、两层表头与分组配色）。
截图只画到 RRU 列（站点 → RRU，含状态列），取第一页 20 行；完整数据在附件 Excel。

发信走项目统一的 `email_reports/owa_mail_report.py`（EWS），内嵌 PNG + 附带 xlsx。
收件人：Settings → 邮件收件人 → 「RAN 资产台账按设备邮件」（key 见下），
未保存时回退默认 dong.xinmin@zte.com.cn。

调度：task_id = ran_inventory_device_email，default_cron = 30 4 * * *（资产表 04:00 刷新之后）。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from backend.services.ran_inventory import ran_inventory_service as svc

logger = logging.getLogger("ran_inventory_device_mail")

# 本文件在 backend/services/ran_inventory/ 下，向上 4 层才是 apps/my_app
MY_APP_DIR = Path(__file__).resolve().parents[3]
EMAIL_REPORTS_DIR = MY_APP_DIR / "email_reports"
OUTPUT_DIR = MY_APP_DIR / "TMP" / "ran_inventory_device_mail"

EMAIL_GROUP_KEY = "ran_inventory_device_email"
TASK_ID = "ran_inventory_device_email"
SUBJECT_PREFIX = "RAN 资产台账明细（按设备）"

_SUBPROCESS_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_MANAGED_VENV_PY = os.environ.get("MY_APP_REPORT_PY") or sys.executable

# 截图只到 RRU 列（站点 → RRU），列宽单位 px
SHOT_COLS = [
    ("站点", 140),
    ("状态", 64),
    ("站点 ID", 72),
    ("Site Type", 66),
    ("2G Capacity", 104),
    ("3G Capacity", 116),
    ("4G Capacity", 170),
    ("5G Capacity", 108),
    ("网元类型", 62),
    ("管理 IP", 104),
    ("硬件", 48),
    ("板卡", 48),
    ("射频", 48),
    ("天馈", 48),
    ("BP", 240),
    ("BBU Other", 240),
    ("RRU", 240),
]
SHOT_ROWS = 20

# 与页面/B 端导出同色：板卡青 / 射频蓝 / 天馈靛
CAT_COLOR = {
    "pack": {"fill": "0D9488", "font": "FFFFFF", "light": "CCFBF1", "lightFont": "115E59", "label": "板卡型号"},
    "RRU": {"fill": "0E7490", "font": "FFFFFF", "light": "DBEAFE", "lightFont": "1E3A8A", "label": "射频型号"},
    "antenna": {"fill": "6366F1", "font": "FFFFFF", "light": "E0E7FF", "lightFont": "312E81", "label": "天馈型号"},
}
CAT_ORDER = ("pack", "RRU", "antenna")

BASE_COLS = [
    ("站点", 22), ("状态", 10), ("站点 ID", 12), ("Site Type", 12),
    ("2G Capacity", 18), ("3G Capacity", 22), ("4G Capacity", 30), ("5G Capacity", 18),
    ("网元类型", 10), ("管理 IP", 16), ("硬件", 8),
    ("板卡", 8), ("射频", 8), ("天馈", 8), ("BP", 36), ("BBU Other", 36), ("RRU", 44),
]
TAIL_COLS = [("光模块", 10), ("NE 软件版本", 20), ("首台投产", 12), ("机龄", 8)]

HEADER_FILL = "2F5496"
TITLE_COLOR = "1F3864"
SUB_COLOR = "808080"
TOTAL_FILL = "D6DCE4"
ZEBRA_FILL = "F2F2F2"
BORDER_COLOR = "B4C6E7"


# ---------------------------------------------------------------- 数据
def name_is_bp(name: str) -> bool:
    """细型号名含 BP（不区分大小写）才进 BP 列，如 VBPe3p / BPK_d / UBPG3。

    与前端 `ranInventoryDevices.ts` 的 `isBpDeviceName()` 同一口径。
    """
    return "BP" in (name or "").upper()


def _summary(dm: dict[int, int], defs: list, cat: str, pick: str = "all") -> str:
    """`1*VBPe1p+1*VBPe3p`：按台数降序、型号名升序。

    pick: all 不按名字拆；bp 只留名字含 BP；other 只留名字不含 BP（BBU Other）。
    """
    items = []
    for idx, n in dm.items():
        if not n:
            continue
        d = defs[idx]
        if (d.get("cat") or "pack") != cat:
            continue
        name = d.get("name") or f"#{idx}"
        has_bp = name_is_bp(name)
        if pick == "bp" and not has_bp:
            continue
        if pick == "other" and has_bp:
            continue
        items.append((name, n))
    items.sort(key=lambda x: (-x[1], x[0]))
    return "+".join(f"{n}*{name}" for name, n in items)


def _online_payload(payload: dict) -> dict:
    """邮件固定只发 Online：台账接口已返回全部状态，这里先按 state 收窄再生成附件。"""
    return {
        **payload,
        "ne": [r for r in (payload.get("ne") or []) if r.get("state") == "online"],
    }


def _state_text(state: str | None) -> str:
    """状态值文案与页面 `ranInv.state.*` 一致；未知值留空，不猜。"""
    return {"online": "Online", "disconnect": "Disconnect"}.get((state or "").strip(), "")


def _collect(payload: dict) -> tuple[list[dict], list[dict]]:
    """把台账 payload 摊成「一行一个网元」，并算出三组型号列。"""
    defs = payload.get("device_defs") or []
    nes = payload.get("ne") or []
    rows = []
    tally = {c: {} for c in CAT_ORDER}
    for r in nes:
        dm = {i: n for i, n in (r.get("dc") or [])}
        u = r.get("u") or {}
        row = {
            "site": r.get("site") or r.get("display") or "",
            "state": _state_text(r.get("state")),
            "site_id": r.get("nbi") or "",
            "site_type": r.get("site_type") or "-",
            "cap2g": r.get("cap2g") or "-",
            "cap3g": r.get("cap3g") or "-",
            "cap4g": r.get("cap4g") or "-",
            "cap5g": r.get("cap5g") or "-",
            "moc": r.get("moc") or "",
            "ip": r.get("ip") or "",
            "hw": r.get("hw") or 0,
            "pack": u.get("pack") or 0,
            "rru": u.get("RRU") or 0,
            "ant": u.get("antenna") or 0,
            "bp": _summary(dm, defs, "pack", "bp"),
            "bbu_other": _summary(dm, defs, "pack", "other"),
            "rru_txt": _summary(dm, defs, "RRU"),
            "opt": r.get("opt") or 0,
            "ver": (r.get("ver") or "").split("#")[0],
            "launch": r.get("launch") or "",
            "age": r.get("age"),
            "dm": dm,
        }
        rows.append(row)
        for idx, n in dm.items():
            cat = defs[idx].get("cat") or "pack"
            if cat in tally:
                tally[cat][idx] = tally[cat].get(idx, 0) + n
    groups = []
    for cat in CAT_ORDER:
        cols = [(idx, defs[idx].get("name") or f"#{idx}") for idx, n in tally[cat].items() if n > 0]
        cols.sort(key=lambda x: (-tally[cat][x[0]], x[1]))
        groups.append({"cat": cat, "cols": cols, "total": sum(tally[cat].values())})
    return rows, groups


# ---------------------------------------------------------------- Excel
def build_excel(payload: dict, path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows, groups = _collect(payload)
    wb = Workbook()
    ws = wb.active
    ws.title = "RAN_Asset_By_Device"

    border = Border(
        left=Side(style="thin", color=BORDER_COLOR),
        right=Side(style="thin", color=BORDER_COLOR),
        top=Side(style="thin", color=BORDER_COLOR),
        bottom=Side(style="thin", color=BORDER_COLOR),
    )
    body_font = Font(name="Calibri", size=10)
    head_font = Font(name="Calibri", size=11, bold=True, color="FFFFFFFF")

    ncols = len(BASE_COLS) + sum(len(g["cols"]) for g in groups) + len(TAIL_COLS)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    t = ws.cell(1, 1, f"RAN 资产台账明细（按设备，仅在线网元）")
    t.font = Font(name="Calibri", size=14, bold=True, color=TITLE_COLOR)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncols)
    s = ws.cell(2, 1, f"Generated: {datetime.now():%Y-%m-%d %H:%M}    |    网元 {len(rows)} 个"
                      f"    |    上游快照 {payload.get('snapshot') or '—'}")
    s.font = Font(name="Calibri", size=9, color=SUB_COLOR)

    # 第 3/4 行：两层表头。站点…RRU 各占两行，中间三组横向合并，末尾四列再占两行
    col = 1
    base_fill = PatternFill("solid", fgColor=HEADER_FILL)

    def _head(cell, text, fill, font):
        cell.value = text
        cell.fill = fill
        cell.font = font
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def _vmerge(c1, c2, text, fill, font):
        ws.merge_cells(start_row=3, start_column=c1, end_row=4, end_column=c2)
        _head(ws.cell(3, c1), text, fill, font)

    for name, width in BASE_COLS:
        _vmerge(col, col, name, base_fill, head_font)
        ws.column_dimensions[get_column_letter(col)].width = width
        col += 1

    for g in groups:
        c = CAT_COLOR[g["cat"]]
        if g["cols"]:
            span = len(g["cols"])
            ws.merge_cells(start_row=3, start_column=col, end_row=3, end_column=col + span - 1)
            _head(ws.cell(3, col), f"{c['label']} ({g['total']})",
                  PatternFill("solid", fgColor=c["fill"]), head_font)
            for idx, name in g["cols"]:
                cell = ws.cell(4, col)
                cell.value = name
                cell.fill = PatternFill("solid", fgColor=c["light"])
                cell.font = Font(name="Calibri", size=10, bold=True, color=c["lightFont"])
                cell.border = border
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                ws.column_dimensions[get_column_letter(col)].width = 15
                col += 1

    for name, width in TAIL_COLS:
        _vmerge(col, col, name, base_fill, head_font)
        ws.column_dimensions[get_column_letter(col)].width = width
        col += 1

    # 数据
    r = 5
    for i, row in enumerate(rows):
        vals = [row["site"], row["state"], row["site_id"], row["site_type"],
                row["cap2g"], row["cap3g"], row["cap4g"], row["cap5g"],
                row["moc"], row["ip"], row["hw"],
                row["pack"], row["rru"], row["ant"], row["bp"], row["bbu_other"],
                row["rru_txt"]]
        for g in groups:
            vals.extend(row["dm"].get(idx, 0) for idx, _ in g["cols"])
        vals.extend([row["opt"], row["ver"], row["launch"], row["age"] if row["age"] is not None else ""])
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(r, c, v)
            cell.font = body_font
            cell.border = border
            if i % 2 == 1:
                cell.fill = PatternFill("solid", fgColor=ZEBRA_FILL)
            if isinstance(v, (int, float)):
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
        r += 1

    # 合计行：站点 ID / Site Type / 四列容量 / BP / BBU Other / RRU 是文本，机龄不求平均，均留空
    total = ["合计", "", "", "", "", "", "", "", "", "",
             sum(x["hw"] for x in rows), sum(x["pack"] for x in rows),
             sum(x["rru"] for x in rows), sum(x["ant"] for x in rows), "", "", ""]
    for g in groups:
        total.extend(sum(x["dm"].get(idx, 0) for x in rows) for idx, _ in g["cols"])
    total.extend([sum(x["opt"] for x in rows), "", "", ""])
    for c, v in enumerate(total, start=1):
        cell = ws.cell(r, c, v)
        cell.font = Font(name="Calibri", size=11, bold=True, color=TITLE_COLOR)
        cell.fill = PatternFill("solid", fgColor=TOTAL_FILL)
        cell.border = border
        if isinstance(v, (int, float)):
            cell.number_format = "#,##0"
            cell.alignment = Alignment(horizontal="right", vertical="center")

    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:{get_column_letter(ncols)}{r}"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ---------------------------------------------------------------- 截图
def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ]
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _fit(draw, text: str, font, width: int, max_lines: int = 1) -> list[str]:
    """按宽度折行，最多 max_lines 行，末行加省略号。"""
    text = text or ""
    if not text:
        return [""]
    lines: list[str] = []
    rest = text
    for n in range(max_lines):
        if not rest:
            break
        lo, hi = 0, len(rest)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if draw.textlength(rest[:mid], font=font) <= width:
                lo = mid
            else:
                hi = mid - 1
        if lo >= len(rest):
            lines.append(rest)
            rest = ""
            break
        if n == max_lines - 1:
            cut = rest[:lo]
            while cut and draw.textlength(cut + "…", font=font) > width:
                cut = cut[:-1]
            lines.append(cut + "…")
            rest = ""
            break
        cut_at = max(rest.rfind("+", 0, lo + 1), rest.rfind(" ", 0, lo + 1))
        if cut_at <= 0:
            cut_at = lo
        lines.append(rest[:cut_at])
        rest = rest[cut_at:].lstrip("+ ")
    return lines[:max_lines]


def build_screenshot(payload: dict, path: Path, rows: int = SHOT_ROWS) -> Path:
    from PIL import Image, ImageDraw

    data, _groups = _collect(payload)
    pad = 12
    width = pad * 2 + sum(w for _, w in SHOT_COLS)
    title_h, head_h, row_h, foot_h = 36, 34, 48, 28
    shown = data[:rows]
    height = pad + title_h + head_h + len(shown) * row_h + foot_h + pad

    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    f_title = _font(15, bold=True)
    f_head = _font(11, bold=True)
    f_body = _font(10)
    f_foot = _font(9)

    x0, y = pad, pad
    draw.rectangle([x0, y, x0 + width - 2 * pad - 1, y + title_h - 1], fill="#F7FAFC")
    draw.text((x0 + 8, y + title_h // 2),
              f"RAN 资产台账明细（按设备） · {datetime.now():%Y-%m-%d} · "
              f"共 {len(data)} 个在线网元 · 截图前 {len(shown)} 行",
              font=f_title, fill="#1F3864", anchor="lm")
    y += title_h

    # 表头
    xs = []
    x = x0
    for name, w in SHOT_COLS:
        xs.append((x, w))
        draw.rectangle([x, y, x + w - 1, y + head_h - 1], fill="#2F5496", outline="#2F5496")
        draw.text((x + 6, y + head_h // 2), name, font=f_head, fill="white", anchor="lm")
        x += w
    y += head_h

    # 数据行
    right_align = {"硬件", "板卡", "射频", "天馈"}
    for i, row in enumerate(shown):
        vals = [row["site"], row["state"], row["site_id"], row["site_type"],
                row["cap2g"], row["cap3g"], row["cap4g"], row["cap5g"],
                row["moc"], row["ip"], str(row["hw"]),
                str(row["pack"]), str(row["rru"]), str(row["ant"]),
                row["bp"] or "—", row["bbu_other"] or "—", row["rru_txt"] or "—"]
        if i % 2 == 1:
            draw.rectangle([x0, y, x0 + width - 2 * pad - 1, y + row_h - 1], fill="#F2F2F2")
        for j, ((label, w), (cx, _)) in enumerate(zip(SHOT_COLS, xs)):
            text = vals[j]
            if label in right_align:
                draw.text((cx + w - 8, y + row_h // 2), text, font=f_body, fill="#16233b", anchor="rm")
            elif label in ("BP", "BBU Other", "RRU"):
                if label == "BP":
                    color = "#" + CAT_COLOR["pack"]["lightFont"]
                elif label == "RRU":
                    color = "#" + CAT_COLOR["RRU"]["lightFont"]
                else:
                    color = "#92400E"
                lines = _fit(draw, text, f_body, w - 12, 2)
                ly = y + row_h / 2 - (len(lines) - 1) * 6
                for k, line in enumerate(lines):
                    draw.text((cx + 6, ly + k * 13), line, font=f_body, fill=color, anchor="lm")
            else:
                line = _fit(draw, text, f_body, w - 12, 1)[0]
                draw.text((cx + 6, y + row_h // 2), line, font=f_body, fill="#16233b", anchor="lm")
        draw.line([(x0, y + row_h), (x0 + width - 2 * pad, y + row_h)], fill="#B4C6E7")
        y += row_h

    draw.text((x0 + 4, y + foot_h // 2),
              "截图只到 RRU 列；完整列（含板卡/射频/天馈细型号）见附件 Excel。只统计在线网元。",
              font=f_foot, fill="#808080", anchor="lm")
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


# ---------------------------------------------------------------- 发信
def _send_email(to_list: list[str], cc_list: list[str], subject: str, body: str,
                images: list[Path], excel: Path, run_dir: Path) -> dict:
    script = EMAIL_REPORTS_DIR / "owa_mail_report.py"
    if not script.is_file():
        return {"success": False, "error": f"邮件脚本不存在: {script}"}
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
    for img in images:
        cmd += ["--images", str(img)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, cwd=str(MY_APP_DIR), creationflags=_SUBPROCESS_FLAGS,
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "发送超时(>300s)"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc)}
    if proc.returncode == 0:
        return {"success": True, "message": (proc.stdout or "")[-500:]}
    return {"success": False, "error": (proc.stderr or proc.stdout or "")[-1500:]}


def _cleanup_old(keep_days: int = 14) -> None:
    try:
        import shutil
        cutoff = datetime.now().timestamp() - keep_days * 86400
        for d in OUTPUT_DIR.iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("清理旧运行目录失败: %s", exc)


def run_ran_inventory_device_email(to_override: str | None = None,
                                   cc_override: str | None = None) -> dict:
    """任务入口：取数 → Excel + 截图 → 发邮件。"""
    from backend.services.email.email_recipient_store import get_email_recipients

    to_arg, cc_arg = get_email_recipients(EMAIL_GROUP_KEY, to_override, cc_override)
    to_list = [a.strip() for a in (to_arg or "").split(";") if a.strip()]
    cc_list = [a.strip() for a in (cc_arg or "").split(";") if a.strip()]
    if not to_list:
        return {"success": False, "error": "收件人为空（Settings → 邮件收件人）"}

    payload = _online_payload(svc.ledger_payload(force=True))
    if payload.get("error"):
        return {"success": False, "error": f"台账取数失败: {payload['error']}"}
    rows = payload.get("ne") or []
    if not rows:
        return {"success": False, "error": "台账没有在线网元，拒绝发送空表"}

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = OUTPUT_DIR / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    day = datetime.now().strftime("%Y-%m-%d")
    excel = build_excel(payload, run_dir / f"RAN_Asset_By_Device_{day}.xlsx")
    png = build_screenshot(payload, run_dir / "RAN_Asset_By_Device_preview.png")

    subject = f"{SUBJECT_PREFIX} {day}（{len(rows)} 个在线网元）"
    body = (
        "<p>Dear Team,</p>"
        f"<p>附件是 RAN 资产台账「按设备」明细，共 <b>{len(rows)}</b> 个在线网元，"
        f"上游快照 <b>{payload.get('snapshot') or '—'}</b>。</p>"
        "<p>Excel 与页面导出 <b>RAN_Asset_By_Device</b> 同列：站点 / 状态 / 站点 ID / "
        "Site Type / 2G-5G Capacity → BP / BBU Other / RRU 摘要 → "
        "板卡 / 射频 / 天馈细型号（一列一个型号）→ 光模块 / 版本 / 投产 / 机龄。"
        "BP 只收细型号名含 BP 的板卡，其余板卡在 BBU Other；"
        "三列都是 <code>数量*型号+…</code>，例如 BP 为 <code>1*VBPe1p+1*VBPe3p</code>。"
        "邮件固定只发 Online 网元，状态列均为 Online。</p>"
        "<p>下方截图只到 RRU 列，且只截第一页 "
        f"{min(SHOT_ROWS, len(rows))} 行；完整数据看附件。</p>"
        "<!-- inline images inserted here -->"
        "<br><p>Best regards,<br>ZTENOC OLR</p>"
    )
    result = _send_email(to_list, cc_list, subject, body, [png], excel, run_dir)
    result.update({
        "task_id": TASK_ID,
        "rows": len(rows),
        "snapshot": payload.get("snapshot") or "",
        "excel": str(excel),
        "screenshot": str(png),
        "to": to_list,
        "cc": cc_list,
    })
    _cleanup_old()
    logger.info("按设备台账邮件完成: success=%s rows=%d", result.get("success"), len(rows))
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    print(run_ran_inventory_device_email())
