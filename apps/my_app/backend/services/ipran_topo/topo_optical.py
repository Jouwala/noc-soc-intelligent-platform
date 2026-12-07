# -*- coding: utf-8 -*-
r"""拓扑链路光功率叠加：把端口光功率贴到拓扑边上。

为什么单独成文件
----------------
拓扑取数（UME 8 次调用）与光功率取数（UME 历史性能查询 / 报表导入）是**两条
互不知道对方存在的链路**。本模块只做「把两边对齐」这一件事：按
`(网元名, 端口名)` 把光功率表里**每个网元各自最新**的收/发光功率填进
`ipran_topo_service._aggregate()` 组装出来的 `edges`。结构照 `topo_traffic.py`。

数据源（只读，两份按优先级）
----------------------------
1. **自动采集（首选）**：`IPRAN_OPTICAL_me_1day`，由 `ipran_kpi_sync` 按
   `ipran_kpi_config.json` 的 `IPRAN_OPTICAL` 条目每小时从 UME 历史性能查询采集
   （1 天粒度、回看 48 小时；配置生成见 `optical_kpi_config.py`）。表名从
   `IPRAN_KPI_QUERY_CONFIGS` 读，**不在读端另抄**。`meta.optical.source = "ume"`。
2. **人工导入（兜底）**：`ipran_optical_power`，`optical_import` 从 OSS 报表导入的
   8 列 EAV 快照（便携/回退库同样落在 `data/ipran_ume/ipran_ume_kpi.sqlite3`）。
   自动采集表为空/不可用时才读它，`meta.optical.source = "import"`，并带
   `optical_source_import` 警告 —— 让用户知道当前看到的不是自动采集的数据。

两张表都不写进既有 15 分钟 KPI 表：那会让流量按 ME 取最新时刻时读到光功率的行
（见 `topo_traffic.read_snapshot` 的按 ME 取 MAX 口径），把流量整层顶没。

口径（改之前先读）
------------------
1. **一条边 = 一对机框**，`edges[].ports` 里是若干条物理链路名
   `A设备-端口_B设备-端口`；解析复用 `topo_traffic.parse_link_ports`（设备名带
   下划线、板卡名带减号，不能按分隔符切）。
2. **收光功率 `rxDbm` = 该边所有物理链路、两端的 `Input Optical Power(dBm)`
   取最小值**（最差那一端）。为什么取最小而不是取平均：这张图是排障图，
   要看的是「这条链路哪里收到的光最弱」；折叠边与流量模式「取组内最大利用率」
   同一取向。
3. **只用「日平均」计数器上色**：`Output Optical Power (dBm)` /
   `Input Optical Power(dBm)`。Max/Min 只进详情（当日最差收光），**不参与上色**
   —— 一天里瞬时跌到 -40 dBm 的抖动会把整张图染红，反而失去区分度。
4. **衰耗 `lossDb` = 本端发光 − 对端收光**。负值是可能的：那说明两个端口不是
   同一条光路的收发两端（或计数器口径不同），详情照实显示，不截断成 0；
   这是数据质量问题，不是「零衰耗」。
5. **折叠边不重算**：每条物理链路各自匹配，`rxDbm` 取最差、`lossDb` 取最大；
   明细（`opticalPorts`）最多 24 行（12 条物理链路 × 两端），与后端
   `ports[:12]` 的截断对齐 —— 超出部分本来就没进图数据，这里不另取。

已知限制（界面必须如实体现，不要静默）
--------------------------------------
- **UME 每天只给出「已完成的那一天」**（1 天粒度）：实测 2026-12-07 15:03 的
  查询返回 12-05、12-06 两天，没有当天的部分日。所以页面上的光功率是**上一自然日**
  的日均值，`meta.optical.sampledAt` 必须标出来，不能当实时值。
- 只有采集/报表里出现过的网元/端口才有值。IP RAN 层 2026-12-06 的快照实测覆盖
  138/144 条折叠边（287 个端口有收光、1474 个端口有发光）；没有收光计数器的
  端口画灰虚线 + N/A，**不是 0 dBm**。
- `Measure Object` 与拓扑端口名是**大小写不敏感精确匹配**，不做近似匹配。
"""
from __future__ import annotations

import logging
from pathlib import Path

