# -*- coding: utf-8 -*-
"""FMM 站点监控：每小时拉实时告警 + 15 分钟 CSFB 指标，按扇区出图发到 WhatsApp。

上游是 ZTE UME（默认 10.100.27.88:28001，凭据分组 ``fmm_ume``）。
告警走两条接口：
  * ``/api/fm-active/v1/activealarms/table`` —— **当前仍挂着**的实时告警（空列表 = 当前无告警）；
  * ``/api/fm-history/v1/hisalarms/pageinfo`` —— **本窗口内新发生**的历史告警，按
    ``alarmraisedtime`` 毫秒时间窗过滤。用来补「两次轮询之间发生又恢复」的盲区：
    只看实时接口时，这类瞬时告警下一次查询已经消失，会被误报成「没有告警」。
    窗口起点取**上一轮实际查过的终点**（``history.window[1]``，减 60s 冗余）——
    不能取 completed_at：本轮终点是入口 now，后续还要等推送确认/出图/发图，
    尾巴常超 60s，取完成时刻会在两轮之间留一条永久缺口。降级轮（history.error
    非空）视为未覆盖、继续往前找，下一轮自动补查。首轮或连续失败兜底 70 分钟，
    任何情况封顶 24 小时。
指标走 ``/api/pm-analysis/v2/history``，粒度 900 秒，只查登记的那一个 ITBBU 网元。
``E-UTRAN FDD Cell Name``（列 id ``CUEUtranCellFDDLTE``）末尾的连续数字是 SectorID
（``Redlight-S0`` → 0，``Redlight-S10`` → 10，不能只取最后一位，否则 S10 会并进扇区 0）。
同一扇区的小区画在一张图里。

发送顺序：告警正文走文本通道**单独先发一条**（等推送进程确认），再发各扇区图片；
图片备注只带「站点 / 扇区 / 时间窗」。原先把整段告警贴进每张图备注，一个站点的
N 张图各贴一遍 —— 群里刷屏，且「告警在前、曲线在后」的顺序被打散。
文本通道发不出去时，告警正文并入首张图备注兜底（宁可备注长，不丢告警）。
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
# 注意：不要叫 HISTORY_PATH —— 本文件上面已有 HISTORY_PATH 指 PM 指标
# (/api/pm-analysis/v2/history)，同名会把 PM 查询打错地址。
ALARM_HISTORY_PATH = "/api/fm-history/v1/hisalarms/pageinfo"
ALARM_TEXT_WAIT = int(os.environ.get("FMM_ALARM_TEXT_WAIT", "90"))
TASK_ID = "fmm_site_monitor"
# 历史窗口起点再往前减 60s：宁可轻微重复，也不漏掉边界上的告警
HISTORY_OVERLAP_SECONDS = int(os.environ.get("FMM_HISTORY_OVERLAP_SECONDS", "60"))
# 首轮 / 连续失败无成功记录时的兜底窗口；任何情况的封顶窗口
HISTORY_FALLBACK_MINUTES = int(os.environ.get("FMM_HISTORY_FALLBACK_MINUTES", "70"))
HISTORY_MAX_HOURS = int(os.environ.get("FMM_HISTORY_MAX_HOURS", "24"))
HISTORY_PAGE_ROWS = int(os.environ.get("FMM_HISTORY_PAGE_ROWS", "500"))
HISTORY_MAX_ROWS = int(os.environ.get("FMM_HISTORY_MAX_ROWS", "5000"))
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


# ------------------------- 历史告警（补瞬时告警盲区）-------------------------

def _ms_int(value: Any) -> int:
    """毫秒时间戳容错转 int；非法/非正数返回 0。"""
    try:
        number = int(float(str(value)))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _fmt_ms(ms: int) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%m-%d %H:%M")


def _as_dt(value: Any) -> Optional[datetime]:
    """把 DB 里的时间（ISO 字符串 / 'YYYY-MM-DD HH:MM:SS' / datetime）统一成 UTC datetime。"""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _last_covered_until() -> Optional[datetime]:
    """上一轮**历史告警确实查过**的终点时刻（task_execution_log，双模连接映射）。

    为什么不取上一轮的 ``completed_at``（2026-12-11 审核指出的缺口）：
    本轮历史窗口的终点是**入口时刻 now**，而取数之后还要 fetch_pm、等文本推送
    确认（最长 90s）、出图、发图 —— 尾巴超过 60s 是常态。若下一轮起点取
    ``completed_at - 60s``，两轮之间就永久留下「上一轮 now → completed_at-60s」
    这一段：期间发生又恢复的告警两轮都查不到，正是本任务要补的盲区。

    所以起点必须取上一轮的**查询终点**（``result_json.history.window[1]``），
    它就在上一轮入口 now 附近，每轮只重叠 60s、不留缺口。

    顺带把「历史查询降级」也覆盖掉：``history.error`` 非空的轮次按未覆盖处理，
    继续往前找上一条真正查成功的记录 —— 降级那一段下一轮会自动补查，
    不会因为那一轮整体记 success 就被静默跳过。
    """
    try:
        from backend.database import get_raw_connection
    except Exception:  # pragma: no cover - 离线脚本场景
        return None
    try:
        with get_raw_connection() as conn:
            rows = conn.execute(
                "SELECT started_at, completed_at, success, result_json FROM task_execution_log "
                "WHERE task_id = ? ORDER BY started_at DESC LIMIT 50",
                (TASK_ID,),
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FMM] 读取上一轮执行记录失败（回落兜底窗口）：%s", exc)
        return None
    for row in rows:
        # 行结构：(started_at, completed_at, success, result_json)
        if not row[2]:
            continue
        hist: Dict[str, Any] = {}
        payload = row[3]
        if payload:
            try:
                parsed = json.loads(payload) if isinstance(payload, str) else payload
                if isinstance(parsed, dict):
                    hist = parsed.get("history") or {}
            except (TypeError, ValueError):
                hist = {}
        if not isinstance(hist, dict):
            hist = {}
        if hist.get("error"):
            # 这一轮历史查询降级，没覆盖到自己的窗口 → 继续往前找
            continue
        window = hist.get("window")
        if isinstance(window, (list, tuple)) and len(window) >= 2:
            end = _as_dt(window[1])
            if end:
                return end
        # 本改动之前的旧记录没有 history 字段：退回完成/开始时刻（旧的近似口径）
        moment = _as_dt(row[1]) or _as_dt(row[0])
        if moment:
            return moment
    return None


def _history_start(now: datetime) -> datetime:
    """历史窗口起点：上一轮已覆盖到的终点 - 60s；兜底 70 分钟、封顶 24 小时。"""
    last = _last_covered_until()
    if last is None:
        start = now - timedelta(minutes=HISTORY_FALLBACK_MINUTES)
    else:
        start = last - timedelta(seconds=HISTORY_OVERLAP_SECONDS)
    floor = now - timedelta(hours=HISTORY_MAX_HOURS)
    if start < floor:
        start = floor
    if start >= now:
        start = now - timedelta(minutes=HISTORY_FALLBACK_MINUTES)
    return start


def _history_item(raw: Dict[str, Any]) -> dict:
    raised = raw.get("alarmraisedtime") or raw.get("offsetalarmraisedtime")
    cleared = raw.get("alarmclearedtime") or raw.get("offsetalarmclearedtime")
    return {
        "key": str(raw.get("alarmkey") or raw.get("id") or ""),
        "raised_ms": _ms_int(raised),
        "cleared_ms": _ms_int(cleared),
        "name": str(raw.get("codename") or raw.get("alarmtitle") or "alarm"),
        "severity": str(raw.get("perceivedseverityname")
                        or _SEVERITY.get(raw.get("perceivedseverity")) or ""),
        "me": str(raw.get("mename") or raw.get("positionname") or ""),
    }


def fetch_history_alarms(start: datetime, end: datetime) -> Tuple[List[dict], int]:
    """按 alarmraisedtime 窗口分页拉历史告警。

    返回 (去重后的条目, 服务端 totalcount)。同一告警在多次翻页/重复投递时按
    (alarmkey, 发生时刻) 去重。空窗口返回 ([], 0)。
    """
    stamp = _iso_z(end)
    query = f"?timestamp={int(end.timestamp() * 1000)}"
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    items: List[dict] = []
    seen = set()
    total = 0
    offset = 0
    while offset < HISTORY_MAX_ROWS:
        body = {
            "querynum": HISTORY_PAGE_ROWS,
            "condition": {
                "alarmcodefiltermode": 0,
                "alarmraisedtime": {"mode": "0", "start": start_ms, "end": end_ms},
                "sortinfo": {"language": "en", "sortdirection": 0,
                             "sortfield": "alarmraisedtime", "combinesortinfos": []},
                "timezonetype": 0, "querymetype": 0, "id": -1, "idstr": "-1",
                "usefromsize": True, "from": offset, "size": HISTORY_PAGE_ROWS,
            },
            "secondarycondition": {},
            "timestamp": stamp,
            "manual": True,
        }
        data = _post_authed(ALARM_HISTORY_PATH + query, body)
        total = int(data.get("totalcount") or total or 0)
        rows = data.get("alarms") or []
        if not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            item = _history_item(raw)
            dedup = (item["key"], item["raised_ms"])
            if dedup in seen:
                continue
            seen.add(dedup)
            items.append(item)
        if len(rows) < HISTORY_PAGE_ROWS or (total and len(items) >= total):
            break
        offset += HISTORY_PAGE_ROWS
    return items, max(total, len(items))


def _fetch_history_safe(start: datetime, end: datetime) -> Tuple[List[dict], int, Optional[str]]:
    """历史查询失败不让整轮任务失败：降级为仅实时，并把原因带回文案。"""
    try:
        items, total = fetch_history_alarms(start, end)
        return items, total, None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FMM] 历史告警查询失败，降级为仅实时：%s", exc)
        return [], 0, f"{type(exc).__name__}: {exc}"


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


def _alarm_text(active_total: int, active_lines: List[str],
                hist_total: int, hist_recovered: int, hist_lines: List[str],
                hist_error: Optional[str],
                hist_window: Tuple[datetime, datetime]) -> str:
    """两段式：当前在挂（实时接口）+ 本窗口内新发生（历史接口）。

    只把「已恢复」的明细列出来，仍挂着的已在第一段列过，避免同一条出现两次。
    """
    parts: List[str] = []

    if active_total <= 0 or not active_lines:
        parts.append("当前没有实时告警。")
    else:
        head = f"当前实时告警 {active_total} 条："
        shown = active_lines[:12]
        body = "\n".join(f"- {line}" for line in shown)
        more = f"\n… 另有 {active_total - len(shown)} 条未列出" if active_total > len(shown) else ""
        parts.append(head + "\n" + body + more)

    w_start, w_end = hist_window
    span = f"{w_start.strftime('%m-%d %H:%M')}–{w_end.strftime('%m-%d %H:%M')} UTC"
    if hist_error:
        parts.append(f"本窗口（{span}）历史告警查询失败，仅显示当前告警。\n"
                     f"（{hist_error[:120]}）")
    elif hist_total <= 0:
        parts.append(f"本窗口（{span}）内没有新发生的告警。")
    elif hist_recovered <= 0:
        parts.append(f"本窗口（{span}）内新发生告警 {hist_total} 条，"
                     f"目前全部仍在挂（见上方实时告警）。")
    else:
        head = (f"本窗口（{span}）内新发生告警 {hist_total} 条，"
                f"其中已恢复 {hist_recovered} 条（下面只列已恢复的）：")
        shown = hist_lines[:12]
        body = "\n".join(f"- {line}" for line in shown)
        more = (f"\n… 另有 {hist_recovered - len(shown)} 条已恢复未列出"
                if hist_recovered > len(shown) else "")
        parts.append(head + "\n" + body + more)

    return "\n\n".join(parts)


def render_charts(site: str, points: List[dict], start: datetime, end: datetime,
                  fallback_text: Optional[str] = None) -> List[Tuple[Path, str]]:
    """每个扇区一张图。返回 (路径, WhatsApp 备注)。

    备注只写「站点 + 扇区 + 时间窗」：告警正文由 `_send_alarm_text` **先单独发一条**，
    不再重复贴到每张图上。同一站点最多 10 张图，原先每张都带一遍告警正文 —— 群里
    既刷屏，又把「告警在前、曲线在后」的顺序打散了。

    ``fallback_text`` 只在文本通道发不出去时用：把告警正文挂到**第一张图**的备注里。
    宁可备注长一点，也不能让这一轮的告警信息整条丢失。
    """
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
        ax.text(0.01, 0.55, f"{window}\n15 分钟粒度没有返回小区数据。",
                va="top", fontsize=11, family="Microsoft YaHei")
        fig.tight_layout()
        fig.savefig(path, dpi=120)
        plt.close(fig)
        return _with_fallback([(path, f"FMM Site Monitor\n{site}\n{window}")], fallback_text)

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
        caption = f"FMM Site Monitor\n{site}  Sector {sector}\n{window}"
        outputs.append((path, caption))
    return _with_fallback(outputs, fallback_text)


def _with_fallback(outputs: List[Tuple[Path, str]],
                   fallback_text: Optional[str]) -> List[Tuple[Path, str]]:
    """文本通道失败时的兜底：把告警正文并进第一张图的备注（不是每张都贴）。"""
    if not fallback_text or not outputs:
        return outputs
    path, caption = outputs[0]
    outputs[0] = (path, f"{caption}\n\n{fallback_text}")
    return outputs


def _send_alarm_text(text: str) -> dict:
    """先把告警正文单独发一条文本，**等推送进程确认**后再发图。

    走 `wa_notify_service`（notify.js 的文本作业通道），与 P1 告警同一条链路：
    发送确认是 `sendMessage()` 返回的 message id，不是猜的。

    顺序必须靠"等确认"保证：文本作业投出去就返回的话，图片作业可能先到群里，
    又会变成「曲线在前、告警在后」。故这里阻塞等回报（上限 `ALARM_TEXT_WAIT`）。

    ⚠️ 该信箱是**单槽**，与 P1 告警共用。若这期间 P1 投了新一轮作业，本单会被覆盖、
    等不到回报（`wait_for_job_result` 会明确报"作业已被覆盖"），此时降级为把告警
    正文并入首张图备注 —— 不静默丢告警。
    """
    out: Dict[str, Any] = {"ok": False, "job_id": None, "errors": []}
    try:
        from backend.services.whatsapp import wa_notify_service as wa
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"加载文本推送通道失败: {e}")
        return out

    # 先看推送进程心跳：它没在跑时作业投出去没人消费，干等 90s 才发现没意义。
    try:
        live = wa.is_online()
        if live.get("status") == "offline":
            out["errors"].append(f"文本推送通道离线：{live.get('reason')}")
            return out
    except Exception:  # noqa: BLE001
        logger.warning("[FMM] 推送通道心跳检查异常（继续投递）", exc_info=True)

    disp = wa.dispatch([{"tt_no": TASK_ID, "text": text}], [WA_GROUP])
    if not disp.get("ok"):
        out["errors"].extend(str(e) for e in (disp.get("errors") or ["文本投递失败"]))
        return out
    out["job_id"] = disp.get("job_id")

    rep = wa.wait_for_job_result(disp["job_id"], timeout=ALARM_TEXT_WAIT)
    out["ok"] = bool(rep.get("ok"))
    out["errors"].extend(str(e) for e in (rep.get("errors") or []))
    if not out["ok"] and not out["errors"]:
        out["errors"].append("文本推送未获确认")
    return out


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
    """任务入口：实时告警 + 本窗口内新发生的历史告警，再附按扇区的 15 分钟曲线。"""
    now = datetime.now(timezone.utc)
    start, end = _window(now)
    hist_start = _history_start(now)

    total, lines = fetch_alarms()
    hist_items, hist_total, hist_error = _fetch_history_safe(hist_start, now)
    now_ms = int(now.timestamp() * 1000)
    recovered = [it for it in hist_items if it["cleared_ms"] and it["cleared_ms"] <= now_ms]
    recovered.sort(key=lambda it: it["raised_ms"])
    hist_lines = [
        f'{it["severity"]} | {it["name"]} | {it["me"]} | '
        f'{_fmt_ms(it["raised_ms"])}→{_fmt_ms(it["cleared_ms"])}'
        for it in recovered
    ]
    text = _alarm_text(total, lines, hist_total, len(recovered), hist_lines,
                       hist_error, (hist_start, now))

    site, points = fetch_pm(start, end)
    # 顺序：先发告警正文（等确认），再发指标图。取数在前 —— 万一 PM 查询失败，
    # 这一轮就整体失败，不会出现"告警已发、曲线没发"的半截状态。
    note = _send_alarm_text(text)
    images = render_charts(site, points, start, end,
                           fallback_text=None if note["ok"] else text)
    sent = _send(images)
    sectors = sorted({pt["sector"] for pt in points})

    warnings: List[str] = []
    if not note["ok"]:
        warnings.append(
            "告警正文未能单独推送（" + "; ".join(note["errors"] or ["未获确认"]) +
            "），已并入首张图备注兜底")
    logger.info("[FMM] active=%s hist=%s recovered=%s points=%s sectors=%s "
                "text_ok=%s send=%s",
                total, hist_total, len(recovered), len(points), sectors,
                note["ok"], sent.get("ok"))
    return {
        "success": bool(sent.get("ok")),
        "message": text if sent.get("ok") else "; ".join(sent.get("errors") or ["WhatsApp 未确认"]),
        "alarm_count": total,
        "no_alarm": total <= 0 and hist_total <= 0,
        "alarm_text_sent": bool(note["ok"]),
        "alarm_text_job": note.get("job_id"),
        "history": {
            "window": [_iso_z(hist_start), _iso_z(now)],
            "total": hist_total,
            "recovered": len(recovered),
            "error": hist_error,
        },
        "site": site,
        "points": len(points),
        "sectors": sectors,
        "images": [str(p) for p, _ in images],
        "channel": sent.get("channel"),
        "groups_sent": sent.get("groups_sent") or [],
        "errors": sent.get("errors") or [],
        "warnings": warnings,
        "window": [_iso_z(start), _iso_z(end)],
    }
