# -*- coding: utf-8 -*-
r"""拓扑链路光功率叠加：把端口光功率贴到拓扑边上。

为什么单独成文件
----------------
拓扑取数（UME 8 次调用）与光功率取数（UME 历史性能查询 / 报表导入）是**两条
互不知道对方存在的链路**。本模块只做「把两边对齐」这一件事：按
`(网元名, 端口名)` 把光功率表里**每个网元各自最新**的收/发光功率填进
`ipran_topo_service._aggregate()` 组装出来的 `edges`。结构照 `topo_traffic.py`。

数据源（只读；按层取表，见 `read_snapshot(layer_key)`）
-------------------------------------------------------------
1. **IP RAN 自动采集（首选）**：`IPRAN_OPTICAL_me_1day`，由 `ipran_kpi_sync` 按
   `ipran_kpi_config.json` 的 `IPRAN_OPTICAL` 条目每小时从 UME 历史性能查询采集
   （1 天粒度、回看 48 小时；配置生成见 `optical_kpi_config.py`）。表名从
   `IPRAN_KPI_QUERY_CONFIGS` 读，**不在读端另抄**。`meta.optical.source = "ume"`。
2. **IP RAN 人工导入（兜底）**：`ipran_optical_power`，`optical_import` 从 OSS 报表导入的
   8 列 EAV 快照（便携/回退库同样落在 `data/ipran_ume/ipran_ume_kpi.sqlite3`）。
   自动采集表为空/不可用时才读它，`meta.optical.source = "import"`，并带
   `optical_source_import` 警告 —— 让用户知道当前看到的不是自动采集的数据。
3. **DWDM 当前性能**：`DWDM_OPTICAL_me_15mins`，由 `dwdm_optical_sync` 每 15 分钟从 UME
   当前性能保存查询采集（`gr=900`，见 `dwdm_power.py`）。DWDM **没有导入兜底**，
   表空/不可用就返回 `optical_unreadable` / `optical_no_data`。
   UME 的 DWDM 逻辑拓扑每个跨站 span 只登记**一个方向**；读端按「同一站点对、同 ME
   同 shelf 的伙伴板卡」把反向方向的 OTS_TTP So/Si 配对出来，明细行标
   `inferred: true`（反向方向是推断，不是拓扑链路）。
4. **DWDM 设计值**：OSS 报表《Optical Attenuation Report》的 `Design Value` 列，
   由 `dwdm_design.py` 固化成 `dwdm_design_values.json`（14 条跨站链路）。
   `meta.optical.design` 用「实测衰耗 > 设计值 = 超设计」判定每条链路，结果同时供
   门户「关键服务监控 · DWDM」卡与拓扑下钻使用。没有设计值配置时该字段带 `error`，
   界面必须显示「无法判定」，不能当成全部正常。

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
   明细（`opticalPorts`）**不截断**：拓扑边现在返回全部物理链路名，每条两端各一行，
   抽屉整体滚动展示（2026-12-08 用户要求「隐藏的也要显示」）。

已知限制（界面必须如实体现，不要静默）
--------------------------------------
- **IP RAN 的 UME 历史查询每天只给出「已完成的那一天」**（1 天粒度）：实测 2026-12-07
  15:03 的查询返回 12-05、12-06 两天，没有当天的部分日。所以 IP RAN 页面上是**上一自然日**
  的日均值；DWDM 例外，它是当前 15 分钟区间的进行中值。两种情况 `meta.optical.sampledAt`
  都必须标出来，不能笼统当实时值。
- 只有采集/报表里出现过的网元/端口才有值。IP RAN 层 2026-12-06 的快照实测覆盖
  138/144 条折叠边（287 个端口有收光、1474 个端口有发光）；没有收光计数器的
  端口画灰虚线 + N/A，**不是 0 dBm**。
- **DWDM 的反向方向是推断的**：UME 逻辑拓扑每 span 只登记一条单向链路，反向板卡
  按同 ME 同 shelf 的伙伴板卡配对（`_pick_reverse_port`），明细行标
  `inferred: true`。同一站点对有多条并行 span 时配对可能不唯一，界面必须把
  「推断」标出来，不能当 UME 拓扑事实。
- `Measure Object` 与拓扑端口名是**大小写不敏感精确匹配**，不做近似匹配。
"""
from __future__ import annotations

