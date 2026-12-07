# -*- coding: utf-8 -*-
r"""拓扑链路光功率叠加：把导入的端口光功率贴到拓扑边上。

为什么单独成文件
----------------
拓扑取数（UME 8 次调用）与光功率取数（`optical_import` 从 OSS 报表导入的
端口级表）是**两条互不知道对方存在的链路**。本模块只做「把两边对齐」这一件事：
按 `(网元名, 端口名)` 把 `ipran_optical_power` 表里**最新一天**的收/发光功率
填进 `ipran_topo_service._aggregate()` 组装出来的 `edges`。结构照
`topo_traffic.py`，两条叠加链路互不依赖。

数据源（只读）
--------------
`ipran_optical_power`（PG schema `ipran_ume`；便携/回退为
`data/ipran_ume/ipran_ume_kpi.sqlite3`）。写入只有一个入口：

    python -m backend.services.ipran_topo.optical_import <OSS导出的xlsx>

表结构 = OSS「Performance Management-History Query」导出的 8 列原样
（Begin Time / End Time / Granularity / ME / ME IP / Measure Object /
Counter / Counter Value）+ `Imported At`，主键 (Begin Time, ME, Measure Object,
Counter)。**不写进既有 KPI 表**：那会让 15 分钟流量按 ME 取最新时刻时读到
光功率的行（见 `topo_traffic.read_snapshot` 的按 ME 取 MAX 口径），把流量整层顶没。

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
- 报表是**人工导出的单日快照**，不是实时采集：`meta.optical.sampledAt` 就是
  报表里的 `Begin Time`，界面必须标出来，不能当实时光功率看。
- 只有报表里出现过的网元/端口才有值。IP RAN 层 2026-12-06 的快照实测覆盖
  138/144 条折叠边（287 个端口有收光、1474 个端口有发光）；没有收光计数器的
  端口画灰虚线 + N/A，**不是 0 dBm**。
- `Measure Object` 与拓扑端口名是**大小写不敏感精确匹配**，不做近似匹配。
"""
from __future__ import annotations

import logging
from pathlib import Path

from backend.database import get_raw_connection
from backend.dialect_helpers import table_columns
from backend.services.ipran_topo import layers
from backend.services.ipran_topo.topo_traffic import DB_PATH, parse_link_ports

logger = logging.getLogger("ipran_topo")

# 表名与计数器名是「导入器 → 叠加层」之间唯一的契约，两边都从这里取
TABLE = "ipran_optical_power"
COL_BEGIN = "Begin Time"
COL_ME = "ME"
COL_PORT = "Measure Object"
COL_COUNTER = "Counter"
COL_VALUE = "Counter Value"

OUT_AVG = "Output Optical Power (dBm)"
IN_AVG = "Input Optical Power(dBm)"
IN_MIN = "Min Value of Input Optical Power(dBm)"

# 每条边最多带多少行端口明细：与 `_aggregate()` 的 `ports[:12]`（每条物理链路
# 两端各一行）对齐，再多也是图上没有的链路，不在这里另取。
MAX_PORT_ROWS = 24


def _q(name: str) -> str:
    """双引号标识符：列名带空格/括号，PG 与 SQLite 都认。"""
    return '"' + str(name).replace('"', '""') + '"'


