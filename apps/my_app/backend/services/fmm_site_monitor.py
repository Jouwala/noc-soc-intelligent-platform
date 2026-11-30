# -*- coding: utf-8 -*-
"""FMM 站点监控：每小时拉实时告警 + 15 分钟 CSFB 指标，按扇区出图发到 WhatsApp。

上游是 ZTE UME（默认 10.100.27.88:28001，凭据分组 ``fmm_ume``）。
告警走 ``/api/fm-active/v1/activealarms/table``，空列表即「当前无告警」。
指标走 ``/api/pm-analysis/v2/history``，粒度 900 秒，只查登记的那一个 ITBBU 网元。
``E-UTRAN FDD Cell Name``（列 id ``CUEUtranCellFDDLTE``）末尾的连续数字是 SectorID
（``Redlight-S0`` → 0，``Redlight-S10`` → 10，不能只取最后一位，否则 S10 会并进扇区 0）。
同一扇区的小区画在一张图里。
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("fmm_site_monitor")

HOST = os.environ.get("FMM_UME_HOST", "10.100.27.88")
PORT = int(os.environ.get("FMM_UME_PORT", "28001"))
ME_ID = os.environ.get("FMM_UME_ME_ID", "83c1cbf9-8bc7-4d90-b828-b04a5627cb1b")
WA_GROUP = os.environ.get("FMM_WA_GROUP", "FMM Site Monitor")
LOOKBACK_HOURS = int(os.environ.get("FMM_LOOKBACK_HOURS", "24"))
GR = "900"

# (指标 id, 短标题, 是否百分比)
METRICS: Tuple[Tuple[str, str, bool], ...] = (
    ("1795600569312", "CSFB成功率", True),
    ("C373220646", "Mt接入释放", False),
    ("C373220644", "Mt接入尝试", False),
    ("C373220655", "其他释放", False),
    ("C373220652", "修改成功后释放", False),
    ("C373220653", "其他尝试", False),
    ("C373220650", "上下文修改尝试", False),
    ("C373220649", "Mo释放", False),
    ("C373220647", "Mo尝试", False),
)

COL_BEGIN = "begintime"
COL_CELL = "CUEUtranCellFDDLTE"
COL_ME = "me"
HISTORY_PATH = "/api/pm-analysis/v2/history"
PAGE_PATH = "/api/pm-analysis/v1/history/page"
ALARM_PATH = "/api/fm-active/v1/activealarms/table"
POLL_INTERVAL = 5
POLL_MAX = 36
PAGE_ROWS = 5000

_OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "fmm_site_monitor"

_SSL = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE
try:
    _SSL.set_ciphers("ALL:@SECLEVEL=0")
except ssl.SSLError:
    pass

_SEVERITY = {1: "Critical", 2: "Major", 3: "Minor", 4: "Warning"}


class FmmMonitorError(RuntimeError):
    """上游取数或出图失败。发送失败不走这个异常，用返回值 success=False。"""


def sector_id(cell_name: str) -> str:
    """小区名末尾的连续数字即 SectorID。没有数字时归到「?」，不编造 0。"""
    matched = re.search(r"(\d+)\s*$", cell_name or "")
    return matched.group(1) if matched else "?"


def _credentials() -> Tuple[str, str]:
    from backend.services.credential.credential_store import get_credential

    user, secret = get_credential("fmm_ume")
    if not user or not secret:
        raise FmmMonitorError("凭据分组 fmm_ume 没有用户名或口令")
    return user, secret


def _login(force: bool = False) -> Dict[str, str]:
    from backend.services.auth_manager import get_auth

    user, secret = _credentials()
    auth = get_auth(HOST, PORT, user, secret, probe=None, force_refresh=force)
    if not auth or not auth.get("cookie"):
        raise FmmMonitorError(f"登录 {HOST}:{PORT} 失败")
    return auth


def _headers(auth: Dict[str, str]) -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "identity",
        "Cookie": auth["cookie"],
        "X-Requested-With": "XMLHttpRequest",
        "language-option": "en-US",
        "timeZoneInfo": "Default,Atlantic/Reykjavik,",
        "Referer": f"https://{HOST}:{PORT}/uportal/framework/default.html",
    }
    token = auth.get("forgery_token") or ""
    if token:
        headers["forgerydefense"] = token
    return headers


def _post(auth: Dict[str, str], path: str, body: dict) -> Tuple[int, dict]:
    payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
    headers = _headers(auth)
    headers["Content-Length"] = str(len(payload))
    last: Optional[Exception] = None
    for attempt in (1, 2, 3):
        conn = http.client.HTTPSConnection(HOST, PORT, context=_SSL, timeout=180)
        try:
            conn.request("POST", path, body=payload, headers=headers)
            resp = conn.getresponse()
            text = resp.read().decode("utf-8", "replace")
            status = resp.status
        except (http.client.HTTPException, OSError) as exc:
            last = exc
            time.sleep(1.5)
            continue
        finally:
            conn.close()
        if status == 401:
            return status, {}
        if status != 200:
            if attempt == 3 or "0001610001" in text:
                raise FmmMonitorError(f"{path} HTTP {status}: {text[:240]}")
            time.sleep(4 * attempt)
            continue
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise FmmMonitorError(f"{path} 返回非 JSON：{text[:200]}") from exc
        if not isinstance(data, dict):
            raise FmmMonitorError(f"{path} 返回的不是对象")
        return status, data
    raise FmmMonitorError(f"{path} 请求失败：{last}")


def _post_authed(path: str, body: dict) -> dict:
    auth = _login(False)
    status, data = _post(auth, path, body)
    if status == 401:
        auth = _login(True)
        status, data = _post(auth, path, body)
    if status != 200:
        raise FmmMonitorError(f"{path} 会话失效后仍无法访问")
    return data


def _alarm_line(raw: Dict[str, Any]) -> str:
    name = str(raw.get("codename") or raw.get("alarmcodename") or raw.get("alarmtitle") or "alarm")
    sev = raw.get("perceivedseverityname") or _SEVERITY.get(raw.get("perceivedseverity")) or ""
    me = str(raw.get("mename") or raw.get("positionname") or raw.get("position") or "")
    raised = raw.get("alarmraisedtime") or raw.get("servertime") or ""
    if isinstance(raised, (int, float)) and raised > 1_000_000_000_000:
        raised = datetime.fromtimestamp(raised / 1000, timezone.utc).strftime("%m-%d %H:%M")
    elif isinstance(raised, (int, float)) and raised > 1_000_000_000:
        raised = datetime.fromtimestamp(raised, timezone.utc).strftime("%m-%d %H:%M")
    bits = [str(sev), name, me, str(raised)]
    return " | ".join(b for b in bits if b and b != "None")


def fetch_alarms() -> Tuple[int, List[str]]:
    """当前告警。totalcount=0 或列表为空都表示没有告警。"""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    condition = {
        "ackstates": [1, 2],
        "severities": [1, 2, 3, 4],
        "visibles": [1],
        "timezonetype": 0,
        "sortinfo": {"sortdirection": 0, "sortfield": "servertime", "combinesortinfos": []},
        "extensionconds": {"maintainstatus": {"valuelist": ["0"], "filtertype": 1}},
        "querymetype": 2,
    }
    lines: List[str] = []
    total = 0
    page = 1
    while page <= 20:
        body = {"timestamp": now, "condition": condition, "pagesize": 200, "page": page}
        data = _post_authed(ALARM_PATH, body)
        total = int(data.get("totalcount") or 0)
        alarms = data.get("alarms") or []
        if not isinstance(alarms, list) or not alarms:
            break
        for item in alarms:
            if isinstance(item, dict):
                lines.append(_alarm_line(item))
        if len(lines) >= total or len(alarms) < 200:
            break
        page += 1
    if total == 0:
        lines = []
    return total, lines


def _window(now: Optional[datetime] = None) -> Tuple[datetime, datetime]:
    end = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    return end - timedelta(hours=LOOKBACK_HOURS), end


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _pm_payload(start: datetime, end: datetime) -> dict:
    items = [m[0] for m in METRICS]
    n = len(items)
    return {
        "arraycounterinfos": [], "datatype": 0, "displaymode": 0,
        "favoriteconditionname": "CSFB", "gr": GR,
        "groupattributetype": 0, "groupbygroup": False, "groupbyplmn": False,
        "grouptype": 0, "items": items,
        "itemsposition": [0] * n, "itemsposition1": [0] * n,
        "motid": "CUEUtranCellFDDLTE", "nfctid": "ITBBU",
        "plmnpdfdisplaymode": False, "queryallbusiness": False,
        "showbusinesscolumn": True, "showintegrity": False,
        "straightquery": False, "versiondatacompare": False, "needdeployfilter": False,
        "timeinfo": {
            "mode": 1, "start": _iso_z(start), "end": _iso_z(end),
            # relative=-1 时这台 UME 的同类查询只回第一个时间片，-7 才能铺满窗口。
            "relative": -7, "timezonetype": "1",
            "clienttimezone": "Atlantic/Reykjavik", "showtimezoneoffset": False,
            "querylongtime": {"type": 3, "value": 1},
            "timespanfilter": "00:00:00-24:00:00",
            "dayfiltertype": 0, "dayinmonthfilter": "1" * 31,
        },
        "indexfillingtype": "zeroDenominator", "thresholdinfos": [],
        "templatetype": 0, "filterlayer": "me",
        "grouplayer": "me,ENBCUCPFunction,CULTE,CUEUtranCellFDDLTE",
        "containvcell": 0, "resfilterattribute": "",
        "uilocations": [{"haslogicmoc": False, "id": ME_ID, "moc": "ITBBU", "model": "ranme"}],
        "reslocation": [], "inexistenceres": False,
        "firstDayOfWeek": 7, "iswireless": True, "hidehistorystopbutton": True,
        "opencustomizehistoryexport": False, "opentemplatecustomcolumn": False,
        "invaliditems": [],
    }


def _parse_num(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "")
    if not text or text.lower() in {"null", "none", "-", "--", "nan"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def fetch_pm(start: datetime, end: datetime) -> Tuple[str, List[dict]]:
    """返回 (网元名, 点列表)。点：begin/cell/sector/values。"""
    auth = _login(False)
    status, created = _post(auth, HISTORY_PATH, _pm_payload(start, end))
    if status == 401:
        auth = _login(True)
        status, created = _post(auth, HISTORY_PATH, _pm_payload(start, end))
    if status != 200:
        raise FmmMonitorError("性能查询会话失效")
    qid = created.get("queryid")
    if not qid:
        raise FmmMonitorError(f"创建性能查询失败：{str(created)[:200]}")
    col_ids = [str(c.get("id")) for c in created.get("columns") or []]
    missing = [m[0] for m in METRICS if m[0] not in col_ids]
    if missing or COL_CELL not in col_ids or COL_BEGIN not in col_ids:
        raise FmmMonitorError(f"性能查询缺列 {missing or [COL_CELL, COL_BEGIN]}，实际={col_ids}")
    idx = {cid: i for i, cid in enumerate(col_ids)}

    ready = None
    for _ in range(POLL_MAX):
        _, page = _post(auth, PAGE_PATH, {
            "type": 1, "queryfilters": [], "pagesize": 5, "page": 1,
            "queryid": qid, "pagesortfields": [],
        })
        if page.get("querystate") == 1 or (page.get("progress") or 0) >= 100:
            ready = page
            break
        time.sleep(POLL_INTERVAL)
    if ready is None:
        raise FmmMonitorError(f"性能查询 {qid} 超时未就绪")

    total = int(ready.get("totalcount") or 0)
    points: List[dict] = []
    site = ""
    page_no = 1
    seen = 0
    while True:
        _, page = _post(auth, PAGE_PATH, {
            "type": 1, "queryfilters": [], "pagesize": PAGE_ROWS,
            "page": page_no, "queryid": qid, "pagesortfields": [],
        })
        if page.get("cuthappened"):
            raise FmmMonitorError(f"性能数据被截断（total={total}）")
        rows = page.get("rows") or []
        if not rows:
            break
        for row in rows:
            values = row.get("values") or []
            if len(values) <= max(idx.values()):
                continue
            cell = str(values[idx[COL_CELL]] or "").replace("\xa0", " ").strip()
            if not cell:
                continue
            if not site and COL_ME in idx:
                site = str(values[idx[COL_ME]] or "").strip()
            metric_values = {m[0]: _parse_num(values[idx[m[0]]]) for m in METRICS}
            points.append({
                "begin": str(values[idx[COL_BEGIN]]),
                "cell": cell,
                "sector": sector_id(cell),
                "values": metric_values,
            })
        seen += len(rows)
        if len(rows) < PAGE_ROWS or seen >= total:
            break
        page_no += 1
    return site or ME_ID, points


def _alarm_text(total: int, lines: List[str]) -> str:
    if total <= 0 or not lines:
        return "当前没有实时告警。"
    head = f"当前实时告警 {total} 条："
    shown = lines[:12]
    body = "\n".join(f"- {line}" for line in shown)
    more = f"\n… 另有 {total - len(shown)} 条未列出" if total > len(shown) else ""
    return head + "\n" + body + more


def render_charts(site: str, points: List[dict], start: datetime, end: datetime,
                  alarm_text: str) -> List[Tuple[Path, str]]:
    """每个扇区一张图。返回 (路径, WhatsApp 备注)。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in _OUT_DIR.glob("sector_*.png"):
        try:
            old.unlink()
        except OSError:
            logger.warning("删除旧图失败：%s", old)

    grouped: Dict[str, Dict[str, Dict[str, Dict[str, Optional[float]]]]] = {}
    for pt in points:
        grouped.setdefault(pt["sector"], {}).setdefault(pt["cell"], {})[pt["begin"]] = pt["values"]

    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    window = f"{start.strftime('%m-%d %H:%M')}–{end.strftime('%m-%d %H:%M')} UTC"
    outputs: List[Tuple[Path, str]] = []
    if not grouped:
        path = _OUT_DIR / f"sector_empty_{stamp}.png"
        fig, ax = plt.subplots(figsize=(10, 3.2))
        ax.axis("off")
        ax.set_title(f"FMM Site Monitor  {site}", loc="left")
        ax.text(0.01, 0.55, f"{window}\n15 分钟粒度没有返回小区数据。\n\n{alarm_text}",
                va="top", fontsize=11, family="Microsoft YaHei")
        fig.tight_layout()
        fig.savefig(path, dpi=120)
        plt.close(fig)
        return [(path, f"FMM Site Monitor\n{site}\n{alarm_text}")]

    for sector in sorted(grouped):
        cells = grouped[sector]
        path = _OUT_DIR / f"sector_{sector}_{stamp}.png"
        fig, axes = plt.subplots(3, 3, figsize=(14, 9), sharex=True)
        fig.suptitle(f"FMM {site}   Sector {sector}   {window}   15 min", fontsize=13)
        for ax, (item_id, title, is_pct) in zip(axes.ravel(), METRICS):
            for cell, series in sorted(cells.items()):
                times = sorted(series)
                ys = [series[t].get(item_id) for t in times]
                xs = [datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S") for t in times]
                ax.plot(xs, ys, marker="o", markersize=2.5, linewidth=1.2, label=cell)
            ax.set_title(title, fontsize=10)
            ax.grid(True, alpha=0.3)
            if is_pct:
                ax.set_ylabel("%")
            ax.tick_params(axis="x", labelrotation=30, labelsize=7)
        handles, labels = axes.ravel()[0].get_legend_handles_labels()
        if handles:
            fig.legend(handles, labels, loc="lower center", ncol=min(4, len(labels)), fontsize=8)
        fig.tight_layout(rect=(0, 0.06, 1, 0.96))
        fig.savefig(path, dpi=110)
        plt.close(fig)
        caption = f"FMM Site Monitor\n{site}  Sector {sector}\n{window}\n{alarm_text}"
        outputs.append((path, caption))
    return outputs


def _send(images: List[Tuple[Path, str]]) -> dict:
    from backend.services.whatsapp.whatsapp_dispatch import send_with_fallback

    # notify.js 单作业图片配额默认 8。扇区最多 10 个数字，超出就分批，避免静默截断。
    sent_groups: List[str] = []
    errors: List[str] = []
    channel = None
    # notify.js 图片配额默认 6；按 6 张分批，避免第 7 张被静默丢掉。
    for offset in range(0, len(images), 6):
        batch = images[offset:offset + 6]
        result = send_with_fallback(
            files=[],
            photos=[str(p) for p, _ in batch],
            captions=[cap for _, cap in batch],
            groups=[WA_GROUP],
        )
        channel = result.get("channel") or channel
        if result.get("success"):
            sent_groups.extend(result.get("groups_sent") or [WA_GROUP])
        else:
            errors.extend(str(e) for e in (result.get("errors") or ["发送未确认"]))
    return {"ok": not errors, "channel": channel, "groups_sent": sent_groups, "errors": errors}


def run_fmm_site_monitor() -> Dict[str, Any]:
    """任务入口。告警为空会明确写成「没有告警」，再附上按扇区的 15 分钟曲线。"""
    start, end = _window()
    total, lines = fetch_alarms()
    text = _alarm_text(total, lines)
    site, points = fetch_pm(start, end)
    images = render_charts(site, points, start, end, text)
    sent = _send(images)
    sectors = sorted({pt["sector"] for pt in points})
    logger.info("[FMM] alarms=%s points=%s sectors=%s send=%s",
                total, len(points), sectors, sent.get("ok"))
    return {
        "success": bool(sent.get("ok")),
        "message": text if sent.get("ok") else "; ".join(sent.get("errors") or ["WhatsApp 未确认"]),
        "alarm_count": total,
        "no_alarm": total <= 0,
        "site": site,
        "points": len(points),
        "sectors": sectors,
        "images": [str(p) for p, _ in images],
        "channel": sent.get("channel"),
        "groups_sent": sent.get("groups_sent") or [],
        "errors": sent.get("errors") or [],
        "window": [_iso_z(start), _iso_z(end)],
    }