from backend.database import get_raw_connection
from backend.dialect_helpers import table_columns
from backend.services.ipran.ipran_ume_kpi_service import IPRAN_KPI_QUERY_CONFIGS
from backend.services.ipran_topo import layers
from backend.services.ipran_topo.topo_traffic import DB_PATH, parse_link_ports

logger = logging.getLogger("ipran_topo")

# 自动采集：ipran_kpi_sync 配置里的 key（表名从该配置读；没有这条配置时只读导入表）
SYNC_KEY = "IPRAN_OPTICAL"
# 人工导入表（离线兜底）：表名与计数器名是「导入器 → 叠加层」之间唯一的契约
TABLE = "ipran_optical_power"
COL_BEGIN = "Begin Time"
COL_ME = "ME"
COL_PORT = "Measure Object"
COL_COUNTER = "Counter"
COL_VALUE = "Counter Value"

OUT_AVG = "Output Optical Power (dBm)"
IN_AVG = "Input Optical Power(dBm)"
IN_MIN = "Min Value of Input Optical Power(dBm)"

# 参与上色/详情的最小集：其余 Max/Min of Output 等随行入库，本层不读
_COUNTER_FIELD = {OUT_AVG: "out", IN_AVG: "in", IN_MIN: "inMin"}

# 每条边最多带多少行端口明细：与 `_aggregate()` 的 `ports[:12]`（每条物理链路
# 两端各一行）对齐，再多也是图上没有的链路，不在这里另取。
MAX_PORT_ROWS = 24


def _q(name: str) -> str:
    """双引号标识符：列名带空格/括号，PG 与 SQLite 都认。"""
    return '"' + str(name).replace('"', '""') + '"'


def _sync_table_name() -> str | None:
    """自动采集表名（来自 ipran_kpi_sync 的配置，不在读端另抄）。"""
    cfg = IPRAN_KPI_QUERY_CONFIGS.get(SYNC_KEY) or {}
    name = str(cfg.get("table_name") or "").strip()
    return name or None


def _empty_snapshot() -> dict:
    return {"rows": {}, "sampledAt": None, "rowCount": 0, "meCount": 0,
            "source": None, "table": None, "error": None}


def _read_table(conn, table: str) -> dict:
    """读一张 EAV 光功率表：**每个 ME 各自最新的 Begin Time**。

    为什么不是全表 `MAX("Begin Time")`：UME 侧个别网元的时钟/时区会超前，
    全表 MAX 会只取到那一台网元的行，覆盖率塌成个位数（同 `topo_traffic` 的
    2026-12-07 实测）。自动采集表是 1 天粒度、各 ME 的「最新一天」可能差一天，
    按 ME 取各自最新才不会整台网元消失；`sampledAt` 报被最多网元采用的那个时刻。

    返回 `{rows, sampledAt, rowCount, meCount}`；表不存在 / 缺列直接抛异常，
    由调用方决定是回退还是报错。
    """
    cols = set(table_columns(conn, table))
    need = {COL_BEGIN, COL_ME, COL_PORT, COL_COUNTER, COL_VALUE}
    if not need <= cols:
        raise ValueError(f"表 {table} 缺列: {sorted(need - cols)}")
    cur = conn.cursor()
    try:
        cur.execute(
            f'SELECT {_q(COL_ME)}, MAX({_q(COL_BEGIN)}) FROM {_q(table)} '
            f'GROUP BY {_q(COL_ME)}')
        marks = {str(me or "").strip(): str(ts) for me, ts in cur.fetchall() if me and ts}
        if not marks:
            return {"rows": {}, "sampledAt": None, "rowCount": 0, "meCount": 0}
        stamps = sorted(set(marks.values()))
        holds = ",".join("?" * len(stamps))
        cur.execute(
            f'SELECT {_q(COL_BEGIN)}, {_q(COL_ME)}, {_q(COL_PORT)}, '
            f'{_q(COL_COUNTER)}, {_q(COL_VALUE)} '
            f'FROM {_q(table)} WHERE {_q(COL_BEGIN)} IN ({holds})', stamps)
        raw = cur.fetchall()
    finally:
        cur.close()

    rows: dict = {}
    mes = set()
    votes: dict = {}
    for stamp, me, port, counter, value in raw:
        stamp = str(stamp or "")
        me = str(me or "").strip()
        port = str(port or "").strip()
        if not me or not port or stamp != marks.get(me):
            continue
        try:
            val = float(value)
        except (TypeError, ValueError):
            continue
        field = _COUNTER_FIELD.get(str(counter or "").strip())
        if field is None:
            # Max/Min of Output 等本次不上色的计数器随行入库，但不进这个最小集
            continue
        slot = rows.setdefault((me.lower(), port.lower()),
                               {"out": None, "in": None, "inMin": None})
        slot[field] = val
        mes.add(me)
        votes[stamp] = votes.get(stamp, 0) + 1

    sampled = max(votes.items(), key=lambda kv: (kv[1], kv[0]))[0] if votes else None
    return {"rows": rows, "sampledAt": sampled, "rowCount": len(raw), "meCount": len(mes)}