import logging
import re

from backend.database import get_raw_connection
from backend.dialect_helpers import table_columns
from backend.services.ipran.ipran_ume_kpi_service import IPRAN_KPI_QUERY_CONFIGS
from backend.services.ipran_topo import dwdm_design, dwdm_power, layers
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

# 每条物理链路两端各一行；不再限制行数（用户要求 Link details 显示全部）。



def _q(name: str) -> str:
    """双引号标识符：列名带空格/括号，PG 与 SQLite 都认。"""
    return '"' + str(name).replace('"', '""') + '"'


def _sync_table_name(layer_key: str = "ipran") -> str | None:
    """该层自动采集表名。

    - `ipran`：来自 `ipran_kpi_sync` 的 `IPRAN_OPTICAL` 配置（不在这里另抄）；
    - `dwdm`：由 `dwdm_power` 当前性能查询任务写入（表名只有一个来源）；
    - 其余层暂未接入自动采集，返回 None（不读 IP RAN 那张表 —— 网元集合不重叠，
      混读只会让 `meta.optical` 的 sampledAt/覆盖率对不上）。
    """
    if layer_key == "dwdm":
        return dwdm_power.TABLE
    if layer_key != "ipran":
        return None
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
    2026-12-07 实测）。IP RAN 表是 1 天粒度、各 ME 的「最新一天」可能差一天；
    DWDM 表是 15 分钟快照、各 ME 的写入时刻相同。两种都按 ME 取各自最新，
    才不会整台网元消失；`sampledAt` 报被最多网元采用的那个时刻。

    `Counter Value` 里的 `-60.00(Incomplete)` 是 UME 明确标注的**不完整值**，
    当作没有数据跳过 —— 照数字面量取 -60 会让该端口在图上被染成最差一级。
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
        text = str(value).strip() if value is not None else ""
        if not text or "incomplete" in text.lower():
            continue
        try:
            val = float(text)
        except ValueError:
            continue
        field = _COUNTER_FIELD.get(str(counter or "").strip())
        if field is None:
            # Max/Min of Output 等本次不上色的计数器随行入库，但不进这个最小集
            continue
        slot = rows.setdefault((me.lower(), port.lower()),
                               {"out": None, "in": None, "inMin": None, "port": port})
        slot[field] = val
        mes.add(me)
        votes[stamp] = votes.get(stamp, 0) + 1

    sampled = max(votes.items(), key=lambda kv: (kv[1], kv[0]))[0] if votes else None
    return {"rows": rows, "sampledAt": sampled, "rowCount": len(raw), "meCount": len(mes)}