def read_snapshot() -> dict:
    """读表里**最新一个 Begin Time** 的端口光功率。

    返回 ``{"rows": {(me.lower(), port.lower()): {"out","in","inMin"}},
    "sampledAt": str|None, "rowCount": int, "meCount": int, "error": str|None}``。

    表不存在 / 空表 / 读库失败都只转成 `error`，不让一层的叠加数据把拓扑取数带崩。
    """
    out = {"rows": {}, "sampledAt": None, "rowCount": 0, "meCount": 0, "error": None}
    try:
        conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=20)
    except Exception as exc:  # noqa: BLE001 - 库不可用时拓扑仍要能出图
        out["error"] = str(exc)
        return out
    try:
        try:
            cols = set(table_columns(conn, TABLE))
        except Exception as exc:  # 表还没建（从未导入过）
            logger.debug("[OPTICAL] 表 %s 不可用: %s", TABLE, exc)
            out["error"] = f"表 {TABLE} 不存在（先运行 optical_import 导入报表）"
            return out
        need = {COL_BEGIN, COL_ME, COL_PORT, COL_COUNTER, COL_VALUE}
        if not need <= cols:
            out["error"] = f"表 {TABLE} 缺列: {sorted(need - cols)}"
            return out
        cur = conn.cursor()
        try:
            cur.execute(f'SELECT MAX({_q(COL_BEGIN)}) FROM {_q(TABLE)}')
            row = cur.fetchone()
            latest = str(row[0]) if row and row[0] else None
            if not latest:
                return out
            cur.execute(
                f'SELECT {_q(COL_ME)}, {_q(COL_PORT)}, {_q(COL_COUNTER)}, {_q(COL_VALUE)} '
                f'FROM {_q(TABLE)} WHERE {_q(COL_BEGIN)} = ?',
                (latest,),
            )
            raw = cur.fetchall()
        finally:
            cur.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[OPTICAL] 读取 %s 失败: %s", TABLE, exc)
        out["error"] = str(exc)
        return out
    finally:
        conn.close()

    rows: dict = {}
    mes = set()
    for me, port, counter, value in raw:
        me = str(me or "").strip()
        port = str(port or "").strip()
        if not me or not port:
            continue
        try:
            val = float(value)
        except (TypeError, ValueError):
            continue
        key = (me.lower(), port.lower())
        slot = rows.setdefault(key, {"out": None, "in": None, "inMin": None})
        counter = str(counter or "").strip()
        if counter == OUT_AVG:
            slot["out"] = val
        elif counter == IN_AVG:
            slot["in"] = val
        elif counter == IN_MIN:
            slot["inMin"] = val
        else:
            # Max/Min of Output 等本次不上色的计数器仍然导入，只是叠加层不用
            continue
        mes.add(me)

    out.update({"rows": rows, "sampledAt": latest, "rowCount": len(raw), "meCount": len(mes)})
    return out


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
        "table": TABLE, "sampledAt": None, "rows": 0, "meCount": 0,
        "totalEdges": len(edges), "matchedEdges": 0,
        "totalLinks": 0, "matchedLinks": 0,
        "totalPorts": 0, "matchedPorts": 0, "warnings": [],
    }
    snap = read_snapshot()
    if snap.get("error"):
        base["warnings"].append(f"optical_unreadable: {snap['error']}")
        return base
    base.update({
        "sampledAt": snap.get("sampledAt"),
        "rows": snap.get("rowCount", 0),
        "meCount": snap.get("meCount", 0),
    })
    if not snap.get("rows"):
        base["warnings"].append("optical_no_data: 光功率表为空，先运行 optical_import 导入 OSS 报表")
        return base

    names = {n["id"]: n.get("name", "") for n in nodes}
    stats = annotate(edges, names, snap, spec)
    base.update(stats)

    m, n = stats["matchedEdges"], stats["totalEdges"]
    if n and m == 0:
        base["warnings"].append(
            f"optical_unmatched: 本层 {n} 条链路没有一条匹配到光功率端口"
            "（报表里的网元/端口名与 UME 拓扑不一致？）")
    elif m < n:
        base["warnings"].append(
            f"optical_partial: 光功率只覆盖 {m}/{n} 条链路（{round(m * 100 / n)}%），"
            "其余端口显示 N/A（不是 0 dBm）")
    logger.info("[OPTICAL] layer=%s 表=%s 采样=%s 行=%d 边=%d/%d 物理链路=%d/%d",
                spec.key, TABLE, base["sampledAt"], base["rows"], m, n,
                stats["matchedLinks"], stats["totalLinks"])
    return base
