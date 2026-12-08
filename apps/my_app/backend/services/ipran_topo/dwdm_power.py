# -*- coding: utf-8 -*-
r"""DWDM 端口光功率自动采集：UME **当前性能查询** → 本机 PG（`DWDM_OPTICAL_me_15mins`）。

为什么单独一条链路
------------------
IP RAN 层的光功率走的是 UME **历史性能查询**（`ipran_kpi_sync` 的 `IPRAN_OPTICAL`
条目，1 天粒度，见 `optical_kpi_config.py`）。DWDM（ZXONE 9700）在 UME 上没有对应的
1 天粒度全量口径：2026-12-07 实测 `IPRAN_OPTICAL_me_1day` 里的 93 个 ME 全是 IP RAN
网元，DWDM 层 0/23 条边匹配得上。网管侧为 DWDM 建的是**当前性能**保存查询，
`gr=900`（15 分钟）、`motid=BNOTN.PMP`、两个计数器：

| 计数器 ID | 名称 | 用途 |
| --- | --- | --- |
| `C047010001` | Output Optical Power (dBm) | 发光，算衰耗 |
| `C047010257` | Input Optical Power(dBm) | 收光，给拓扑边上色 |

保存查询 `DWDM-Power-KPI`（`QUERY_ID`）里选好了 10 个 ZXONE 9700 网元的 28 块板卡 /
32 个位置，**不在这里另抄一份端口清单** —— 网管侧调整查询后，下一轮自动跟随。

但保存查询只覆盖了每个跨站 span 的**一个方向**（UME 逻辑拓扑每 span 也只登记一条
单向链路）。2026-12-08 实测：同一网元的反向光纤端口在**同 shelf 的相邻槽位**上
（Gbarnga `EONA3120[0-2-6]` ↔ `SEOBA2220[0-2-8]`、Sanniqueline
`SEOBA2220[0-1-8]` ↔ `EONA3120[0-1-6]`）。`expand_locations()` 因此给每个板卡位置
再补 `slot±2` 的候选（92 个位置），查询返回 440 多行；`to_eav_rows()` 只保留
`OTS_TTP` / `OMS_TTP` 线路侧端口（约 85 行），反向方向的数据就齐了。读端
`topo_optical.annotate()` 再按「同 ME 同 shelf 的伙伴板卡」把它们配对到拓扑边上，
并标 `inferred: true`（反向方向是推断的，不是 UME 拓扑链路）。

取数流程（与历史查询不同，没有 Excel 导出）
-------------------------------------------
1. `GET  /api/pm-analysis/v1/currentconditions/id?id=<QUERY_ID>` 读保存查询定义；
2. `expand_locations()` 把板卡位置扩成「原位置 + 同 shelf slot±2」；
3. `POST /api/pm-analysis/v1/current` 实例化一次当前性能查询，拿 `queryid`；
4. `GET  /api/pm-analysis/v1/current?type=0&queryid=…` 轮询到 `querystate == 1`；
5. `POST /api/pm-analysis/v1/current/page` 分页取 `rows`（每行 `values` 按列序排列）；
6. `DELETE /api/pm-analysis/v1/current?queryid=…` 释放服务端查询槽（必须在 finally）。

**实测时序（2026-12-08）**：92 个位置 → 441 行，创建→就绪约 2 秒，整轮 3.8~4.1s；
过滤后 85 行线路端口入库。当前性能查询返回的是**本 15 分钟区间的进行中平均值**
（`Gone Time` 是区间内已过秒数），所以两次相隔 70 秒的查询里同一端口的值会小幅变化；
任务按 15 分钟节拍各存一份快照。

存储结构（与 `topo_optical._read_table` 的 EAV 契约一致）
---------------------------------------------------------
`Begin Time / ME / Measure Object / Counter / Counter Value`，每个「端口 × 有值的计数器」
一行。`Begin Time` 用**本机采集时刻（UTC，精确到分钟）**，不是 UME 的 `Gone Time`
（只有时分秒、没有日期，做不了主键）；它只表示「这份快照是什么时候取的」。
`Counter` 写计数器**显示名**（与 `topo_optical._COUNTER_FIELD` 的键一致），
不是 `C047…` ID —— 读端按名字匹配，测试里有一条守卫（`tests/test_dwdm_power.py`）。

`-60.00(Incomplete)` 这类带后缀的值**原样入库**，读端 `topo_optical` 识别到
`Incomplete` 会当作「没有数据」而不是 -60 dBm（见 `_read_table` 的注释）。
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone

from backend.services.ipran.ipran_ume_kpi_service import (
    HOST,
    PORT,
    UmeSessionClient,
    save_data_to_db_or_api,
)

logger = logging.getLogger("ipran_topo")

# UME 保存查询「DWDM-Power-KPI」（创建者 goni；网管侧改端口后本任务自动跟随）。
QUERY_ID = "cd03f9d5aac44d0a94c371c2b25204bc"

DEFINITION_PATH = f"/api/pm-analysis/v1/currentconditions/id?id={QUERY_ID}"
CURRENT_PATH = "/api/pm-analysis/v1/current"
PAGE_PATH = "/api/pm-analysis/v1/current/page"

# 表名是「采集端 → 读端」的唯一契约：`topo_optical` 按层从这里取。
TABLE = "DWDM_OPTICAL_me_15mins"
PAGE_SIZE = 500
POLL_INTERVAL_SEC = 1.0
POLL_TIMEOUT_SEC = 120

# 计数器 ID → 显示名。显示名必须与 `topo_optical._COUNTER_FIELD` 的键逐字一致，
# 否则读端会把整张表当成「没有可上色的计数器」（有单测守着，别只改一边）。
COUNTER_NAMES = {
    "C047010001": "Output Optical Power (dBm)",
    "C047010257": "Input Optical Power(dBm)",
}

COLUMNS = ["Begin Time", "ME", "Measure Object", "Counter", "Counter Value"]

# 板卡级 uilocation：`<me>$ME{<me>},EQ={/r=0/sh=<shelf>/sl=<slot>}`。
# 带 `PTP=` 的是端口级位置，不参与同 shelf 扩板卡（扩出来是别的端口，没意义）。
_LOC_RE = re.compile(
    r"^(?P<prefix>(?:[^$]+\$)?)(?P<loc>ME\{(?P<me>[^}]+)\},"
    r"EQ=\{(?P<base>/r=\d+/sh=\d+/sl=)(?P<slot>\d+)\})$")
SLOT_DELTAS = (-2, 2)


def expand_locations(uilocations: list) -> list:
    """给保存查询的板卡位置补「同网元、同 shelf、slot±2」的候选位置。

    为什么需要：UME 的 DWDM 逻辑拓扑每个跨站 span 只登记一个方向，保存查询
    `DWDM-Power-KPI` 也是按那个方向选的板卡（实测 28 块）。反向方向的光纤端口在
    **同网元的相邻槽位**上（同一 shelf 的 OTU/OLP 配对，实测 Gbarnga
    `EONA3120[0-2-6]` ↔ `SEOBA2220[0-2-8]`、Sanniqueline `SEOBA2220[0-1-8]` ↔
    `EONA3120[0-1-6]`），但不在保存查询里。这里按 slot±2 生成候选，让 PM 查询把
    伙伴板卡一起取回来；不存在的槽位 UME 会自然忽略，不会报错。

    只扩**板卡级**条目：带 `PTP=` 的端口级条目保持原样（再按 slot±2 扩会指向
    不存在的端口）。返回新列表，不修改入参。
    """
    out: list = []
    seen: set = set()
    for u in uilocations or []:
        if not isinstance(u, dict):
            continue
        uid = str(u.get("id") or "")
        if not uid or uid in seen:
            continue
        out.append(u)
        seen.add(uid)
        if "PTP=" in uid:
            continue
        m = _LOC_RE.match(uid)
        if not m:
            continue
        prefix = m.group("prefix") or ""
        for delta in SLOT_DELTAS:
            slot = int(m.group("slot")) + delta
            if slot <= 0:
                continue
            cand = (f"{prefix}ME{{{m.group('me')}}},"
                    f"EQ={{{m.group('base')}{slot}}}")
            if cand in seen:
                continue
            out.append({"id": cand, "haslogicmoc": bool(u.get("haslogicmoc"))})
            seen.add(cand)
    return out


def _definition_payload(definition: dict) -> dict:
    """把保存查询定义展开成 `POST /current` 的请求体（纯函数，便于单测）。

    字段名照网管页面实际发出的 payload：`uilocations` 取自 `querycondition`，
    `reslocation` 挂在定义顶层；`id` 用来告诉 UME 这次查询基于哪条保存查询。
    """
    qc = definition.get("querycondition") or {}
    return {
        "displaymode": 0,
        "displaythreshold": False,
        "filterlayer": qc.get("filterlayer") or "bnctp",
        "gr": str(qc.get("gr") or 900),
        "items": qc.get("items") or [],
        "itemsposition": [0, 0],
        "itemsposition1": [0, 0],
        "motid": definition.get("motid"),
        "nfctid": definition.get("nfctid"),
        # 保存查询只选了一个方向的板卡；同 shelf slot±2 把反向伙伴板卡一起带上。
        "uilocations": expand_locations(qc.get("uilocations") or []),
        "reslocation": definition.get("reslocation") or [],
        "invaliditems": [],
        "id": definition.get("id") or QUERY_ID,
    }


def _wait_ready(client: UmeSessionClient, query_id: str) -> int:
    """轮询到 `querystate == 1`，返回 `totalcount`；超时抛异常（不静默当 0 行）。"""
    deadline = time.time() + POLL_TIMEOUT_SEC
    last = {}
    while time.time() < deadline:
        last = client.request_with_retry(
            "GET", f"{CURRENT_PATH}?type=0&queryid={query_id}", timeout=30).json()
        if int(last.get("querystate") or 0) == 1:
            return int(last.get("totalcount") or 0)
        if str(last.get("message") or "").strip():
            logger.warning("[DWDM][query] %s", last["message"])
        time.sleep(POLL_INTERVAL_SEC)
    raise TimeoutError(
        f"UME 当前性能查询 {POLL_TIMEOUT_SEC}s 内未就绪（last={last}）")


def _fetch_pages(client: UmeSessionClient, query_id: str, total: int) -> list:
    """按 500 一页取完；只信任 `totalcount` 与实际行数，不靠「第一页不满」猜。"""
    rows: list = []
    page = 1
    while True:
        body = client.request_with_retry("POST", PAGE_PATH, json={
            "type": 1, "queryfilters": [], "pagesize": PAGE_SIZE, "page": page,
            "queryid": query_id, "sortkey": "", "isdesc": False,
        }, timeout=60).json()
        batch = body.get("rows") or []
        rows.extend(batch)
        if not batch or len(batch) < PAGE_SIZE or (total and len(rows) >= total):
            break
        page += 1
    return rows


def fetch_rows() -> tuple[list, list]:
    """登录 UME → 读定义 → 跑一次当前性能查询 → 返回 `(rows, columns)`。

    查询槽在 `finally` 里释放：不释放会让服务端约 1 小时内拒绝同名查询
    （历史查询链路的 `Repeated query` 退避就是为这个兜底，当前查询同样适用）。
    """
    client = UmeSessionClient(HOST, PORT)
    client.login()
    definition = client.request_with_retry("GET", DEFINITION_PATH, timeout=30).json()
    payload = _definition_payload(definition)
    created = client.request_with_retry(
        "POST", CURRENT_PATH, json=payload, timeout=60).json()
    query_id = created.get("queryid") or created.get("id")
    if not query_id:
        raise RuntimeError(f"UME 当前性能查询未返回 queryid: {str(created)[:300]}")
    try:
        total = _wait_ready(client, query_id)
        rows = _fetch_pages(client, query_id, total)
        return rows, created.get("columns") or []
    finally:
        try:
            rr = client.session.delete(
                f"{client.base_url}{CURRENT_PATH}?queryid={query_id}",
                headers=client.session.headers, timeout=20, verify=client.session.verify)
            logger.info("[DWDM][query] 释放查询 %s -> %s", query_id, rr.status_code)
        except Exception as exc:  # noqa: BLE001 - 释放失败不覆盖主流程结果
            logger.warning("[DWDM][query] 释放查询 %s 失败: %s", query_id, exc)


def to_eav_rows(rows: list, columns: list, begin_time: str) -> tuple[list, list]:
    """把 UME 的宽表 `rows[].values` 转成 EAV（纯函数，便于单测）。

    `columns` 来自创建查询的响应（`[{id,name}, …]`），`values` 按同一顺序排列：
    `collecttime / gr / me / ipAddress / mo / C047010001 / C047010257`。
    只保留有数值的两个计数器；空字符串表示该端口没有这个方向的值，不写 0。

    **只写 `OTS_TTP` / `OMS_TTP`（线路侧）端口**：扩了同 shelf 伙伴板卡后查询会返回
    440 多行，其中大部分是 Inside_DCM / Mntr / OSC 等板内端口，页面按拓扑边匹配
    用不上；过滤后约 80~90 行/轮，和改造前同量级，但把反向方向的线路端口也带进来了。
    """
    ids = [str(c.get("id") or "") for c in columns]
    data: list = []
    for row in rows:
        rec = dict(zip(ids, row.get("values") or []))
        me = str(rec.get("me") or "").strip()
        mo = str(rec.get("mo") or "").strip()
        upper = mo.upper()
        if not me or not mo or ("OTS_TTP" not in upper and "OMS_TTP" not in upper):
            continue
        for counter_id, counter_name in COUNTER_NAMES.items():
            raw = rec.get(counter_id)
            value = str(raw).strip() if raw is not None else ""
            if not value:
                continue
            data.append([begin_time, me, mo, counter_name, value])
    return list(COLUMNS), data


def run_dwdm_power_sync() -> dict:
    """任务入口：采集一次 DWDM 端口收/发光功率并写库。

    失败一律抛异常或返回 `success=False`，**不把 0 行当成功**：0 行通常意味着
    保存查询被删/改名、账号没权限或 UME 侧采集停了，静默成功会让页面一直显示旧值。
    """
    started = time.time()
    logger.info("[DWDM] 当前性能查询开始（query=%s）", QUERY_ID)
    rows, columns = fetch_rows()
    if not rows:
        raise RuntimeError("UME 当前性能查询返回 0 行（保存查询被移除/权限变化/上游采集停止？）")

    begin_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:00")
    headers, data = to_eav_rows(rows, columns, begin_time)
    if not data:
        raise RuntimeError("UME 返回了行，但没有解析出任何光功率值（列结构变了？）")

    failures: list = []
    written = save_data_to_db_or_api(TABLE, headers, data, failures)
    elapsed = round(time.time() - started, 2)
    logger.info("[DWDM] 完成：查询 %d 行 → EAV %d 行，写入 %d 行，耗时 %.2fs",
                len(rows), len(data), written, elapsed)
    return {
        "success": not failures,
        "table": TABLE,
        "query_id": QUERY_ID,
        "sampled_at": begin_time,
        "query_rows": len(rows),
        "eav_rows": len(data),
        "rows_written": written,
        "errors": failures,
        "elapsed_seconds": elapsed,
    }
