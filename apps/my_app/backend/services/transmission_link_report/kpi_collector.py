# -*- coding: utf-8 -*-
"""MW / IPRAN 链路日指标采集（只读查询，口径与门户拓扑/趋势一致）。

- MW：``mw_ume_bw_ultilazation`` 的 UME 日 KPI 本身就是「当天最大值」；同一物理链路
  有 A→B、B→A 两条反向行，按 zte_mw_links 的 A→B 方向只取单向（无方向记录时取 7 天
  累计 TX 较大的端点为主发送方向），每日吞吐取所选行之和、利用率取最大。
- IPRAN：读取 ``ipran_ume`` 15 分钟 KPI（与 ``topo_traffic.kpi_tables()`` 同源），
  按当前 UME IPRAN 拓扑的折叠边端口映射取数；同方向多表重复取最大值，折叠边每时刻
  取组内最忙端口，日峰值=当天最大值，日均=当天 96 个采样的算术平均。
- DWDM：本模块不返回数值（本地只有光功率，没有流量/利用率）。
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from .catalog import IPRAN, LINKS, MW

logger = logging.getLogger("transmission_link_report.collector")


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _site_of(me: Any) -> str:
    r"""UME MW 的 ME 名 → 站名（去掉 (IP)、站号前缀、_NE\d+ 后缀）。"""
    s = re.sub(r"\(.*?\)$", "", str(me or "")).strip()
    s = re.sub(r"^(?:ERA\d+_|\d{3,4}_)", "", s)
    s = re.sub(r"_(?:NE\d+|NE-\d+|UPE\d+)$", "", s, flags=re.I)
    return s.strip()


def _ip_of(me: Any) -> str:
    m = re.search(r"\(([\d.]+)\)\s*$", str(me or ""))
    return m.group(1) if m else ""


def _norm_site(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return tuple(sorted((a.lower(), b.lower()), key=str.lower))


def _r2(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def _fmt_like(sample_ts: str, dt: datetime) -> str:
    """按该表自己的时间戳格式写窗口边界（同 topo_trend._fmt_like，跨表格式不同）。"""
    raw = str(sample_ts or "").strip()
    if "T" in raw:
        suffix = raw[19:] or "+00:00"
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + suffix
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _norm_ts(text: Any) -> str:
    return str(text or "").strip().replace("T", " ")[:19]


# ---------------------------------------------------------------------------
# MW
# ---------------------------------------------------------------------------
def aggregate_mw(days: list[date], raw_rows: list[dict[str, Any]],
                 zte_rows: list[tuple[str, str]]) -> dict[str, dict[str, Any]]:
    """纯函数：把 UME MW 日表原始行按清单聚合为每条 MW 链路的每日指标。"""
    days_s = [d.isoformat() for d in days]

    # zte_mw_links 是物理链路方向真相源：归一化站名对 → (A端归一化名, B端归一化名)
    orient: dict[tuple[str, str], tuple[str, str]] = {}
    for a, b in zte_rows:
        an, bn = _norm_site(a), _norm_site(b)
        if an and bn and an != bn:
            orient[tuple(sorted((an, bn)))] = (an, bn)

    by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in raw_rows:
        a_site, b_site = _site_of(r["ME"]), _site_of(r["Neighbor ME"])
        if not a_site or not b_site:
            continue
        rec = {
            "day": str(r.get("Begin Time") or "")[:10],
            "a": a_site, "b": b_site, "a_ip": _ip_of(r["ME"]), "b_ip": _ip_of(r["Neighbor ME"]),
            "cap": float(r.get("Max Ethernet Tx Capacity(Mbps)") or 0),
            "tx_t": float(r.get("Max Ethernet Tx Throughput(Mbps)") or 0),
            "tx_u": float(r.get("Max Ethernet Tx Utilization(%)") or 0),
            "rx_t": float(r.get("Max Ethernet Rx Throughput(Mbps)") or 0),
            "rx_u": float(r.get("Max Ethernet Rx Utilization(%)") or 0),
        }
        by_pair[_pair_key(a_site, b_site)].append(rec)

    out: dict[str, dict[str, Any]] = {}
    for item in LINKS:
        if item["domain"] != MW or item["kind"] != "mw_kpi":
            continue
        a, b = item["mw_sites"]
        rows = by_pair.get(_pair_key(a, b), [])
        if not rows:
            out[item["id"]] = {"available": False, "days": {}, "warnings": [f"No MW KPI rows: {item['label']}"]}
            continue

        # 同站点对按无序 IP 对切物理链路（同一链路两端各上报一条反向行）
        ip_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            ip_pairs[tuple(sorted((r["a_ip"], r["b_ip"])))].append(r)

        chosen_all: list[dict[str, Any]] = []
        direction_source = ""
        ume_target = ""
        for _ipk, grp in sorted(ip_pairs.items()):
            by_sender: dict[str, float] = defaultdict(float)
            for r in grp:
                by_sender[r["a_ip"]] += r["tx_t"]
            o = orient.get(tuple(sorted((_norm_site(a), _norm_site(b)))))
            chosen: list[dict[str, Any]] = []
            if o:
                chosen = [r for r in grp if _norm_site(r["a"]) == o[0] and _norm_site(r["b"]) == o[1]]
                if not chosen:
                    chosen = [r for r in grp if _norm_site(r["a"]) == o[1] and _norm_site(r["b"]) == o[0]]
                if chosen:
                    direction_source = "zte_mw_links"
            if not chosen:
                src_ip = max(by_sender, key=by_sender.get)
                chosen = [r for r in grp if r["a_ip"] == src_ip]
                direction_source = "7d_tx_max"
            if not chosen:
                chosen = grp
                direction_source = "fallback_all"
            chosen_all.extend(chosen)
            if not ume_target and chosen:
                ume_target = f"{chosen[0]['a']} → {chosen[0]['b']}"

        by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in chosen_all:
            if r["day"] in days_s:
                by_day[r["day"]].append(r)
        metrics_by_day: dict[str, dict[str, Any] | None] = {}
        warnings: list[str] = []
        for d in days_s:
            grp = by_day.get(d, [])
            if not grp:
                metrics_by_day[d] = None
                continue
            tx_u = max(r["tx_u"] for r in grp)
            rx_u = max(r["rx_u"] for r in grp)
            metrics_by_day[d] = {
                "rows": len(grp), "capacity_mbps": _r2(max(r["cap"] for r in grp)),
                "peak_util": _r2(max(tx_u, rx_u)), "tx_util": _r2(tx_u), "rx_util": _r2(rx_u),
                "tx_mbps": _r2(sum(r["tx_t"] for r in grp)), "rx_mbps": _r2(sum(r["rx_t"] for r in grp)),
            }
        # 7 天都没有选出行才视为无数据；只有部分天缺行时保留其它天并给 warning
        if not any(v is not None for v in metrics_by_day.values()):
            out[item["id"]] = {"available": False, "days": {}, "warnings": [f"No MW KPI rows in window: {item['label']}"]}
            continue
        if any(v is None for v in metrics_by_day.values()):
            warnings.append(f"MW KPI rows missing on some dates: {item['label']}")
        out[item["id"]] = {
            "available": True, "ume_target": ume_target, "direction_source": direction_source,
            "days": metrics_by_day, "warnings": warnings,
        }
    return out


def collect_mw(days: list[date], conn=None) -> dict[str, dict[str, Any]]:
    """从主库只读查询指定 7 天窗口的 MW 日 KPI 并聚合。"""
    start = datetime.combine(days[0], datetime.min.time())
    end_excl = datetime.combine(days[-1] + timedelta(days=1), datetime.min.time())
    own = conn is None
    if own:
        from backend.database import get_raw_connection
        conn = get_raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            '''SELECT "Begin Time","ME","Neighbor ME","Max Ethernet Tx Capacity(Mbps)",
                      "Max Ethernet Tx Throughput(Mbps)","Max Ethernet Tx Utilization(%)",
                      "Max Ethernet Rx Throughput(Mbps)","Max Ethernet Rx Utilization(%)"
               FROM "mw_ume_bw_ultilazation" WHERE "Begin Time" >= ? AND "Begin Time" < ?''',
            (start.strftime("%Y-%m-%d %H:%M:%S"), end_excl.strftime("%Y-%m-%d %H:%M:%S")),
        )
        cols = [d[0] for d in cur.description]
        raw = [dict(zip(cols, r)) for r in cur.fetchall()]
        cur.execute('SELECT sit_a_ran_name, site_b_ran_name FROM "zte_mw_links"')
        zte_rows = [(r[0], r[1]) for r in cur.fetchall()]
        cur.close()
    finally:
        if own:
            conn.close()
    return aggregate_mw(days, raw, zte_rows)


# ---------------------------------------------------------------------------
# IPRAN
# ---------------------------------------------------------------------------
def aggregate_ipran(days: list[date], graph: dict[str, Any],
                    rows_by_table: dict[str, list[tuple]]) -> dict[str, dict[str, Any]]:
    """纯函数：按 UME IPRAN 拓扑边 + 15 分钟 KPI 行计算清单内 IPRAN 链路的日指标。

    ``rows_by_table`` 的每行是 ``(ts, me, measure_object, rx_mbps, tx_mbps, rx_util, tx_util)``，
    已由 ``read_ipran_rows`` 统一成 Mbps / 百分比；``None`` 表示该方向/该指标无值。
    """
    from backend.services.ipran_topo import layers, topo_traffic, topo_trend

    days_s = [d.isoformat() for d in days]
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    edges_by_pair: dict[frozenset, list[tuple[dict[str, Any], str, str]]] = defaultdict(list)
    for e in graph.get("edges", []):
        s = nodes.get(e.get("s"), {})
        t = nodes.get(e.get("t"), {})
        sn, tn = s.get("name") or "", t.get("name") or ""
        if sn and tn:
            edges_by_pair[frozenset((sn, tn))].append((e, sn, tn))

    spec = layers.LAYERS["ipran"]
    resolved: dict[str, dict[str, Any]] = {}
    all_mes: set[str] = set()
    for item in LINKS:
        if item["domain"] != IPRAN or item["kind"] not in ("ipran_kpi", "ipran_alias"):
            continue
        pair = frozenset(item["ipran_nodes"] or [])
        cands = edges_by_pair.get(pair, [])
        if not cands:
            resolved[item["id"]] = {"missing": True, "warning": f"UME IPRAN topology device pair not found: {item['label']}"}
            continue
        e, sn, tn = cands[0]
        links = topo_trend.resolve_links(e.get("ports") or [], sn, tn, spec)
        resolved[item["id"]] = {"missing": False, "edge": e, "s": sn, "t": tn,
                               "links": links, "labels": e.get("ports") or []}
        for link in links:
            for side in link["sides"]:
                all_mes.add(side["me"])

    out: dict[str, dict[str, Any]] = {}
    # 先建立每条边的 (ME,端口) → (物理链路序号, 端点信息) 索引
    index_cache: dict[str, tuple] = {}
    for lid, info in resolved.items():
        if info.get("missing"):
            out[lid] = {"available": False, "days": {}, "warnings": [info["warning"]]}
            continue
        index: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
        num_index: dict[tuple[str, Any], tuple[int, dict[str, Any]]] = {}
        for i, link in enumerate(info["links"]):
            for side in link["sides"]:
                index[(side["me"].lower(), side["port"].lower())] = (i, side)
                key = topo_traffic.port_label_key(side["port"])
                if key is not None:
                    num_index[(side["me"].lower(), key)] = (i, side)
        index_cache[lid] = (index, num_index)

    # 逐表处理 KPI 行：rank 0=源端，1=宿端；同方向多表重复取最大值，宿端方向对调
    per_edge: dict[str, dict[tuple[int, str], list]] = defaultdict(dict)
    used_tables: dict[str, set[str]] = defaultdict(set)
    for table, rows in rows_by_table.items():
        for ts, me, mo, rx, tx, rxu, txu in rows:
            ts = _norm_ts(ts)
            for lid, info in resolved.items():
                if info.get("missing"):
                    continue
                index, num_index = index_cache[lid]
                hit = index.get((me.lower(), mo.lower()))
                if hit is None:
                    key = topo_traffic.ifname_key(mo)
                    if key is not None:
                        hit = num_index.get((me.lower(), key))
                if hit is None:
                    continue
                link_no, side = hit
                rank = 0 if side["side"] == "src" else 1
                # 宿端收到 = 源端发出：速率/利用率一起对调
                if side["side"] == "dst":
                    rx, tx = tx, rx
                    rxu, txu = txu, rxu
                r_u = rxu if rxu is not None else topo_traffic.util_pct(rx, side["gb"])
                t_u = txu if txu is not None else topo_traffic.util_pct(tx, side["gb"])
                slot = (link_no, ts)
                cur = per_edge[lid].get(slot)
                if cur is None or rank < cur[2]:
                    per_edge[lid][slot] = [r_u, t_u, rank, rx, tx]
                elif rank == cur[2]:
                    if r_u is not None:
                        cur[0] = r_u if cur[0] is None else max(cur[0], r_u)
                    if t_u is not None:
                        cur[1] = t_u if cur[1] is None else max(cur[1], t_u)
                    if rx is not None:
                        cur[3] = rx if cur[3] is None else max(cur[3], rx)
                    if tx is not None:
                        cur[4] = tx if cur[4] is None else max(cur[4], tx)
                used_tables[lid].add(table)

    for lid, info in resolved.items():
        if info.get("missing"):
            continue
        # (link_no, ts) → 再按时间戳跨物理链路取最大
        series: dict[str, list[Any]] = {}
        for (_link_no, ts), (r_u, t_u, _rank, rx, tx) in per_edge.get(lid, {}).items():
            cur = series.setdefault(ts, [None, None, None, None])
            for j, val in ((0, r_u), (1, t_u), (2, rx), (3, tx)):
                if val is not None and (cur[j] is None or val > cur[j]):
                    cur[j] = val
        metrics_by_day: dict[str, dict[str, Any] | None] = {}
        for d in days_s:
            pts = [v for ts, v in series.items() if ts[:10] == d]
            util_pts = [v for v in pts if v[0] is not None or v[1] is not None]
            mbps_pts = [v for v in pts if v[2] is not None or v[3] is not None]
            if not util_pts and not mbps_pts:
                metrics_by_day[d] = None
                continue

            def _mx(vals):
                vals = [x for x in vals if x is not None]
                return max(vals) if vals else None

            def _av(vals):
                vals = [x for x in vals if x is not None]
                return sum(vals) / len(vals) if vals else None

            per_ts_max = [max(v[0], v[1]) if v[0] is not None and v[1] is not None
                          else (v[0] if v[0] is not None else v[1]) for v in util_pts]
            e = info["edge"]
            metrics_by_day[d] = {
                "samples_util": len(util_pts), "samples_mbps": len(mbps_pts),
                "rx_peak_util": _r2(_mx(v[0] for v in util_pts)),
                "tx_peak_util": _r2(_mx(v[1] for v in util_pts)),
                "peak_util": _r2(_mx(per_ts_max)),
                "avg_util_maxdir": _r2(_av(per_ts_max)),
                "rx_avg_util": _r2(_av(v[0] for v in util_pts)),
                "tx_avg_util": _r2(_av(v[1] for v in util_pts)),
                "rx_peak_mbps": _r2(_mx(v[2] for v in mbps_pts)),
                "tx_peak_mbps": _r2(_mx(v[3] for v in mbps_pts)),
                "rx_avg_mbps": _r2(_av(v[2] for v in mbps_pts)),
                "tx_avg_mbps": _r2(_av(v[3] for v in mbps_pts)),
            }
        warnings: list[str] = []
        day_values = list(metrics_by_day.values())
        has_data = any(v is not None for v in day_values)
        if not has_data:
            warnings.append(f"No IPRAN KPI rows in window: {info['edge'].get('s')}-{info['edge'].get('t')}")
        elif any(v is None for v in day_values):
            warnings.append(f"IPRAN KPI rows missing on some dates: {info['edge'].get('s')}-{info['edge'].get('t')}")
        out[lid] = {
            "available": has_data, "source_device": info["s"], "dest_device": info["t"],
            "gb": e.get("gb"), "port_count": len(e.get("ports") or []),
            "ports": e.get("ports") or [], "used_tables": sorted(used_tables.get(lid, set())),
            "days": metrics_by_day if has_data else {}, "warnings": warnings,
        }
    return out


def read_ipran_rows(conn, table: str, mes: list[str], start: datetime, end: datetime) -> list[tuple]:
    """按表结构读取 15 分钟 KPI 窗口，统一为 (ts,me,mo,rx_mbps,tx_mbps,rx_util,tx_util)。"""
    from backend.dialect_helpers import table_columns
    from backend.services.ipran_topo import topo_traffic

    cols = set(table_columns(conn, table))
    eav = {"Counter", "Counter Value"} <= cols
    wide = {topo_traffic.RX_COUNTER, topo_traffic.TX_COUNTER} <= cols
    bps = {topo_traffic.RX_BPS, topo_traffic.TX_BPS} <= cols
    if not (eav or wide or bps) or not mes:
        return []
    cur = conn.cursor()
    try:
        cur.execute(f'SELECT MAX("Begin Time") FROM "{table}"')
        got = cur.fetchone()
        sample = str(got[0]) if got and got[0] else ""
        if not sample:
            return []
        floor, ceil = _fmt_like(sample, start), _fmt_like(sample, end)
        holds = ",".join("?" * len(mes))
        if eav:
            sql = (f'SELECT "Begin Time","ME","Measure Object","Counter","Counter Value" '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" < ? AND "ME" IN ({holds})')
        elif bps:
            has_util = {topo_traffic.RX_UTIL, topo_traffic.TX_UTIL} <= cols
            util_sql = f',"{topo_traffic.RX_UTIL}","{topo_traffic.TX_UTIL}"' if has_util else ""
            sql = (f'SELECT "Begin Time","ME","Measure Object","{topo_traffic.RX_BPS}","{topo_traffic.TX_BPS}"{util_sql} '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" < ? AND "ME" IN ({holds})')
        else:
            sql = (f'SELECT "Begin Time","ME","Measure Object","{topo_traffic.RX_COUNTER}","{topo_traffic.TX_COUNTER}" '
                   f'FROM "{table}" WHERE "Begin Time" >= ? AND "Begin Time" < ? AND "ME" IN ({holds})')
        cur.execute(sql, [floor, ceil, *mes])
        raw = cur.fetchall()
    finally:
        cur.close()
    out: list[tuple] = []
    for r in raw:
        ts, me, mo = _norm_ts(r[0]), str(r[1] or "").strip(), str(r[2] or "").strip()
        if not ts or not me or not mo or topo_traffic._SUBPORT_RE.search(mo):
            continue
        rx = tx = rxu = txu = None
        if bps:
            rx, tx = topo_traffic.bits_to_mbps(r[3]), topo_traffic.bits_to_mbps(r[4])
            if len(r) >= 7:
                rxu, txu = topo_traffic.frac_to_pct(r[5]), topo_traffic.frac_to_pct(r[6])
        elif eav:
            counter = str(r[3] or "")
            if counter == topo_traffic.RX_COUNTER:
                rx = topo_traffic._to_float(r[4])
            elif counter == topo_traffic.TX_COUNTER:
                tx = topo_traffic._to_float(r[4])
            else:
                continue
        else:
            rx, tx = topo_traffic._to_float(r[3]), topo_traffic._to_float(r[4])
        out.append((ts, me, mo, rx, tx, rxu, txu))
    return out


def collect_ipran(days: list[date], graph: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """从当前 UME IPRAN 拓扑取端口映射，再只读查询 15 分钟 KPI 并聚合。"""
    if graph is None:
        from backend.services.ipran_topo import ipran_topo_service
        graph = ipran_topo_service.build_graph(layer="ipran", force=False, with_traffic=False)
    from backend.services.ipran_topo import layers, topo_traffic, topo_trend

    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    edges_by_pair: dict[frozenset, list[tuple[dict[str, Any], str, str]]] = defaultdict(list)
    for e in graph.get("edges", []):
        sn = nodes.get(e.get("s"), {}).get("name") or ""
        tn = nodes.get(e.get("t"), {}).get("name") or ""
        if sn and tn:
            edges_by_pair[frozenset((sn, tn))].append((e, sn, tn))
    selected: list[tuple[dict[str, Any], str, str, list]] = []
    for item in LINKS:
        if item["domain"] != IPRAN or item["kind"] not in ("ipran_kpi", "ipran_alias"):
            continue
        cands = edges_by_pair.get(frozenset(item["ipran_nodes"] or []), [])
        if not cands:
            continue
        e, sn, tn = cands[0]
        links = topo_trend.resolve_links(e.get("ports") or [], sn, tn, layers.LAYERS["ipran"])
        selected.append((e, sn, tn, links))
    mes = sorted({side["me"] for _e, _sn, _tn, links in selected
                  for link in links for side in link["sides"]})
    rows_by_table: dict[str, list[tuple]] = {}
    if mes:
        from backend.database import get_raw_connection
        start = datetime.combine(days[0], datetime.min.time())
        end = datetime.combine(days[-1] + timedelta(days=1), datetime.min.time())
        conn = get_raw_connection(str(topo_traffic.DB_PATH), logical_name="ipran_ume", timeout=30)
        try:
            for table in topo_traffic.kpi_tables():
                try:
                    rows_by_table[table] = read_ipran_rows(conn, table, mes, start, end)
                except Exception as exc:  # 表缺失/不可读只跳过该表，不拖崩其它表
                    logger.debug("[LINK-REPORT] IPRAN 表 %s 跳过: %s", table, exc)
        finally:
            conn.close()
    result = aggregate_ipran(days, graph, rows_by_table)
    meta = graph.get("meta") or {}
    if meta.get("stale"):
        for v in result.values():
            if v.get("available"):
                v.setdefault("warnings", []).append("IPRAN topology mapping came from stale cache")
    return result
