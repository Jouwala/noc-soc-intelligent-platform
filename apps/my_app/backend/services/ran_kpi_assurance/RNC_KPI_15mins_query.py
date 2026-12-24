# -*- coding: utf-8 -*-
"""RNC KPI 小时粒度取数与落库（RAN UME -> xlsx -> 远端长表）。

模块文件名沿用需求里的 `RNC_KPI_15mins_query.py`，但本链路实际口径是 **1 小时**
（`gr=3600`），不是 15 分钟；目标表 `rnc_kpi_hourly` 也是小时粒度。

4 个模板（2026-12-24 从 UME `/api/pm-model/v1/templates/list?name=MRNC` 核对）：

    CPU   MRNC_CPU_KPI_Monitor_NOC_Platform   id=1638004472779  2 指标
    DSP   MRNC_DSP_KPI_Monitor_NOC_Platform   id=1638004472780  3 指标
    USP   MRNC_USP_KPI_Monitor_NOC_Platform   id=1638004472781  6 指标
    EGPB  MRNC_EGPB_KPI_Monitor_NOC_Platform  id=1638004472782  2 指标

口径（用户 2026-12-24 指定，均已实测验证）：

  * **Object Scope = ALL**：payload `filterlayer="all"`，返回全部 BSC/RNC 及下属对象。
  * **Object Group 取模板默认（最小/最细的默认对象层）**：`grouplayer` 原样取
    `/api/pm-model/v1/templates/detail` 的 `grouplayer`，不退化成 `all`：
      CPU/USP  me,urop.Rack,urop.Shelf,urop.Board,urop.Physical
      DSP      me,OMMR.SubSystem,OMMR.Unit,OMMR.UpSlaveSunit
      EGPB     me,OMMR.SubSystem,OMMR.Unit,OMMR.LogicalEthPort
    实测一个 7 天窗口导出 CPU 36,015 / DSP 85,248 / USP 13,776 / EGPB 47,642 行，
    每个对象每小时一行，不是全网单行。
  * **GR = 1 小时**：payload `gr="3600"`；导出 `Granularity` 为 `1 hour`。
  * **最近一周**：首轮无水位 / `full=True` 回补 LOOKBACK_DAYS=7 天；之后每轮从
    「最新 end_time − OVERLAP_HOURS」起（默认 3 小时），最多回看 7 天。历史
    靠 upsert 累积，页面固定读最近 7 天。

落库形状（长表，主键 `category, object_key, metric_key, begin_time`）：

    category      CPU / DSP / USP / EGPB
    me_id/me_name 该对象所属 BSC/RNC（ManagedElement）
    object_key    维度 ID 列的稳定拼接串（同一物理对象跨小时一致）
    object_label  维度 Name 列的可读路径（悬停/明细用）
    metric_*      模板 items 的 id/name/order/unit/is_pct
    begin_time/end_time/granularity/value

值域：模板 `datatypeshow` 为 7 或 8 的指标，UME 导出值都是 0~1 的比例
（如 CPU 0.25 = 25%），这里统一 `is_pct=1`，由前端 ×100 展示。

为什么不写死指标名：每轮先取模板详情；导出表头里按模板 item.name 找列，
模板调整指标后下一轮自动跟随。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.services.cn.cn_kpi_service import query_remote
from backend.services.db.db_writer_client import DbWriterClient
from backend.services.ran import ran_ume_service as ume

logger = logging.getLogger("rnc_kpi_hourly")

REMOTE_DB = "ran_kpi_daily.sqlite3"
TABLE = "rnc_kpi_hourly"
MAX_WORKERS = 4
POLL_TIMEOUT = int(os.environ.get("RNC_KPI_HOURLY_POLL_TIMEOUT", "600"))
LOOKBACK_DAYS = int(os.environ.get("RNC_KPI_HOURLY_LOOKBACK_DAYS", "7"))
OVERLAP_HOURS = int(os.environ.get("RNC_KPI_HOURLY_OVERLAP_HOURS", "3"))
WRITE_CHUNK_ROWS = int(os.environ.get("RNC_KPI_HOURLY_WRITE_CHUNK", "8000"))
GR_HOUR = "3600"
GR_NAME = "1 hour"

CATEGORIES: Tuple[str, ...] = ("CPU", "DSP", "USP", "EGPB")
TEMPLATES: Dict[str, str] = {
    "CPU": "1638004472779",
    "DSP": "1638004472780",
    "USP": "1638004472781",
    "EGPB": "1638004472782",
}
TEMPLATE_NAMES: Dict[str, str] = {
    "CPU": "MRNC_CPU_KPI_Monitor_NOC_Platform",
    "DSP": "MRNC_DSP_KPI_Monitor_NOC_Platform",
    "USP": "MRNC_USP_KPI_Monitor_NOC_Platform",
    "EGPB": "MRNC_EGPB_KPI_Monitor_NOC_Platform",
}
# 2026-12-24 探测值，仅作页面口径说明；实际查询始终用模板详情的 grouplayer。
OBJECT_GROUPS: Dict[str, str] = {
    "CPU": "me,urop.Rack,urop.Shelf,urop.Board,urop.Physical",
    "DSP": "me,OMMR.SubSystem,OMMR.Unit,OMMR.UpSlaveSunit",
    "USP": "me,urop.Rack,urop.Shelf,urop.Board,urop.Physical",
    "EGPB": "me,OMMR.SubSystem,OMMR.Unit,OMMR.LogicalEthPort",
}

COLUMNS = [
    "category", "me_id", "me_name", "object_key", "object_label",
    "metric_key", "metric_name", "metric_order", "unit", "is_pct",
    "begin_time", "end_time", "granularity", "value",
]
PK = ["category", "object_key", "metric_key", "begin_time"]

_write_lock = threading.Lock()


# ============================================================
# UME 查询
# ============================================================
def _auth() -> Tuple[str, str]:
    a = ume._login()
    return a.get("cookie", ""), a.get("forgery_token", "")


def _http(method: str, path: str, auth: Tuple[str, str],
          payload: Optional[dict] = None) -> Tuple[str, bytes]:
    body = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    st, _h, _raw, data = ume._http_request(
        method, path, headers_extra=ume._pm_auth_headers(*auth), body=body)
    return st, data


def _fetch_template(category: str, auth: Tuple[str, str]) -> Dict[str, Any]:
    st, body = _http("GET", f"/api/pm-model/v1/templates/detail?id={TEMPLATES[category]}", auth)
    if "200" not in st:
        raise RuntimeError(f"取 {category} 模板详情失败：{st} {body[:200]}")
    d = json.loads(body.decode("utf-8", errors="replace"))
    if not d.get("items"):
        raise RuntimeError(f"{category} 模板详情没有 items，无法构造查询")
    return d


def _build_payload(tpl: Dict[str, Any], category: str, start_iso: str, end_iso: str) -> dict:
    """GR=1h、Object Scope=ALL、Object Group=模板默认层级的 history 查询 payload。"""
    items = tpl["items"]
    payload = {
        "arraycounterinfos": [],
        "datatype": 0,
        "displaymode": 0,
        "favoriteconditionname": tpl["templatename"],
        "gr": GR_HOUR,
        "groupattributetype": tpl.get("groupattributetype", 0),
        "groupbygroup": bool(tpl.get("groupbygroup", False)),
        "groupbyplmn": bool(tpl.get("groupbyplmn", False)),
        "grouptype": tpl.get("grouptype", 0),
        "items": [it["id"] for it in items],
        "itemsposition": [it.get("position", 0) for it in items],
        "itemsposition1": [it.get("position1", 0) for it in items],
        "motid": tpl["motid"],
        "nfctid": tpl["nfctid"],
        "plmnpdfdisplaymode": bool(tpl.get("plmnpdfdisplaymode", False)),
        "queryallbusiness": False,
        "showbusinesscolumn": bool(tpl.get("showbusinesscolumn")),
        "showintegrity": False,
        "straightquery": False,
        "templatename": tpl["templatename"],
        "templateid": TEMPLATES[category],
        "needdeployfilter": False,
        "timeinfo": {
            "mode": 1, "start": start_iso, "end": end_iso, "relative": -1,
            "timezonetype": "1", "clienttimezone": "Atlantic/Reykjavik",
            "showtimezoneoffset": False,
            "querylongtime": {"type": 3, "value": 1},
            "timespanfilter": "00:00:00-24:00:00", "dayfiltertype": 0,
            "dayinmonthfilter": "1111111111111111111111111111111",
        },
        "indexfillingtype": tpl.get("indexfillingtype") or "default",
        "thresholdinfos": tpl.get("thresholdinfos") or [],
        "templatetype": tpl.get("templatetype", 0),
        # Object Scope = ALL
        "filterlayer": "all",
        # Object Group = 模板默认（最小/最细对象层），不要改成 all
        "grouplayer": tpl.get("grouplayer") or "all",
        "containvcell": int(tpl.get("containvcell") or 0),
        "resfilterattribute": "",
        "uilocations": [],
        "reslocation": [],
        "inexistenceres": False,
        "firstDayOfWeek": 7,
        "iswireless": True,
        "hidehistorystopbutton": True,
        "opencustomizehistoryexport": False,
        "opentemplatecustomcolumn": False,
    }
    if tpl.get("businessmotid"):
        payload["businessmotid"] = tpl["businessmotid"]
        payload["groupbusinessids"] = []
        payload["businessfilterscope"] = []
    if tpl.get("itempositionbusiness"):
        payload["itempositionbusiness"] = tpl["itempositionbusiness"]
    return payload


def _wait_and_export(auth: Tuple[str, str], queryid: str, filename: str) -> bytes:
    deadline = time.time() + POLL_TIMEOUT
    last = ""
    while time.time() < deadline:
        st, body = _http("GET", f"/api/pm-analysis/v1/history?type=0&queryid={queryid}", auth)
        if "200" in st:
            try:
                pd = json.loads(body.decode("utf-8", errors="replace"))
            except Exception:
                pd = {}
            last = f"state={pd.get('querystate')} progress={pd.get('progress')}"
            if pd.get("querystate") == 1 or (pd.get("progress") or 0) >= 100:
                break
        time.sleep(5)
    else:
        raise TimeoutError(f"查询 {queryid} 轮询超时（{POLL_TIMEOUT}s，{last}）")

    export_payload = {
        "id": queryid, "filename": filename, "chartlayout": 1, "contentmode": 0,
        "customizefieldtype": "0", "exportfiletype": 1, "exportserialnumber": False,
        "exporttableheaders": False, "formatwithts": 0, "imageinfo": [],
        "itemshowtype": 0, "tableheaders": {},
    }
    st, body = _http("POST", "/api/pm-analysis/v3/history/export", auth, export_payload)
    if "200" not in st:
        raise RuntimeError(f"导出失败：{st} {body[:200]}")
    return body


def _read_xlsx(data: bytes) -> Tuple[List[str], List[list]]:
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    try:
        ws = wb.active
        rows = ws.iter_rows(values_only=True)
        headers = [str(c).strip() if c is not None else f"col_{i}"
                   for i, c in enumerate(next(rows))]
        body = [list(r) for r in rows if not all(v is None for v in r)]
    finally:
        wb.close()
    return headers, body


# ============================================================
# 解析：xlsx 宽表 -> 长表
# ============================================================
def _cell_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", "", str(h)).lower()


def _parse_columns(tpl: Dict[str, Any], headers: List[str]) -> Dict[str, Any]:
    """把导出列拆成维度 ID/Name 列和指标列（指标按模板 item 名匹配）。"""
    by_name = {_norm_header(h): i for i, h in enumerate(headers)}
    metric_cols: List[Tuple[int, Dict[str, Any], int]] = []
    for order, it in enumerate(tpl["items"]):
        col = by_name.get(_norm_header(str(it["name"])))
        if col is None:
            logger.warning("[RNC-HOURLY] 指标 %s 不在导出表头里，跳过该列", it["name"])
            continue
        metric_cols.append((col, it, order))
    if not metric_cols:
        raise RuntimeError("导出表头中找不到任何模板指标列")
    first_metric = min(c for c, _it, _o in metric_cols)
    dim_cols = [(i, headers[i]) for i in range(3, first_metric)]
    id_cols = [(i, h) for i, h in dim_cols if h.strip().lower().endswith(" id")]
    name_cols = [(i, h) for i, h in dim_cols if not h.strip().lower().endswith(" id")]

    me_id_col = next((i for i, h in id_cols if h.strip().lower() == "managedelement id"), None)
    me_name_col = next(
        (i for i, h in name_cols
         if h.strip().lower().replace(" ", "") in ("managedelementid", "managedelement")),
        None,
    )
    return {
        "metric_cols": metric_cols, "id_cols": id_cols, "name_cols": name_cols,
        "me_id_col": me_id_col, "me_name_col": me_name_col,
    }


def _to_rows(category: str, tpl: Dict[str, Any], headers: List[str],
             body: List[list]) -> List[list]:
    layout = _parse_columns(tpl, headers)
    out: List[list] = []
    for r in body:
        if len(r) < 3 or not r[0] or not r[1]:
            continue
        begin, end, gran = r[0], r[1], r[2]
        me_id = _cell_str(r[layout["me_id_col"]]) if layout["me_id_col"] is not None else ""
        me_name = (_cell_str(r[layout["me_name_col"]])
                   if layout["me_name_col"] is not None else "") or me_id
        id_parts = [f"{_norm_header(h)}={_cell_str(r[i])}" for i, h in layout["id_cols"]]
        object_key = "|".join(id_parts) or me_id or "ALL"
        labels: List[str] = []
        for i, _h in layout["name_cols"]:
            v = _cell_str(r[i]) if i < len(r) else ""
            if v and v not in labels:
                labels.append(v)
        object_label = " / ".join(labels) or object_key
        for col, it, order in layout["metric_cols"]:
            if col >= len(r):
                continue
            v = r[col]
            if v is None or v == "":
                continue
            try:
                val = float(v)
            except (TypeError, ValueError):
                continue
            is_pct = 1 if it.get("datatypeshow") in (7, 8) else 0
            out.append([
                category, me_id, me_name, object_key, object_label,
                str(it["id"]), it["name"], order, it.get("unit") or "", is_pct,
                str(begin), str(end), str(gran or GR_NAME), val,
            ])
    return out


# ============================================================
# 同步窗口与单模板同步
# ============================================================
def remote_latest(category: str) -> str:
    """该类别在远端表里的最新 end_time；表还没建/远端异常返回空串。"""
    try:
        res = query_remote(
            f'SELECT MAX("end_time") AS mx FROM "{TABLE}" WHERE category = \'{category}\'',
            db=REMOTE_DB, limit=1)
    except Exception:  # noqa: BLE001
        return ""
    rows = res.get("rows") or []
    return str(rows[0][0]) if rows and rows[0] and rows[0][0] else ""


def window_start(category: str, now: datetime, full: bool) -> datetime:
    floor = (now - timedelta(days=LOOKBACK_DAYS)).replace(minute=0, second=0, microsecond=0)
    if full:
        return floor
    latest = remote_latest(category)
    if not latest:
        return floor
    try:
        dt = datetime.strptime(latest, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return floor
    return max(dt - timedelta(hours=OVERLAP_HOURS), floor)


def _write_rows(rows: List[list]) -> int:
    """按主键 upsert 到远端；分批串行写，避免并发写同一 SQLite 锁库。"""
    written = 0
    client = DbWriterClient()
    with _write_lock:
        for i in range(0, len(rows), max(1, WRITE_CHUNK_ROWS)):
            chunk = rows[i:i + WRITE_CHUNK_ROWS]
            res = client.write_data(
                db=REMOTE_DB, table=TABLE, columns=COLUMNS, rows=chunk,
                mode="upsert", pk_columns=PK)
            if isinstance(res, dict) and res.get("success") is False:
                raise RuntimeError(f"写 {TABLE} 失败：{str(res)[:300]}")
            written += len(chunk)
    return written


def run_one(category: str, full: bool = False) -> Dict[str, Any]:
    """同步单个模板：取模板详情 -> 查询 -> 导出 -> 解析 -> upsert。"""
    t0 = time.time()
    auth = _auth()
    tpl = _fetch_template(category, auth)
    now = datetime.now(timezone.utc)
    end_iso = now.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    start_iso = window_start(category, now, full).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    logger.info("[RNC-HOURLY][%s] 查询 %s -> %s (gr=%s, grouplayer=%s)",
                category, start_iso, end_iso, GR_HOUR, tpl.get("grouplayer"))
    st, body = _http("POST", "/api/pm-analysis/v2/history", auth,
                     _build_payload(tpl, category, start_iso, end_iso))
    if "200" not in st:
        raise RuntimeError(f"[{category}] 创建查询失败：{st} {body[:300]}")
    data = json.loads(body.decode("utf-8", errors="replace"))
    qid = data.get("queryid") or data.get("id")
    if not qid:
        raise RuntimeError(f"[{category}] 创建查询未返回 queryid：{body[:300]}")

    filename = f"{TEMPLATE_NAMES[category]}_1h_{now:%Y%m%d%H%M%S}"
    xlsx = _wait_and_export(auth, qid, filename)
    headers, body_rows = _read_xlsx(xlsx)
    rows = _to_rows(category, tpl, headers, body_rows)
    if not rows:
        logger.warning("[RNC-HOURLY][%s] 导出 0 行，跳过写库", category)
        return {"category": category, "rows": 0, "metrics": len(tpl["items"]),
                "elapsed": round(time.time() - t0, 1), "skipped": True}

    written = _write_rows(rows)
    objects = len({r[3] for r in rows})
    logger.info("[RNC-HOURLY][%s] 写入 %d 行（%d 对象，%d 指标，%s -> %s）",
                category, written, objects, len(tpl["items"]), start_iso, end_iso)
    return {"category": category, "rows": written, "objects": objects,
            "metrics": len(tpl["items"]), "elapsed": round(time.time() - t0, 1),
            "skipped": False}


def run_sync(full_backfill: bool = False) -> Dict[str, Any]:
    """4 个 RNC 模板并行查询/导出，写库串行。返回汇总。"""
    full = full_backfill or os.environ.get("RNC_KPI_HOURLY_FULL", "0") == "1"
    t0 = time.time()
    result: Dict[str, Any] = {"success": False, "full": full, "categories": {},
                              "errors": [], "total_rows": 0, "elapsed_seconds": 0}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(run_one, c, full): c for c in CATEGORIES}
        for fut in as_completed(futures):
            category = futures[fut]
            try:
                r = fut.result()
                result["categories"][category] = r
                result["total_rows"] += r["rows"]
            except Exception as e:  # noqa: BLE001 — 单模板失败不拖垮其余模板
                logger.exception("[RNC-HOURLY][%s] 同步失败", category)
                result["errors"].append(f"{category}: {e}")
                result["categories"][category] = {"category": category, "error": str(e)}
    result["success"] = not result["errors"]
    result["elapsed_seconds"] = round(time.time() - t0, 1)
    logger.info("[RNC-HOURLY] 同步结束：%s 行，错误 %d 条，耗时 %ss",
                result["total_rows"], len(result["errors"]), result["elapsed_seconds"])
    return result