def read_snapshot() -> dict:
    """优先读 UME 自动采集表，读不到再退到人工导入的报表。

    返回 ``{"rows": {(me.lower(), port.lower()): {"out","in","inMin"}},
    "sampledAt": str|None, "rowCount": int, "meCount": int,
    "source": "ume"|"import"|None, "table": str|None, "error": str|None}``。

    表不存在 / 空表 / 读库失败都只转成 `error`，不让叠加数据把拓扑取数带崩。
    """
    out = _empty_snapshot()
    try:
        conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=20)
    except Exception as exc:  # noqa: BLE001 - 库不可用时拓扑仍要能出图
        out["error"] = str(exc)
        return out
    try:
        sync_table = _sync_table_name()
        if sync_table:
            try:
                got = _read_table(conn, sync_table)
                if got["rows"]:
                    return {**out, **got, "source": "ume", "table": sync_table}
                logger.debug("[OPTICAL] 自动采集表 %s 为空，回退导入报表", sync_table)
            except Exception as exc:  # noqa: BLE001 - 表还没建（首次采集前）
                logger.debug("[OPTICAL] 自动采集表 %s 不可用: %s", sync_table, exc)

        try:
            got = _read_table(conn, TABLE)
        except Exception as exc:  # noqa: BLE001
            out["error"] = f"自动采集表不可用，且导入表 {TABLE}: {exc}"
            return out
        if got["rows"]:
            return {**out, **got, "source": "import", "table": TABLE}
        out["error"] = "光功率表为空（自动采集尚未跑过，也没有导入报表）"
        return out
    finally:
        conn.close()


def _round(v, nd: int = 2):
    return None if v is None else round(float(v), nd)


def _end_row(me: str, port: str, side: str, peer_me: str, peer_port: str,
             mine: dict | None, peer: dict | None) -> dict:
    """一条物理链路**某一端**的明细：本端收发 + 对端收光 + 本端→对端衰耗。

    `lossDb` 为 None 仅当本端发光或对端收光缺失；负值照实返回（见模块 docstring 第 4 条）。
    """
    mine = mine or {}
    peer = peer or {}
    out_dbm = mine.get("out")
    peer_in = peer.get("in")
    loss = None
    if out_dbm is not None and peer_in is not None:
        loss = _round(out_dbm - peer_in)
    return {
        "port": port,
        "me": me,
        "side": side,
        "peerPort": peer_port,
        "peerMe": peer_me,
        "outDbm": _round(out_dbm),
        "inDbm": _round(mine.get("in")),
        "minInDbm": _round(mine.get("inMin")),
        "peerInDbm": _round(peer_in),
        "lossDb": loss,
    }