def read_snapshot(layer_key: str = "ipran") -> dict:
    """读该层的光功率快照。

    - `ipran`：优先 UME 自动采集表（`IPRAN_OPTICAL` 配置），读不到再退到人工导入的
      报表（`ipran_optical_power`）；这条兜底只对 IP RAN 成立。
    - `dwdm`：只读 `dwdm_power` 任务写的当前性能快照，没有导入兜底。
    - 其余层：返回空快照（`error` 说明未接入），拓扑照常出图、只把 `optical_*`
      警告带给前端。

    返回 ``{"rows": {(me.lower(), port.lower()): {"out","in","inMin"}},
    "sampledAt": str|None, "rowCount": int, "meCount": int,
    "source": "ume"|"import"|None, "table": str|None, "error": str|None}``。

    表不存在 / 空表 / 读库失败都只转成 `error`，不让叠加数据把拓扑取数带崩。
    """
    layer_key = str(layer_key or "ipran").lower()
    out = _empty_snapshot()
    sync_table = _sync_table_name(layer_key)
    if layer_key not in ("ipran", "dwdm"):
        out["error"] = f"layer {layer_key} 尚未接入光功率自动采集"
        return out
    try:
        conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=20)
    except Exception as exc:  # noqa: BLE001 - 库不可用时拓扑仍要能出图
        out["error"] = str(exc)
        return out
    try:
        if sync_table:
            try:
                got = _read_table(conn, sync_table)
                if got["rows"]:
                    return {**out, **got, "source": "ume", "table": sync_table}
                out["error"] = (
                    f"光功率自动采集表 {sync_table} 为空（任务尚未跑过，或上游暂时没有数据）")
            except Exception as exc:  # noqa: BLE001 - 表还没建（首次采集前）
                out["error"] = f"光功率自动采集表 {sync_table} 不可用: {exc}"
            if layer_key == "dwdm":
                # DWDM 没有人工导入兜底：返回明确的空快照，让页面显示 N/A + 警告
                return out
            logger.debug("[OPTICAL] 自动采集表 %s 为空，回退导入报表", sync_table)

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


# `/r=0/sh=<shelf>/sl=<slot>` 的板卡名，例如 `SEOBA2220[0-2-8]`。
# 板卡名本身不含连字符；`[sh-sl]` 之后的 `-` 才是端口部分的分隔符。
_DWDM_MO_RE = re.compile(
    r"^(?P<board>[^\-]+)\[(?P<shelf>\d+-\d+)-(?P<slot>\d+)\]-(?P<rest>.+)$")


def _mo_parts(mo: str):
    """`SEOBA2220[0-2-8]-OTS_TTP_So:1(OUT)` → (board, shelf, slot, rest)。"""
    m = _DWDM_MO_RE.match(mo or "")
    if not m:
        return None
    return m.group("board"), m.group("shelf"), int(m.group("slot")), m.group("rest")


def _dwdm_port_index(rows: dict) -> dict:
    """按 ME 建立 OTS 线路端口的索引（供反向方向配对用）。

    只收 `OTS_TTP_So/Si`，因为反向方向只可能是线路侧 OUT→IN；Inside/OMS/Mntr
    的端口和收发方向不构成一条跨站光纤。索引键已小写（`rows` 的键就是小写）。
    """
    index: dict = {}
    for (me, mo), row in (rows or {}).items():
        parts = _mo_parts(mo)
        if not parts:
            continue
        rest = parts[3].upper()
        if "OTS_TTP" not in rest:
            continue
        index.setdefault(me, []).append({
            "mo": str(row.get("port") or mo), "key": mo,
            "board": parts[0], "shelf": parts[1], "slot": parts[2],
            "out": "OTS_TTP_SO:" in rest, "in": "OTS_TTP_SI:" in rest,
            "row": row,
        })
    return index


