# -*- coding: utf-8 -*-
"""位置页右下角「按州（county）统计」表格的离线数据生成（覆盖 / 用户样本 / 站点 / 人口 / 综合评估）。

County statistics for the Location page (coverage / user samples / sites / population / composite).

## 状态 / Status（2026-12-03）

**本模块没有登记为定时任务，也没有挂进 `ngi_composite.run_ngi_composite`**——目前由人工运行（见文末 `__main__`），
产出静态文件 `layers/county_stats.json`（约 10 KB）。要随每周日 04:00 的 `ngi_composite_build` 一起刷新，
需要在 `run_ngi_composite()` 末尾加几行调用本模块（见文末 `refresh_after_composite`），属于改后端任务代码，
需要用户同意；本模块文件本身是新增的，不被任何现有进程 import，所以放在这里不影响运行中的服务。

## 做什么（全部只读；DB 模式只做 SELECT）

州界：复用项目已有的 `backend/data/gis/liberia_counties.geojson`（15 个 county，与地图上画的州界是同一份数据；
坐标是 [lat, lon]，也兼容标准 GeoJSON 的 [lon, lat]）。点在多边形内按奇偶规则判定（numpy 射线法，不依赖 shapely）。

| 指标 | 口径 |
| --- | --- |
| 覆盖 | 50 m 覆盖网格（kpi=LTE_RSRP）的格点中心落在哪个州；每格按「档位平均 RSRP」分 好（≥ -95）/ 中（-105 ~ -95）/ 弱（< -105）；平均 RSRP 按样本数加权 |
| 用户样本 | 同一批 50 m 格点的 `total_sample_points` 求和（是采样点数，不是真实用户数） |
| 站点 | 2G / 3G / 4G / 5G 各自按「站点 ID」去重（4G/2G/3G 用 enodeb_id，5G 用 gnb_id），位置取该站点的站点坐标；同时给出各制式小区数 |
| 人口 | `pop_hrsl_200m.npz`（Meta HRSL，已汇总到 200 m 网格）每格中心落在哪个州后求和；人口密度 = 人口 / 州面积 |
| 综合评估 | 200 m 综合标签（`ngi_composite.compute`）每格中心落在哪个州后按标签计格数 |
| 州面积 | 多边形在 UTM 29N 下的平面面积（外环减内环） |

州界外的点（海上 / 国界外 / 州界与栅格轻微错位）不丢，单列在 `outside`；`national` 是全国合计，
`counties` 之和 + `outside` = `national`，前端表格的「合计」行取 `total`（= 州内之和）。

输出（原子替换）：`composite_200m` 同目录（`frontend/public/layers` 与 `_fe_dist/layers`）的 `county_stats.json`。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from backend.services.ngi_data import ngi_composite as nc

logger = logging.getLogger(__name__)

RATS = nc.RATS
LABELS = nc.LABELS
STATS_FILE = "county_stats.json"
VERSION = 1


def default_geojson_path() -> Path:
    return nc._paths()[0] / "backend" / "data" / "gis" / "liberia_counties.geojson"


# ------------------------------------------------------------------ 州界
def load_counties(path=None) -> list[dict]:
    """读州界 GeoJSON → [{key, name, rings:[(lon[], lat[])], bbox, area_km2}]。"""
    j = json.loads(Path(path or default_geojson_path()).read_text(encoding="utf-8"))
    out = []
    for f in j["features"]:
        pr = f.get("properties") or {}
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        rings = []
        for poly in polys:
            for ring in poly:
                a = np.asarray(ring, dtype=np.float64)
                # 项目里的文件是 [lat, lon]；标准 GeoJSON 是 [lon, lat]。利比里亚纬度 4~9、经度 -12~-7，据此判别
                if 3.0 <= a[0, 0] <= 10.0 and -13.0 <= a[0, 1] <= -6.0:
                    lat, lon = a[:, 0], a[:, 1]
                else:
                    lon, lat = a[:, 0], a[:, 1]
                rings.append((lon, lat))
        allx = np.concatenate([r[0] for r in rings])
        ally = np.concatenate([r[1] for r in rings])
        name = str(pr.get("db_name") or pr.get("name"))
        out.append({"key": name, "name": name, "rings": rings,
                    "bbox": (float(allx.min()), float(allx.max()), float(ally.min()), float(ally.max())),
                    "area_km2": _area_km2(rings)})
    return out


def _area_km2(rings) -> float:
    """奇偶规则下的面积：每个环取绝对面积，按环的包含深度加减（外环 +、内环 -）。环很少，直接两两判包含。"""
    areas, pts = [], []
    for lon, lat in rings:
        e, n = nc.utm29_fwd(lon, lat)
        a = 0.5 * float(np.sum(e[:-1] * n[1:] - e[1:] * n[:-1]) + e[-1] * n[0] - e[0] * n[-1])
        areas.append(abs(a))
        pts.append((float(lon[0]), float(lat[0])))
    total = 0.0
    for i, (lon, lat) in enumerate(rings):
        depth = sum(1 for j, r in enumerate(rings) if j != i and bool(_ring_contains(r, pts[i][0], pts[i][1])))
        total += areas[i] if depth % 2 == 0 else -areas[i]
    return total / 1e6


def _ring_contains(ring, x, y):
    lon, lat = ring
    return _crossing(lon, lat, np.array([x]), np.array([y]))[0]


def _crossing(rx, ry, px, py) -> np.ndarray:
    """奇偶射线法：点 (px, py) 在环 (rx, ry) 内 → True。逐边向量化。"""
    inside = np.zeros(px.shape, dtype=bool)
    x1, y1 = rx[:-1], ry[:-1]
    x2, y2 = rx[1:], ry[1:]
    for a, b, c, d in zip(x1, y1, x2, y2):
        if b == d:
            continue
        m = (b > py) != (d > py)
        if not m.any():
            continue
        xi = a + (py[m] - b) * (c - a) / (d - b)
        flip = px[m] < xi
        idx = np.flatnonzero(m)[flip]
        inside[idx] ^= True
    return inside


def assign_counties(lon, lat, counties) -> np.ndarray:
    """每个点所在州的下标（-1 = 州界外）。bbox 预筛 + 已归属的点不再参与后面的州。"""
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    res = np.full(len(lon), -1, dtype=np.int32)
    todo = np.flatnonzero(~(np.isnan(lon) | np.isnan(lat)))
    for k, c in enumerate(counties):
        x0, x1, y0, y1 = c["bbox"]
        cand = todo[(lon[todo] >= x0) & (lon[todo] <= x1) & (lat[todo] >= y0) & (lat[todo] <= y1)]
        if not cand.size:
            continue
        px, py = lon[cand], lat[cand]
        inside = np.zeros(cand.shape, dtype=bool)
        for rx, ry in c["rings"]:
            inside ^= _crossing(rx, ry, px, py)
        hit = cand[inside]
        res[hit] = k
        todo = np.setdiff1d(todo, hit, assume_unique=True)
    return res


# ------------------------------------------------------------------ 站点（带站点 ID）
def _site_rows(rows):
    """[(id, site_lat, site_lon, cell_lat, cell_lon)] → (ids[], lat[], lon[])；坐标缺失用小区坐标，经度符号错误（>0）修正。"""
    ids, la, lo = [], [], []
    for sid, slat, slon, clat, clon in rows:
        lat = slat if slat is not None else clat
        lon = slon if slon is not None else clon
        ids.append("" if sid is None else str(sid))
        la.append(float("nan") if lat is None else float(lat))
        lo.append(float("nan") if lon is None else float(lon))
    return np.array(ids, dtype=object), np.array(la), np.array(lo)


def load_site_ids_files(d) -> dict:
    """读 `/api/ngi-coverage/{2g,3g,lte,nr}-cells` 的快照文件（lte.json / nr.json / 2g.json / 3g.json）。"""
    d = Path(d)
    out = {}
    for rat, fn in (("2G", "2g"), ("3G", "3g"), ("4G", "lte"), ("5G", "nr")):
        j = json.loads((d / f"{fn}.json").read_text(encoding="utf-8"))
        ci = {c: i for i, c in enumerate(j["columns"])}
        out[rat] = _site_rows((r[ci["enodeb_id"]], r[ci["site_lat"]], r[ci["site_lon"]], r[ci["cell_lat"]], r[ci["cell_lon"]])
                              for r in j["rows"])
    return out


def load_site_ids_db() -> dict:
    """只读 SELECT：四张工参表的 (站点 ID, 站点坐标)。表不存在就当 0 站。"""
    from backend.database import DB_MODE, get_raw_connection
    from backend.services.ngi_data.ngi_store import G2_TABLE, G3_TABLE, LTE_TABLE, NR_TABLE, NotPgError

    if DB_MODE != "pg":
        raise NotPgError(f"州统计需要 PostgreSQL，当前 MY_APP_DB_MODE={DB_MODE!r}")
    specs = (("4G", LTE_TABLE, "enodeb_id", "site_lat", "site_lon"), ("5G", NR_TABLE, "gnb_id", "gnb_lat", "gnb_lon"),
             ("2G", G2_TABLE, "enodeb_id", "site_lat", "site_lon"), ("3G", G3_TABLE, "enodeb_id", "site_lat", "site_lon"))
    out = {}
    with get_raw_connection() as conn:
        cur = conn.cursor()
        for rat, table, idc, la, lo in specs:
            cur.execute("SELECT to_regclass(?) AS t", (table,))
            r = cur.fetchone()
            if not (r and r["t"]):
                out[rat] = _site_rows(())
                continue
            cur.execute(f"SELECT {idc} AS sid, {la} AS la, {lo} AS lo FROM {table}")
            out[rat] = _site_rows((x["sid"], x["la"], x["lo"], None, None) for x in cur.fetchall())
    return out


# ------------------------------------------------------------------ 统计
def build_county_stats(data: dict, popg: tuple, res: dict, site_ids: dict, counties: list[dict]) -> dict:
    """纯函数：原始点 + 200 m 综合结果 + 站点 ID → 每州指标。"""
    K = len(counties)
    p = res["params"]
    good_dbm, weak_dbm = float(p["good_dbm"]), float(p["weak_dbm"])

    def tally(idx, weights=None):
        """idx: -1..K-1 → 长度 K+1 的计数/求和，下标 0 = 州界外，k+1 = 第 k 州。"""
        return np.bincount(idx + 1, weights=weights, minlength=K + 1)

    # --- 覆盖 + 用户样本（50 m 格点）
    gi = assign_counties(data["glon"], data["glat"], counties)
    valid = data["gbin"] > 0
    rs = np.where(valid, data["bin_rsrp"][data["gbin"]], np.nan)
    w = data["gw"]
    good = valid & (rs >= good_dbm)
    fair = valid & (rs >= weak_dbm) & (rs < good_dbm)
    weak = valid & (rs < weak_dbm)
    c_cells = tally(gi[valid])
    c_good, c_fair, c_weak = tally(gi[good]), tally(gi[fair]), tally(gi[weak])
    wv = valid & (w > 0)
    c_wsum = tally(gi[wv], w[wv])
    c_rsum = tally(gi[wv], (w * rs)[wv])
    c_samples = tally(gi, w)

    # --- 人口（200 m）
    ix_h, iy_h, hpop = popg
    hlon, hlat = nc.utm29_inv((ix_h + 0.5) * p["cell_m"], (iy_h + 0.5) * p["cell_m"])
    hi = assign_counties(hlon, hlat, counties)
    c_pop = tally(hi, hpop)

    # --- 综合评估（200 m 格）
    ci = assign_counties(res["lon"], res["lat"], counties)
    c_lab = np.stack([tally(ci[res["label"] == i]) for i in range(len(LABELS))])          # [label, K+1]

    # --- 站点（按站点 ID 去重）
    sites_n, cells_n, nat_sites, nat_cells = {}, {}, {}, {}
    for rat in RATS:
        ids, la, lo = site_ids.get(rat, (np.array([], dtype=object), np.array([]), np.array([])))
        lo = np.where(lo > 0, -lo, lo)                        # Liberia 在 0° 以西：正经度是符号错误
        ok = (~(np.isnan(la) | np.isnan(lo)) & (la > nc.SITE_BBOX[0]) & (la < nc.SITE_BBOX[1])
              & (lo > nc.SITE_BBOX[2]) & (lo < nc.SITE_BBOX[3]) & (ids != ""))
        ids, la, lo = ids[ok], la[ok], lo[ok]
        ki = assign_counties(lo, la, counties)
        cells_n[rat] = tally(ki)
        _, first = np.unique(ids, return_index=True)
        first = np.sort(first)
        sites_n[rat] = tally(ki[first])
        nat_sites[rat], nat_cells[rat] = int(len(first)), int(len(ids))

    def row(j):                                                # j = 0 州界外；k+1 = 第 k 州
        n = int(c_cells[j])
        mean = float(c_rsum[j] / c_wsum[j]) if c_wsum[j] > 0 else None
        return {
            "cov": {"cells": n, "good": int(c_good[j]), "fair": int(c_fair[j]), "weak": int(c_weak[j]),
                    "mean_rsrp": None if mean is None else round(mean, 2)},
            "users": {"samples": int(round(c_samples[j]))},
            "pop": {"pop": int(round(c_pop[j]))},
            "sites": {r: int(sites_n[r][j]) for r in RATS},
            "cells": {r: int(cells_n[r][j]) for r in RATS},
            "cmp": {LABELS[i]: int(c_lab[i][j]) for i in range(len(LABELS))},
        }

    rows = [row(k + 1) for k in range(K)]
    for k, c in enumerate(counties):
        rows[k]["key"] = c["key"]
        rows[k]["area_km2"] = round(c["area_km2"], 1)
        rows[k]["pop"]["density"] = round(rows[k]["pop"]["pop"] / c["area_km2"], 1) if c["area_km2"] > 0 else None
        rows[k]["users"]["per_km2"] = round(rows[k]["users"]["samples"] / c["area_km2"], 1) if c["area_km2"] > 0 else None

    def total(rows_):
        t = {"cov": {k: sum(r["cov"][k] for r in rows_) for k in ("cells", "good", "fair", "weak")},
             "users": {"samples": sum(r["users"]["samples"] for r in rows_)},
             "pop": {"pop": sum(r["pop"]["pop"] for r in rows_)},
             "sites": {r_: sum(r["sites"][r_] for r in rows_) for r_ in RATS},
             "cells": {r_: sum(r["cells"][r_] for r in rows_) for r_ in RATS},
             "cmp": {l: sum(r["cmp"][l] for r in rows_) for l in LABELS}}
        ws = float(sum(c_wsum[1:]))
        t["cov"]["mean_rsrp"] = round(float(sum(c_rsum[1:])) / ws, 2) if ws > 0 else None
        t["area_km2"] = round(sum(c["area_km2"] for c in counties), 1)
        t["pop"]["density"] = round(t["pop"]["pop"] / t["area_km2"], 1) if t["area_km2"] > 0 else None
        t["users"]["per_km2"] = round(t["users"]["samples"] / t["area_km2"], 1) if t["area_km2"] > 0 else None
        return t

    outside = row(0)
    info = res.get("info", {})
    return {
        "version": VERSION,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {"counties": "backend/data/gis/liberia_counties.geojson", "grid_run_id": info.get("run_id"),
                   "synced_at": info.get("synced_at")},
        "method": {"good_dbm": good_dbm, "weak_dbm": weak_dbm, "cell_m": p["cell_m"],
                   "assign": "point / cell centre inside county polygon (even-odd)",
                   "sites": "unique site id per technology, located by site coordinates"},
        "labels": list(LABELS),
        "counties": rows,
        "total": total(rows),
        "outside": outside,
        "national": {
            "samples": int(round(float(w.sum()))), "pop": int(round(float(hpop.sum()))),
            "grid_cells": int(valid.sum()), "cmp_cells": int(len(res["label"])), "sites": nat_sites, "cells": nat_cells,
        },
    }


def write_county_stats(stats: dict, out_dirs=None) -> list[str]:
    body = json.dumps(stats, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    written = []
    for d in out_dirs or nc.default_out_dirs():
        d = Path(d)
        d.mkdir(parents=True, exist_ok=True)
        nc._atomic(d / STATS_FILE, body)
        written.append(str(d))
    return written


def check_stats(stats: dict) -> None:
    """残片守卫：州内样本 < 90 % 或人口 < 90 % 视为州界 / 数据异常，拒绝覆盖。"""
    nat, tot = stats["national"], stats["total"]
    if nat["samples"] < 1 or tot["users"]["samples"] < 0.9 * nat["samples"]:
        raise RuntimeError(f"州内样本只占全国 {tot['users']['samples']}/{nat['samples']}，拒绝覆盖 {STATS_FILE}")
    if nat["pop"] < 1 or tot["pop"]["pop"] < 0.9 * nat["pop"]:
        raise RuntimeError(f"州内人口只占全国 {tot['pop']['pop']}/{nat['pop']}，拒绝覆盖 {STATS_FILE}")


def run_county_stats(source: str = "db", input_dir=None, out_dirs=None, pop_path=None, geojson_path=None) -> dict:
    """任务入口（未登记，见模块文档）：读数 → 复用 composite 计算 → 按州统计 → 写 county_stats.json。"""
    started = time.monotonic()
    if source == "files":
        data, sites = nc.load_inputs_files(input_dir), load_site_ids_files(input_dir)
    else:
        data, sites = nc.load_inputs_db(), load_site_ids_db()
    popg = nc.load_population(pop_path or nc.default_pop_path())
    res = nc.compute(data, popg)
    counties = load_counties(geojson_path)
    stats = build_county_stats(data, popg, res, sites, counties)
    check_stats(stats)
    dirs = write_county_stats(stats, out_dirs)
    logger.info("[county_stats] 完成：%d 州，%.1fs", len(counties), time.monotonic() - started)
    return {"success": True, "counties": len(counties), "out_dirs": dirs, "built_at": stats["built_at"],
            "total": stats["total"]["users"], "duration_ms": int((time.monotonic() - started) * 1000)}


def refresh_after_composite(res: dict, data: dict, popg: tuple, out_dirs=None) -> dict | None:
    """给 `run_ngi_composite` 末尾用（待用户同意后再接入）：复用它已经算好的 data / popg / res，只额外读站点 ID。
    失败只记日志不抛——州统计是附属文件，不该让主图层任务失败。"""
    try:
        stats = build_county_stats(data, popg, res, load_site_ids_db(), load_counties())
        check_stats(stats)
        return {"county_stats": write_county_stats(stats, out_dirs)}
    except Exception as e:  # noqa: BLE001
        logger.warning("[county_stats] 刷新失败（不影响综合图层）: %s", e)
        return None


if __name__ == "__main__":  # python -m backend.services.ngi_data.ngi_county_stats [--source files --input-dir X --out-dir Y]
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", choices=("db", "files"), default="db")
    ap.add_argument("--input-dir")
    ap.add_argument("--out-dir", action="append")
    ap.add_argument("--pop")
    ap.add_argument("--geojson")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(json.dumps(run_county_stats(a.source, a.input_dir, a.out_dir, a.pop, a.geojson), ensure_ascii=False, indent=1))  # noqa: T201