def annotate(edges: list, node_names: dict, snapshot: dict, spec: layers.LayerSpec) -> dict:
    """把 `snapshot` 里的端口光功率贴到 `edges` 上（就地修改），返回统计。

    纯函数（不碰数据库），`spec` 只用于日志/未来按层扩口径，与 topo_traffic 的签名对齐。
    """
    stats = {
        "totalEdges": len(edges), "matchedEdges": 0,
        "totalLinks": 0, "matchedLinks": 0,
        "totalPorts": 0, "matchedPorts": 0,
    }
    rows = snapshot.get("rows") or {}
    if not rows:
        return stats

    for edge in edges:
        s_name = node_names.get(edge.get("s"), "")
        t_name = node_names.get(edge.get("t"), "")
        detail: list = []
        worst_rx = None
        worst_loss = None
        for link_name in edge.get("ports") or []:
            pair = parse_link_ports(link_name, s_name, t_name)
            if pair is None:
                continue
            stats["totalLinks"] += 1
            (me_a, port_a), (me_b, port_b) = pair
            row_a = rows.get((me_a.lower(), port_a.lower()))
            row_b = rows.get((me_b.lower(), port_b.lower()))
            if row_a is None and row_b is None:
                continue
            stats["matchedLinks"] += 1
            side_a = "src" if me_a.lower() == s_name.lower() else "dst"
            side_b = "src" if me_b.lower() == s_name.lower() else "dst"
            # 两端各一行：本端发光 → 对端收光。两端都没数据时上面已经跳过。
            for me, port, side, peer_me, peer_port, mine, peer in (
                (me_a, port_a, side_a, me_b, port_b, row_a, row_b),
                (me_b, port_b, side_b, me_a, port_a, row_b, row_a),
            ):
                stats["totalPorts"] += 1
                if mine is None:
                    continue
                stats["matchedPorts"] += 1
                detail.append(_end_row(me, port, side, peer_me, peer_port, mine, peer))
                rx = mine.get("in")
                if rx is not None and (worst_rx is None or rx < worst_rx):
                    worst_rx = rx
                loss = detail[-1]["lossDb"]
                if loss is not None and (worst_loss is None or loss > worst_loss):
                    worst_loss = loss

        if not detail:
            continue
        stats["matchedEdges"] += 1
        # 最差收光排前面：详情表第一行就是这条边最值得看的那端
        detail.sort(key=lambda r: (r["inDbm"] is None, r["inDbm"] if r["inDbm"] is not None else 0))
        edge["rxDbm"] = _round(worst_rx)
        edge["lossDb"] = _round(worst_loss)
        edge["opticalPorts"] = detail[:MAX_PORT_ROWS]
    return stats


def annotate_edges(edges: list, nodes: list, spec: layers.LayerSpec) -> dict:
    """给 `edges` 就地补 rxDbm / lossDb / opticalPorts，返回要放进 `meta.optical` 的片段。

    任何异常都只转成 warning —— 拓扑本身必须能出图，不能因为光功率表读不到就整层失败。
    """
    base = {
        "table": TABLE, "source": None, "sampledAt": None, "rows": 0, "meCount": 0,
        "totalEdges": len(edges), "matchedEdges": 0,
        "totalLinks": 0, "matchedLinks": 0,
        "totalPorts": 0, "matchedPorts": 0, "warnings": [],
    }
    snap = read_snapshot()
    if snap.get("error"):
        base["warnings"].append(f"optical_unreadable: {snap['error']}")
        return base
    base.update({
        "table": snap.get("table") or TABLE,
        "source": snap.get("source"),
        "sampledAt": snap.get("sampledAt"),
        "rows": snap.get("rowCount", 0),
        "meCount": snap.get("meCount", 0),
    })
    if not snap.get("rows"):
        base["warnings"].append("optical_no_data: 光功率表为空，自动采集还没跑过、也没有导入过报表")
        return base
    if base["source"] == "import":
        # 自动采集断了才会走到这里：这是「数据不是最新链路采来的」异常，必须常驻可见
        base["warnings"].append(
            "optical_source_import: 自动采集表无数据，当前用的是人工导入的光功率报表")

    names = {n["id"]: n.get("name", "") for n in nodes}
    stats = annotate(edges, names, snap, spec)
    base.update(stats)

    m, n = stats["matchedEdges"], stats["totalEdges"]
    if n and m == 0:
        base["warnings"].append(
            f"optical_unmatched: 本层 {n} 条链路没有一条匹配到光功率端口"
            "（报表/采集里的网元、端口名与 UME 拓扑不一致？）")
    elif m < n:
        base["warnings"].append(
            f"optical_partial: 光功率只覆盖 {m}/{n} 条链路（{round(m * 100 / n)}%），"
            "其余端口显示 N/A（不是 0 dBm）")
    logger.info("[OPTICAL] layer=%s 表=%s 来源=%s 采样=%s 行=%d 边=%d/%d 物理链路=%d/%d",
                spec.key, base["table"], base["source"], base["sampledAt"], base["rows"], m, n,
                stats["matchedLinks"], stats["totalLinks"])
    return base