def _pick_reverse_port(index: dict, me: str, shelf: str, slot: int,
                       want_out: bool, used: set, known_board: str):
    """在 `me` 上挑反向方向的 OTS 端口。

    优先级（2026-12-08 实测的板卡配对规律）：
    1. 同 shelf 的**伙伴板卡**（OTU/OLP 成对，如 EONA3120[0-2-6] → SEOBA2220[0-2-8]）；
    2. 同 shelf 的同一块板卡的另一个方向端口（有些站两块方向在同一板上）；
    3. 其它 shelf 的伙伴板卡 / 同一板卡（兜底，标记为推断）。
    同档内取 slot 最近、再按端口名排序，保证同一份数据每次配对结果稳定。
    """
    cands = []
    for p in index.get(me.lower(), []):
        if (me.lower(), p["key"]) in used:
            continue
        if want_out and (not p["out"] or p["row"].get("out") is None):
            continue
        if not want_out and (not p["in"] or p["row"].get("in") is None):
            continue
        same_shelf = p["shelf"] == shelf
        partner = p["board"].upper() != (known_board or "").upper()
        rank = 0 if (same_shelf and partner) else \
            1 if same_shelf else 2 if partner else 3
        cands.append((rank, abs(p["slot"] - slot), p["slot"], p["key"]))
    if not cands:
        return None
    best = min(cands)
    key = best[3]
    hit = next(p for p in index[me.lower()] if p["key"] == key)
    return {"mo": hit["mo"], "key": key, "row": hit["row"]}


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
        "totalPorts": 0, "matchedPorts": 0, "inferredLinks": 0,
    }
    rows = snapshot.get("rows") or {}
    if not rows:
        return stats

    # DWDM 的拓扑层每个跨站 span 只登记一个方向；反向方向按同 ME 同 shelf 的伙伴
    # 板卡在光功率快照里配对（见 `_pick_reverse_port`），只对 DWDM 生效。
    dwdm = spec.key == "dwdm"
    index = _dwdm_port_index(rows) if dwdm else {}

    for edge in edges:
        s_name = node_names.get(edge.get("s"), "")
        t_name = node_names.get(edge.get("t"), "")
        detail: list = []
        # 反向配对是「每条边独立」的：used/known 不能跨边复用，否则先处理的边
        # 会把后面边的反向端口占掉（2026-12-08 联调时踩过）。
        used: set = set()
        known: list = []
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
            if dwdm:
                used.add((me_a.lower(), port_a.lower()))
                used.add((me_b.lower(), port_b.lower()))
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
                row = _end_row(me, port, side, peer_me, peer_port, mine, peer)
                # 明细行记住自己所属的 UME 物理链路：Link details 的「设计值」列
                # 按链路名取 dwdm_design 的基准（折叠边里可能混着并行链路）。
                row["linkName"] = link_name
                detail.append(row)
                rx = mine.get("in")
                if rx is not None and (worst_rx is None or rx < worst_rx):
                    worst_rx = rx
                loss = detail[-1]["lossDb"]
                if loss is not None and (worst_loss is None or loss > worst_loss):
                    worst_loss = loss
            if dwdm:
                if row_a and row_a.get("out") is not None:
                    known.append((me_a, port_a, me_b, port_b, link_name))
                elif row_b and row_b.get("out") is not None:
                    known.append((me_b, port_b, me_a, port_a, link_name))

        # 反向方向：拓扑层没有登记，按「同 ME 同 shelf 的伙伴板卡」在快照里配对。
        # 只加两端都有值的那一对；配不上就保持 SVG 的单向事实，不硬凑。
        if dwdm and known:
            for src_me, src_port, dst_me, dst_port, link_name in known:
                ps = _mo_parts(src_port)
                pd = _mo_parts(dst_port)
                if not ps or not pd:
                    continue
                rev_src = _pick_reverse_port(
                    index, dst_me, pd[1], pd[2], True, used, pd[0])
                rev_dst = _pick_reverse_port(
                    index, src_me, ps[1], ps[2], False, used, ps[0])
                if not rev_src or not rev_dst:
                    continue
                used.add((dst_me.lower(), rev_src["key"]))
                used.add((src_me.lower(), rev_dst["key"]))
                side_s = "src" if dst_me.lower() == s_name.lower() else "dst"
                side_d = "src" if src_me.lower() == s_name.lower() else "dst"
                row_s = _end_row(dst_me, rev_src["mo"], side_s, src_me,
                                 rev_dst["mo"], rev_src["row"], rev_dst["row"])
                row_d = _end_row(src_me, rev_dst["mo"], side_d, dst_me,
                                 rev_src["mo"], rev_dst["row"], rev_src["row"])
                row_s["inferred"] = True
                row_d["inferred"] = True
                # 推断的反向行仍属于触发它的那条 UME 链路，设计值跟原链路走
                row_s["linkName"] = link_name
                row_d["linkName"] = link_name
                detail.extend([row_s, row_d])
                stats["inferredLinks"] += 1
                stats["totalLinks"] += 1
                stats["matchedLinks"] += 1
                stats["totalPorts"] += 2
                stats["matchedPorts"] += 2
                rx = rev_dst["row"].get("in")
                if rx is not None and (worst_rx is None or rx < worst_rx):
                    worst_rx = rx
                loss = row_s["lossDb"]
                if loss is not None and (worst_loss is None or loss > worst_loss):
                    worst_loss = loss

        if not detail:
            continue
        stats["matchedEdges"] += 1
        # 最差收光排前面：详情表第一行就是这条边最值得看的那端
        detail.sort(key=lambda r: (r["inDbm"] is None, r["inDbm"] if r["inDbm"] is not None else 0))
        edge["rxDbm"] = _round(worst_rx)
        edge["lossDb"] = _round(worst_loss)
        edge["opticalPorts"] = detail
    return stats


