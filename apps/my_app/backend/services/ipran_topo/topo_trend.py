# -*- coding: utf-8 -*-
r"""链路流量趋势（下钻抽屉里的面积图）：给一条拓扑边按时间轴取收发利用率。

与 `topo_traffic.py` 的分工
-------------------------
`topo_traffic.py` 只把**最新一个采样时刻**的利用率贴到图上（决定连线颜色）；
本模块把**同一条边**的历史按时间拉出来，供「点链路 → 下钻」画趋势。

口径不另写一套，全部复用 `topo_traffic` 的纯函数，保证「图上的数」与「趋势的点」
对得上：

- 端口从链路名解析：`parse_link_ports`（拿这条边两端已知的网元名卡首尾，不按分隔符切）；
- 方向：源端 `Send` = 源→宿（`tx`），源端 `Receive` = 宿→源（`rx`）；源端没采到时
  退到宿端并把两个方向**对调**；
- 利用率 = `Mbps ÷ (GB × 1000) × 100`，端口速率解析不出（`ETH:` 之类）的端口不参与
  （不是算成 0%）；
- 一条折叠边有 n 条物理链路时，**每个时刻取组内最大**（与图上同一条规则：让最先
  拥塞的那条浮现），两个方向各自取。
- `-SubPort:N` 行一律跳过（与端口行重复）。

窗口
----
`hours`（默认 24，上限 168）。只查该边两端网元（最多 2 个 ME）在窗口内的行：
IP RAN 整层表 24 小时 ≈ 2 ME × 78 行/采样 × 96 采样 ≈ 1.5 万行，PG 上 ~0.2s。

时间戳格式（踩过的坑）
----------------------
库里**同一张表内**格式一致，但**表与表之间不同**：`2026-12-07 11:15:00` 与
`2026-12-07T10:30:00+00:00` 两种都真实存在。窗口下界必须按**该表自己的格式**拼，
不能统一拼成 `YYYY-MM-DD HH:MM:SS` —— `"2026-12-07T10:30:00+00:00" >= "2026-12-07 10:30:00"`
在字典序下成立（`'T' > ' '`），会把窗口外的行全放进来。返回给前端的 `t` 统一裁成
`YYYY-MM-DD HH:MM:SS`，前端只管格式化显示。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from backend.database import get_raw_connection
from backend.dialect_helpers import table_columns
from backend.services.ipran_topo import layers
from backend.services.ipran_topo.topo_traffic import (
    DB_PATH,
    RX_BPS,
    RX_COUNTER,
    RX_UTIL,
    TX_BPS,
    TX_COUNTER,
    TX_UTIL,
    _SUBPORT_RE,
    bits_to_mbps,
    frac_to_pct,
    ifname_key,
    kpi_tables,
    parse_link_ports,
    port_label_key,
    util_pct,
)

logger = logging.getLogger("ipran_topo")

# 返回给前端的点上限：15 分钟粒度 × 7 天 = 672 个，留一点余量即可
MAX_POINTS = 800
# 窗口上限（小时）：再长就该走导出/报表，不该塞进抽屉里的面积图
MAX_HOURS = 168


# ----------------------------------------------------------------------------
# 时间戳
# ----------------------------------------------------------------------------
def _parse_ts(text: str):
    """`2026-12-07 11:15:00` / `2026-12-07T10:30:00+00:00` → naive datetime（取前 19 位）。"""
    s = str(text or "").strip().replace("T", " ")
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _fmt_like(sample_ts: str, dt) -> str:
    """按 `sample_ts` 自己的格式，把 `dt` 写成可比较的时间串。

    格式只有两种，且同表内一致：
    - `2026-12-07 11:15:00`（空格 + 无时区）
    - `2026-12-07T10:30:00+00:00`（ISO + 偏移）
    """
    raw = str(sample_ts or "").strip()
    if "T" in raw:
        suffix = raw[19:] or "+00:00"       # 保留原有的偏移写法（+00:00 等）
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + suffix
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _window_bounds(max_ts: str, hours: float) -> tuple:
    """窗口 `[now - hours, now]`，按表的格式写。

    为什么用 `now` 而不是「表的 MAX」当终点（2026-12-07 实测）：
    个别网元时钟快 8 小时（IP RAN 整层表的 6120HS_SKD_COW 一带），表的全局 MAX
    会落在那个「未来时刻」上。拿它当终点，窗口整体后移 8 小时 —— 24 小时的图只剩
    16 个点，且右端出现未来时间戳。用 now 卡住两头，所有网元落在同一条时间轴上；
    超前网元超出 now 的那部分行不画（它们的标签本来就还没到）。
    """
    from datetime import timezone as _tz
    now = datetime.now(_tz.utc).replace(tzinfo=None, microsecond=0)
    return _fmt_like(max_ts, now - timedelta(hours=float(hours))), _fmt_like(max_ts, now)


def _norm_ts(text: str) -> str:
    """统一成 `YYYY-MM-DD HH:MM:SS`（前端格式化 / 排序都吃这一种）。"""
    s = str(text or "").strip().replace("T", " ")
    return s[:19]


# ----------------------------------------------------------------------------
# 端口解析（与 topo_traffic.annotate 的取向完全一致）
# ----------------------------------------------------------------------------
def resolve_links(link_names, s_name: str, t_name: str, spec: layers.LayerSpec) -> list:
    """把这条边的物理链路名拆成「链路 → 两个端点」的清单。

    返回 `[{link, sides: [{me, port, gb, side}]}]`，`sides` 里可能出现**两端都在**
    （哪一端采到就用哪一端），也可能只剩一端（另一端端口名解析不出速率，如 ETH）。

    ⚠ 不能只留「源端能解析速率」的那一端（2026-12-07 实测踩过）：KPI 采集是
    按网元配的，很多链路**只有宿端那台设备在采**（如 `89MW02 ↔ 9000-8EA_SPE02`，
    89MW02 是微波、没有性能数据，数据全在 9000 那侧）。按 gb 优先挑源端会把整条
    边的趋势挑成空的，而图上明明有数。所以两端都收，取数时**源端优先、宿端兜底
    并对调方向** —— 与 `topo_traffic.annotate` 的取向一致。
    """
    out = []
    for link_name in link_names or []:
        pair = parse_link_ports(link_name, s_name, t_name)
        if pair is None:
            continue
        (me_a, port_a), (me_b, port_b) = pair
        if me_a.lower() == s_name.lower():
            (src_me, src_port), (dst_me, dst_port) = (me_a, port_a), (me_b, port_b)
        else:
            (src_me, src_port), (dst_me, dst_port) = (me_b, port_b), (me_a, port_a)
        sides = []
        # 两端都收：交换机 PM 表按 ifName 存，利用率是 UME 直接给的，ETH 这类
        # 解析不出速率的端口也有数（所以不能按 gb 过滤掉）。
        gb_src = layers.speed_gb(src_port, spec)
        sides.append({"me": src_me, "port": src_port, "gb": gb_src, "side": "src"})
        gb_dst = layers.speed_gb(dst_port, spec)
        sides.append({"me": dst_me, "port": dst_port, "gb": gb_dst, "side": "dst"})
        if sides:
            out.append({"link": link_name, "sides": sides})
    return out


# ----------------------------------------------------------------------------
# 取数
# ----------------------------------------------------------------------------
def _table_series(conn, table: str, mes: list, hours: float) -> tuple:
    """读一张表在窗口内、这些网元上的收发速率/利用率。返回 (rows, floor)。

    rows: [(ts_text, me, measure_object, rx_mbps, tx_mbps, rx_util, tx_util)]

    交换机表（`IPCORE_SWITCHES`）的 `Measure Object` 是 ifName、速率是 bit/s、
    利用率是 0~1 小数；这里统一换算成 Mbps 与百分比，`rx_util/tx_util` 只有
    交换机表才有（其它表返回 None，由调用方按端口速率现算）。
    """
    cols = set(table_columns(conn, table))
    eav = {"Counter", "Counter Value"} <= cols
    wide = {RX_COUNTER, TX_COUNTER} <= cols
    bps = {RX_BPS, TX_BPS} <= cols
    has_util = bps and {RX_UTIL, TX_UTIL} <= cols
    if not (eav or wide or bps) or not mes:
        return [], ""

    cur = conn.cursor()
    try:
        cur.execute(f'SELECT MAX("Begin Time") FROM "{table}"')
        got = cur.fetchone()
        max_ts = got[0] if got else None
        if not max_ts:
            return [], ""
        floor, ceil = _window_bounds(str(max_ts), hours)
        if not floor:
            return [], ""

        holds = ",".join("?" * len(mes))
        if eav:
            sql = (f'SELECT "Begin Time","ME","Measure Object","Counter","Counter Value" '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" <= ? AND "ME" IN ({holds})')
        elif bps:
            util_sql = f',"{RX_UTIL}","{TX_UTIL}"' if has_util else ""
            sql = (f'SELECT "Begin Time","ME","Measure Object","{RX_BPS}","{TX_BPS}"{util_sql} '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" <= ? AND "ME" IN ({holds})')
        else:
            sql = (f'SELECT "Begin Time","ME","Measure Object","{RX_COUNTER}","{TX_COUNTER}" '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" <= ? AND "ME" IN ({holds})')
        cur.execute(sql, [floor, ceil, *mes])
        raw = cur.fetchall()
    finally:
        cur.close()

    out = []
    for r in raw:
        rxu = txu = None
        if bps:
            rx, tx = bits_to_mbps(r[3]), bits_to_mbps(r[4])
            if has_util:
                rxu, txu = frac_to_pct(r[5]), frac_to_pct(r[6])
        elif eav:
            counter = str(r[3] or "")
            if counter == RX_COUNTER:
                rx, tx = r[4], None
            elif counter == TX_COUNTER:
                rx, tx = None, r[4]
            else:
                continue
        else:
            rx, tx = r[3], r[4]
        out.append((str(r[0] or ""), str(r[1] or "").strip(), str(r[2] or "").strip(),
                    rx, tx, rxu, txu))
    return out, floor


def build_trend(link_names, s_name: str, t_name: str, spec: layers.LayerSpec,
                hours: float = 24) -> dict:
    """一条边的收发利用率时间序列。

    返回
    ----
    ```
    {
      "hours": 24,
      "points": [{"t": "2026-12-07 10:30:00", "rx": 12.34, "tx": 45.67}, ...],  # 按时间升序
      "ports":  [{"me","port","gb","side"}, ...],   # 参与计算的端口（界面用来标注取数端）
      "tables": ["IPRAN_ALL_me_15mins"],
      "warnings": ["trend_no_ports: ..."]           # 空结果时说明原因，不让界面猜
    }
    ```
    缺一个方向时该字段是 `null`（不是 0）—— 与图上「没有数据 ≠ 0%」同一约定。

    每个时刻的取向（与 `topo_traffic.annotate` 一致）：**每条物理链路优先用源端**
    那一口的收发；该时刻源端没有行才退到宿端并**对调**方向。多张表里同一端口
    同一时刻都出现时取较大值。最后跨物理链路**取最大**（一条边折叠了 n 条链时，
    让最先拥塞的那条浮现）。
    """
    hours = max(1, min(float(hours or 24), MAX_HOURS))
    links = resolve_links(link_names, s_name, t_name, spec)
    ports_public = [s for link in links for s in link["sides"]]
    base = {"hours": hours, "points": [], "ports": ports_public, "tables": [], "warnings": []}
    if not links:
        base["warnings"].append(
            "trend_no_ports: 这条边的端口名解析不出速率（ETH 之类）或与两端网元对不上，没有可画的趋势")
        return base

    # (网元, 端口) -> (第几条物理链路, 端点信息)
    index = {}
    # (网元, 端口标签的数字键) -> 同上：交换机 PM 表按 ifName 存行，用结构键对上
    num_index = {}
    for i, link in enumerate(links):
        for side in link["sides"]:
            index[(side["me"].lower(), side["port"].lower())] = (i, side)
            key = port_label_key(side["port"])
            if key is not None:
                num_index[(side["me"].lower(), key)] = (i, side)
    mes = sorted({side["me"] for link in links for side in link["sides"]})

    # (链路序号, 时刻) -> [rx, tx, 端点优先级(0=源端)]
    per_link = {}
    used = []
    conn = get_raw_connection(str(DB_PATH), logical_name="ipran_ume", timeout=20)
    try:
        for table in kpi_tables():
            try:
                rows, _floor = _table_series(conn, table, mes, hours)
            except Exception as exc:  # 表不存在 / 结构不认识：跳过，不影响其它表
                logger.debug("[TREND] 表 %s 跳过: %s", table, exc)
                continue
            if not rows:
                continue
            used.append(table)
            for ts_text, me, mo, rx, tx, rxu, txu in rows:
                if not me or not mo or _SUBPORT_RE.search(mo):
                    continue
                hit = index.get((me.lower(), mo.lower()))
                if hit is None:
                    key = ifname_key(mo)
                    if key is not None:
                        hit = num_index.get((me.lower(), key))
                if hit is None:
                    continue
                link_no, side = hit
                if side["side"] == "dst":
                    # 宿端「收到」= 源端「发出」：速率与利用率一起对调
                    rx, tx = tx, rx
                    rxu, txu = txu, rxu
                r_ = rxu if rxu is not None else util_pct(rx, side["gb"])
                t_ = txu if txu is not None else util_pct(tx, side["gb"])
                rank = 0 if side["side"] == "src" else 1
                key = (link_no, _norm_ts(ts_text))
                cur = per_link.get(key)
                if cur is None:
                    per_link[key] = [r_, t_, rank]
                elif rank < cur[2]:
                    per_link[key] = [r_, t_, rank]      # 源端有数据，压掉宿端
                else:
                    if r_ is not None:
                        cur[0] = r_ if cur[0] is None else max(cur[0], r_)
                    if t_ is not None:
                        cur[1] = t_ if cur[1] is None else max(cur[1], t_)
    finally:
        conn.close()

    # 跨物理链路：每个时刻取组内最大
    series = {}
    for (_link_no, stamp), (r_, t_, _rank) in per_link.items():
        cur = series.get(stamp)
        if cur is None:
            cur = series[stamp] = [None, None]
        if r_ is not None and (cur[0] is None or r_ > cur[0]):
            cur[0] = r_
        if t_ is not None and (cur[1] is None or t_ > cur[1]):
            cur[1] = t_

    points = [
        {"t": stamp, "rx": v[0], "tx": v[1]}
        for stamp, v in sorted(series.items())
        if v[0] is not None or v[1] is not None
    ]
    if len(points) > MAX_POINTS:
        points = points[-MAX_POINTS:]
    base["points"] = points
    base["tables"] = used
    if not points:
        base["warnings"].append(
            f"trend_no_data: 近 {hours:g} 小时这些端口没有采样行（采集未覆盖或表里还没这批端口）")
    return base