def dwdm_design_summary(edges: list, warnings: list | None = None) -> dict:
    """用设计值判定每条 DWDM 跨站链路的实测衰耗是否正常（口径见 dwdm_design.py）。

    设计值配置缺失/损坏时返回带 `error` 的空摘要并追加一条 warning —— 「无法判定」
    本身是异常，不能静默当成「全部正常」或「0 条链路」。
    """
    try:
        return dwdm_design.assess(edges, dwdm_design.load_config())
    except Exception as exc:  # noqa: BLE001 - 坏配置不能把拓扑取数带崩
        logger.warning("[OPTICAL] DWDM 设计值校验不可用: %s", exc)
        if warnings is not None:
            warnings.append(
                f"optical_design_unreadable: 设计值配置不可用（{exc}），无法判断光衰是否正常")
        return dwdm_design.empty_summary(str(exc))


def annotate_edges(edges: list, nodes: list, spec: layers.LayerSpec) -> dict:
    """给 `edges` 就地补 rxDbm / lossDb / opticalPorts，返回要放进 `meta.optical` 的片段。

    任何异常都只转成 warning —— 拓扑本身必须能出图，不能因为光功率表读不到就整层失败。
    """
    base = {
        "table": _sync_table_name(spec.key) or TABLE, "source": None,
        "sampledAt": None, "rows": 0, "meCount": 0,
        "totalEdges": len(edges), "matchedEdges": 0,
        "totalLinks": 0, "matchedLinks": 0,
        "totalPorts": 0, "matchedPorts": 0, "warnings": [],
    }
    snap = read_snapshot(spec.key)
    if snap.get("error"):
        base["warnings"].append(f"optical_unreadable: {snap['error']}")
        return base
    base.update({
        "table": snap.get("table") or base["table"],
        "source": snap.get("source"),
        "sampledAt": snap.get("sampledAt"),
        "rows": snap.get("rowCount", 0),
        "meCount": snap.get("meCount", 0),
    })
    if not snap.get("rows"):
        base["warnings"].append(
            "optical_no_data: 光功率表为空（自动采集还没跑过，或上游暂时没有数据）")
        return base
    if base["source"] == "import":
        # 自动采集断了才会走到这里：这是「数据不是最新链路采来的」异常，必须常驻可见
        base["warnings"].append(
            "optical_source_import: 自动采集表无数据，当前用的是人工导入的光功率报表")

    names = {n["id"]: n.get("name", "") for n in nodes}
    stats = annotate(edges, names, snap, spec)
    base.update(stats)
    # DWDM：用设计值判断每条跨站链路的实测衰耗是否正常（口径见 dwdm_design.py）。
    # 只有 DWDM 有设计值报表；其它层没有基准，不做「假判定」。
    if spec.key == "dwdm":
        base["design"] = dwdm_design_summary(edges, base.get("warnings"))
        # Link details 的光功率明细表逐行显示设计值：按 linkName 贴上同一份
        # 设计值配置里的 designDb；没有设计值的链路不写字段，界面显示 N/A。
        dwdm_design.attach_design_to_rows(edges, base["design"])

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
