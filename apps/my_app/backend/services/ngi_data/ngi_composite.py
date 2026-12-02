# -*- coding: utf-8 -*-
"""位置页「综合评估（200 米）」图层的离线生成（覆盖 × 用户样本 × 站点 × 人口）。

Composite 200 m layer builder: coverage x user samples x sites x population.

## 状态 / Status（2026-12-02）

已登记为定时任务 `ngi_composite_build`（`task_registry.TASK_SPECS`，u 组，每周日 04:00 Monrovia，
排在 02:00 的 `ngi_param_coverage_sync` 之后）；入口 `run_ngi_composite()`。也可人工运行（见文末 `__main__`）。
说明见 `docs/manual/04-task-system.md` 的 `ngi_composite_build` 一节。

## 做什么

1. 从 PG 读 `app.ngi_coverage_grid`（50 m 格点：中心经纬度 / RSRP 档位 / total_sample_points）与
   LTE / NR / 2G / 3G 工参表（站点坐标），**只做 SELECT**；
2. 把四个维度全部落到同一张网格：UTM 29N（EPSG:32629）、200 m 方格，`ix = floor(E/200)`、`iy = floor(N/200)`；
3. 人口不重算：读 `data/composite/pop_hrsl_200m.npz`（Meta HRSL 约 30 m 人数已汇总到同一 200 m 网格、
   并用 WorldPop 1 km 国界裁掉邻国；由 `/workspace/composite-200m/scripts` 里的离线脚本一次性生成，
   原始 2.6 GB tif 不进项目）；
4. 分档与综合标签规则（优先级自上而下，互斥）：
   1 nodata_populated  无覆盖样本 且 人口 ≥ p90
   2 nodata_other      无覆盖样本（人口不高）——绝不当作弱覆盖
   3 coverage_gap      样本加权 RSRP < -105 且（人口高 或 用户样本高）
   4 capacity_risk     RSRP ≥ -95 且 用户样本高 且 最近站点 > 500 m
   5 user_growth       RSRP ≥ -95 且 用户样本低 且 人口无/低 且 站点密（最近 ≤ 500 m 且 1 km 内 ≥ 3 个站）
                       → 覆盖好、站点多但用户少、人也少：可通过促销拓展用户（原名「过度投资」，2026-12-02 改名）
   6 normal            其余
   「高/低」= 有数据格里的 p90 / p50 分位；低可信 = 0 < 样本 < 10（只做标记，不隐藏）。
5. 产出（原子替换）：`composite_200m.png`（Web Mercator 像素，1 格 ≈ 2×2 px）、`composite_200m.json`
   （bounds / 图例 / 计数 / 阈值）、`composite_200m_cells.bin`（点击弹窗用的紧凑二进制，格式见 `CELLS_FORMAT`）。
   默认同时写两处：`frontend/public/layers`（源码，下次 build 会带上）与 `_fe_dist/layers`
   （vite preview 直接托管的构建产物，写进去立即生效，无需 build / 重启）。另在
   `data/composite/` 落一份 `cells.csv.gz` 明细。

## 依赖

numpy / scipy / Pillow（项目 requirements 已有）。**不依赖 pyproj / rasterio / pandas**：UTM 用 Krüger 级数自实现
（与 pyproj 对照误差 < 1 mm，见 `selftest()`）。

## 取数口径与 v1 离线脚本保持一致

经纬度先转 float32 再转 float64（与 `/api/ngi-coverage/grid` 的 NGC1 一致），各档位的 RSRP 均值取自
`avg(rsrp) GROUP BY bin_index`（与 `/meta` 的 `rsrp_avg` 一致）。因此 `--source files`（读 API 快照）与
`--source db` 的结果应当逐格相同。
"""
from __future__ import annotations

import csv
import gzip
import json
import logging
import math
import os
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

logger = logging.getLogger("ngi_composite")

# ------------------------------------------------------------------ 常量
LABELS = ("coverage_gap", "capacity_risk", "user_growth", "nodata_populated", "nodata_other", "normal")
LABEL_ZH = {
    "coverage_gap": "覆盖缺口", "capacity_risk": "容量风险", "user_growth": "拓展用户（促销）",
    "nodata_populated": "无数据但有人（需补测）", "nodata_other": "无数据（人口不高）", "normal": "正常",
}
LABEL_EN = {
    "coverage_gap": "Coverage gap", "capacity_risk": "Capacity risk", "user_growth": "User growth (promotion)",
    "nodata_populated": "No data but populated (needs survey)", "nodata_other": "No data (low population)", "normal": "Normal",
}
LABEL_RGBA = {
    "coverage_gap": (228, 26, 28, 235), "capacity_risk": (255, 127, 0, 235), "user_growth": (55, 126, 184, 235),
    "nodata_populated": (152, 78, 163, 235), "nodata_other": (158, 158, 158, 70), "normal": (77, 175, 74, 120),
}
LOW_CONF_ALPHA = 0.55
COV_CODE = {"nodata": 0, "weak": 1, "fair": 2, "good": 3}
LVL_CODE = {"none": 0, "low": 1, "mid": 2, "high": 3}
SITE_CODE = {"near": 0, "mid": 1, "far": 2}
RATS = ("2G", "3G", "4G", "5G")

DEFAULTS = dict(cell_m=200.0, good_dbm=-95.0, weak_dbm=-105.0, low_conf_n=10, near_m=500.0, far_m=2000.0,
                dense_radius_m=1000.0, dense_n=3, hi_q=0.90, lo_q=0.50, px_m=100.0, merge_site_m=15.0)
SITE_BBOX = (4.2, 8.7, -11.6, -7.3)          # lat_min, lat_max, lon_min, lon_max（Liberia + 余量）
EPSG = 32629

# 网格规模上限（2026-12-02 审核补充）：现状 Liberia 全境约 750 万个 200 m 方格，
# 步骤 4 要按 size 建 12 个 float64 累加器（≈720 MB）。覆盖点未做 bbox 过滤，一条
# 脏经纬度就能把 nx*ny 撑到上千万甚至上亿，bincount 直接吃光内存把整机拖死。
# 超限即明确失败（任务判失败、不覆盖现有图层），不冒 OOM 的险。
MAX_GRID_CELLS = 12_000_000

# 点击弹窗用的二进制：头 `<4sIHH` = magic 'CMP1', n, recsize, cell_m；之后 n 条定长记录（小端，无填充）：
#   ix u16 | iy u16 | samples u32 | rsrp×10 i16(-32768=无) | good% u8(255=无) | pop×10 u32 |
#   dist_all/10m u16 | dist 2G,3G,4G,5G /10m u16×4 | sites in cell 2G,3G,4G,5G u8×4 | sites within 1 km u8 |
#   flags u8(bit0 低可信, bit1 站点密) | classes u8(cov 0-1 | user 2-3 | pop 4-5 | site 6-7) | label u8(LABELS 下标)
CELLS_FORMAT = "<HHIhBIHHHHHBBBBBBBB"
CELLS_HEAD = struct.Struct("<4sIHH")
CELLS_REC = struct.Struct(CELLS_FORMAT)
CELLS_MAGIC = b"CMP1"
assert CELLS_REC.size == 33


# ------------------------------------------------------------------ UTM 29N（Krüger 级数，EPSG:32629）
_A = 6378137.0
_F = 1 / 298.257223563
_N = _F / (2 - _F)
_AA = _A / (1 + _N) * (1 + _N ** 2 / 4 + _N ** 4 / 64)
_K0 = 0.9996
_LON0 = -9.0
_ALPHA = (_N / 2 - 2 * _N ** 2 / 3 + 5 * _N ** 3 / 16, 13 * _N ** 2 / 48 - 3 * _N ** 3 / 5, 61 * _N ** 3 / 240)
_BETA = (_N / 2 - 2 * _N ** 2 / 3 + 37 * _N ** 3 / 96, _N ** 2 / 48 + _N ** 3 / 15, 17 * _N ** 3 / 480)
_DELTA = (2 * _N - 2 * _N ** 2 / 3 - 2 * _N ** 3, 7 * _N ** 2 / 3 - 8 * _N ** 3 / 5, 56 * _N ** 3 / 15)


def utm29_fwd(lon, lat):
    """经纬度（度）→ UTM 29N 东/北（米）。"""
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    ph = np.radians(lat)
    dl = np.radians(lon - _LON0)
    s = np.sin(ph)
    q = 2 * math.sqrt(_N) / (1 + _N)
    t = np.sinh(np.arctanh(s) - q * np.arctanh(q * s))
    xi0 = np.arctan2(t, np.cos(dl))
    et0 = np.arctanh(np.sin(dl) / np.sqrt(1 + t * t))
    xi, et = xi0.copy(), et0.copy()
    for j, a in enumerate(_ALPHA, start=1):
        xi += a * np.sin(2 * j * xi0) * np.cosh(2 * j * et0)
        et += a * np.cos(2 * j * xi0) * np.sinh(2 * j * et0)
    return 500000.0 + _K0 * _AA * et, _K0 * _AA * xi


def utm29_inv(e, n):
    """UTM 29N 东/北（米）→ 经纬度（度）。"""
    xi = np.asarray(n, dtype=np.float64) / (_K0 * _AA)
    et = (np.asarray(e, dtype=np.float64) - 500000.0) / (_K0 * _AA)
    xi0, et0 = xi.copy(), et.copy()
    for j, b in enumerate(_BETA, start=1):
        xi0 -= b * np.sin(2 * j * xi) * np.cosh(2 * j * et)
        et0 -= b * np.cos(2 * j * xi) * np.sinh(2 * j * et)
    chi = np.arcsin(np.sin(xi0) / np.cosh(et0))
    ph = chi.copy()
    for j, d in enumerate(_DELTA, start=1):
        ph += d * np.sin(2 * j * chi)
    lam = np.radians(_LON0) + np.arctan2(np.sinh(et0), np.cos(xi0))
    return np.degrees(lam), np.degrees(ph)


def selftest() -> dict:
    """往返误差（米）；已与 pyproj 对照过：(6.30,-10.78)→(303087.6576, 696703.1325) 等 4 点差 < 1e-6 m。"""
    lon = np.array([-11.4, -10.78, -9.0, -7.5])
    lat = np.array([4.4, 6.3, 7.0, 8.4])
    e, n = utm29_fwd(lon, lat)
    lo2, la2 = utm29_inv(e, n)
    err = float(np.max(np.abs(np.column_stack([lo2 - lon, la2 - lat]))) * 111320.0)
    return {"roundtrip_err_m": err, "ref_303087.6576_696703.1325": [float(e[1]), float(n[1])]}


# ------------------------------------------------------------------ 取数
def _paths():
    root = Path(__file__).resolve().parents[3]          # .../apps/my_app
    fe_dist = Path(os.environ.get("FE_DIST_OUT") or (root.parent / "_fe_dist"))
    return root, fe_dist


def default_out_dirs() -> list[Path]:
    env = os.environ.get("NGI_COMPOSITE_OUT_DIRS")
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    root, fe_dist = _paths()
    return [root / "frontend" / "public" / "layers", fe_dist / "layers"]


def default_pop_path() -> Path:
    return _paths()[0] / "data" / "composite" / "pop_hrsl_200m.npz"


def default_csv_dir() -> Path:
    return _paths()[0] / "data" / "composite"


def load_population(path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    z = np.load(path)
    if int(z["epsg"]) != EPSG:
        raise RuntimeError(f"人口网格坐标系 {int(z['epsg'])} ≠ {EPSG}")
    return z["ix"].astype(np.int64), z["iy"].astype(np.int64), z["pop"].astype(np.float64)


def load_inputs_db(kpi: str = "LTE_RSRP") -> dict:
    """只读 SELECT：覆盖网格 + 四张工参表（2G/3G 表不存在就当 0 站）。"""
    from backend.database import DB_MODE, get_raw_connection
    from backend.services.ngi_data.ngi_store import (
        G2_TABLE, G3_TABLE, GRID_TABLE, LOG_TABLE, LTE_TABLE, NR_TABLE, NotPgError)

    if DB_MODE != "pg":
        raise NotPgError(f"综合图层需要 PostgreSQL，当前 MY_APP_DB_MODE={DB_MODE!r}")
    out: dict = {"sites": {}, "info": {}}
    with get_raw_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT center_lon, center_lat, bin_index, COALESCE(total_sample_points, 0) AS w FROM {GRID_TABLE}"
            " WHERE kpi = ? AND center_lon IS NOT NULL AND center_lat IS NOT NULL ORDER BY earthid, offsetx, offsety",
            (kpi,))
        rows = cur.fetchall()
        if not rows:
            raise RuntimeError(f"{GRID_TABLE} 里没有 kpi={kpi} 的数据")
        out["glon"] = np.array([float(r["center_lon"]) for r in rows], dtype=np.float32).astype(np.float64)
        out["glat"] = np.array([float(r["center_lat"]) for r in rows], dtype=np.float32).astype(np.float64)
        out["gbin"] = np.array([int(r["bin_index"] or 0) for r in rows], dtype=np.int64)
        out["gw"] = np.array([float(r["w"] or 0) for r in rows], dtype=np.float64)
        cur.execute(f"SELECT bin_index, avg(rsrp) AS m FROM {GRID_TABLE} WHERE kpi = ? AND bin_index IS NOT NULL"
                    " GROUP BY bin_index", (kpi,))
        binm = np.zeros(256)
        for r in cur.fetchall():
            if r["m"] is None:
                continue
            bi = int(r["bin_index"])
            if 0 <= bi < binm.size:                  # 越界档位丢弃，不让一条脏数据打挂整轮
                binm[bi] = float(r["m"])
            else:
                logger.warning("[composite] bin_index=%s 超出 0~%d，已忽略", bi, binm.size - 1)
        out["bin_rsrp"] = binm
        cur.execute(f"SELECT max(run_id) AS run_id FROM {GRID_TABLE} WHERE kpi = ?", (kpi,))
        out["info"]["run_id"] = int((cur.fetchone() or {"run_id": 0})["run_id"] or 0)
        try:
            cur.execute(f"SELECT finished_at, task_log_name FROM {LOG_TABLE} WHERE kind = 'coverage' AND status = 'success'"
                        " ORDER BY finished_at DESC LIMIT 1")
            r = cur.fetchone()
            if r:
                out["info"]["synced_at"] = r["finished_at"].isoformat() if hasattr(r["finished_at"], "isoformat") else str(r["finished_at"])
                out["info"]["task_log_name"] = r["task_log_name"]
        except Exception as e:  # noqa: BLE001 —— 日志表缺失不影响出图
            logger.warning("[composite] 读取覆盖同步日志失败（不影响出图）: %s", e)
        specs = (("4G", LTE_TABLE, "site_lat", "site_lon"), ("5G", NR_TABLE, "gnb_lat", "gnb_lon"),
                 ("2G", G2_TABLE, "site_lat", "site_lon"), ("3G", G3_TABLE, "site_lat", "site_lon"))
        for rat, table, la, lo in specs:
            cur.execute("SELECT to_regclass(?) AS t", (table,))
            r = cur.fetchone()
            if not (r and r["t"]):
                logger.warning("[composite] %s 不存在，%s 站点按 0 处理", table, rat)
                out["sites"][rat] = (np.array([]), np.array([]))
                continue
            cur.execute(f"SELECT {la} AS slat, {lo} AS slon, cell_lat, cell_lon FROM {table}")
            rr = cur.fetchall()
            out["sites"][rat] = _coords(((x["slat"], x["slon"], x["cell_lat"], x["cell_lon"]) for x in rr))
    return out


def _coords(it) -> tuple[np.ndarray, np.ndarray]:
    la, lo = [], []
    for slat, slon, clat, clon in it:
        la.append(float(slat if slat is not None else (clat if clat is not None else "nan")))
        lo.append(float(slon if slon is not None else (clon if clon is not None else "nan")))
    return np.array(la), np.array(lo)


def load_inputs_files(d) -> dict:
    """读 `/api/ngi-coverage/*` 的快照文件（meta.json / grid_LTE_RSRP.bin / density50.bin / lte|nr|2g|3g.json）。"""
    d = Path(d)

    def blob(name, magic, thirds):
        b = (d / name).read_bytes()
        if b[:4] != magic:
            raise RuntimeError(f"{name}: 魔数不对 {b[:4]!r}")
        n = struct.unpack_from("<I", b, 4)[0]
        lon = np.frombuffer(b, "<f4", n, 8)
        lat = np.frombuffer(b, "<f4", n, 8 + 4 * n)
        third = np.frombuffer(b, "<f4", n, 8 + 8 * n) if thirds == 12 else np.frombuffer(b, "u1", n, 8 + 8 * n)
        return lon, lat, third

    glon, glat, gbin = blob("grid_LTE_RSRP.bin", b"NGC1", 9)
    dlon, dlat, dw = blob("density50.bin", b"NGD1", 12)

    def key(lo, la):
        return (lo.view(np.uint32).astype(np.uint64) << np.uint64(32)) | la.view(np.uint32).astype(np.uint64)

    kg, kd = key(glon, glat), key(dlon, dlat)
    og = np.argsort(kg)
    pos = np.minimum(np.searchsorted(kg[og], kd), len(kg) - 1)
    if not (kg[og][pos] == kd).all():
        raise RuntimeError("density50 的格点不在 grid 里")
    w = np.zeros(len(kg))
    w[og[pos]] = dw.astype(np.float64)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    kp = next(k for k in meta["kpis"] if k["kpi"] == "LTE_RSRP")
    binm = np.zeros(256)
    for b in kp["bins"]:
        bi = int(b["bin"])
        if 0 <= bi < binm.size:                      # 与 DB 路径同样守卫
            binm[bi] = b["rsrp_avg"]
        else:
            logger.warning("[composite] 快照 bin=%s 超出 0~%d，已忽略", bi, binm.size - 1)
    sites = {}
    for rat, fn in (("2G", "2g"), ("3G", "3g"), ("4G", "lte"), ("5G", "nr")):
        j = json.loads((d / f"{fn}.json").read_text(encoding="utf-8"))
        ci = {c: i for i, c in enumerate(j["columns"])}
        sites[rat] = _coords(((r[ci["site_lat"]], r[ci["site_lon"]], r[ci["cell_lat"]], r[ci["cell_lon"]]) for r in j["rows"]))
    return {"glon": glon.astype(np.float64), "glat": glat.astype(np.float64), "gbin": gbin.astype(np.int64), "gw": w,
            "bin_rsrp": binm, "sites": sites,
            "info": {"run_id": int(kp["run_id"]), "synced_at": meta.get("synced_at"), "task_log_name": meta.get("task_log_name")}}


# ------------------------------------------------------------------ 计算
def _qcut(x: np.ndarray, mask: np.ndarray, lo_q: float, hi_q: float):
    v = x[mask]
    p_lo, p_hi = (float(np.quantile(v, lo_q)), float(np.quantile(v, hi_q))) if v.size else (0.0, 0.0)
    cls = np.zeros(len(x), np.int8)                        # 0 none
    cls[mask & (x < p_lo)] = 1
    cls[mask & (x >= p_lo) & (x < p_hi)] = 2
    cls[mask & (x >= p_hi)] = 3
    return cls, p_lo, p_hi


def compute(data: dict, pop: tuple, params: dict | None = None) -> dict:
    """纯函数：输入原始点 → 200 m 稀疏格的全部指标 / 分档 / 标签。"""
    from scipy.spatial import cKDTree

    p = {**DEFAULTS, **(params or {})}
    cell = float(p["cell_m"])
    # 1) 覆盖 + 样本：50 m 中心点 → 200 m
    w = data["gw"]
    gbin, bin_rsrp = data["gbin"], data["bin_rsrp"]
    valid_bin = (gbin > 0) & (gbin < bin_rsrp.size)  # 越界档位按「无覆盖」处理，避免 IndexError
    rs50 = np.where(valid_bin, bin_rsrp[np.clip(gbin, 0, bin_rsrp.size - 1)], 0.0)
    gE, gN = utm29_fwd(data["glon"], data["glat"])
    ix_g = np.floor(gE / cell).astype(np.int64)
    iy_g = np.floor(gN / cell).astype(np.int64)
    # 2) 人口
    ix_h, iy_h, hpop = pop
    # 3) 站点：同一制式内按 5 位小数去重；四制式合并（15 m 内）成物理站点
    site_xy, site_stat, uniq = {}, {}, {}
    for rat in RATS:
        la, lo = data["sites"].get(rat, (np.array([]), np.array([])))
        fixed = int((lo > 0).sum())
        lo = np.where(lo > 0, -lo, lo)                        # Liberia 在 0° 以西：正经度是符号错误
        ok = ~(np.isnan(la) | np.isnan(lo))
        inbox = ok & (la > SITE_BBOX[0]) & (la < SITE_BBOX[1]) & (lo > SITE_BBOX[2]) & (lo < SITE_BBOX[3])
        pts = np.round(np.column_stack([la[inbox], lo[inbox]]), 5)
        if len(pts):
            _, first = np.unique(pts, axis=0, return_index=True)
            pts = pts[np.sort(first)]
        uniq[rat] = pts
        site_stat[rat] = {"cells": int(len(la)), "lon_fixed": fixed, "outside_bbox": int((ok & ~inbox).sum()), "sites": int(len(pts))}
        if len(pts):
            e, n = utm29_fwd(pts[:, 1], pts[:, 0])
            site_xy[rat] = np.column_stack([e, n])
        else:
            site_xy[rat] = np.zeros((0, 2))
    allxy = np.vstack([site_xy[r] for r in RATS])
    if not len(allxy):
        raise RuntimeError("没有任何站点坐标，拒绝出图")
    grp = cKDTree(allxy).query_ball_point(allxy, r=float(p["merge_site_m"]))
    seen = np.zeros(len(allxy), bool)
    reps = []
    for i, g in enumerate(grp):
        if seen[i]:
            continue
        seen[g] = True
        reps.append(allxy[g].mean(axis=0))
    phys = np.array(reps)
    ix_s = {r: np.floor(site_xy[r][:, 0] / cell).astype(np.int64) for r in RATS}
    iy_s = {r: np.floor(site_xy[r][:, 1] / cell).astype(np.int64) for r in RATS}

    # 4) 稠密网格上聚合
    allix = np.concatenate([ix_g, ix_h] + list(ix_s.values()))
    alliy = np.concatenate([iy_g, iy_h] + list(iy_s.values()))
    ix0, iy0 = int(allix.min()), int(alliy.min())
    nx, ny = int(allix.max()) - ix0 + 1, int(alliy.max()) - iy0 + 1
    size = nx * ny
    if size > MAX_GRID_CELLS:
        raise RuntimeError(
            f"网格规模异常：nx={nx}、ny={ny}，共 {size:,} 格，超过上限 {MAX_GRID_CELLS:,}。"
            f"通常是 ngi_coverage_grid 里存在脏经纬度（核对 center_lon/center_lat 是否落在 "
            f"{SITE_BBOX} 内）；已拒绝出图以保护内存，现有图层保持不变"
        )

    def flat(ix, iy):
        return (ix - ix0) * ny + (iy - iy0)

    fg = flat(ix_g, iy_g)
    s_tot = np.bincount(fg, weights=w, minlength=size)
    s_rs = np.bincount(fg, weights=np.where(valid_bin, w * rs50, 0.0), minlength=size)
    s_gd = np.bincount(fg, weights=np.where(valid_bin & (data["gbin"] >= 5), w, 0.0), minlength=size)
    s_wv = np.bincount(fg, weights=np.where(valid_bin, w, 0.0), minlength=size)
    nsub = np.bincount(fg, minlength=size)
    u_rs = np.bincount(fg, weights=rs50, minlength=size)
    u_n = np.bincount(fg, weights=valid_bin.astype(float), minlength=size)
    pop_g = np.bincount(flat(ix_h, iy_h), weights=hpop, minlength=size)
    sc = {r: np.bincount(flat(ix_s[r], iy_s[r]), minlength=size) for r in RATS}
    dom = (nsub > 0) | (pop_g > 0) | (sum(sc.values()) > 0)
    idx = np.nonzero(dom)[0]
    ixc = idx // ny + ix0
    iyc = idx % ny + iy0
    cx, cy = (ixc + 0.5) * cell, (iyc + 0.5) * cell
    clon, clat = utm29_inv(cx, cy)
    samples = s_tot[idx]
    has_cov = nsub[idx] > 0
    with np.errstate(invalid="ignore", divide="ignore"):
        rsrp = np.where(s_wv[idx] > 0, s_rs[idx] / s_wv[idx], np.where(u_n[idx] > 0, u_rs[idx] / np.maximum(u_n[idx], 1), np.nan))
        rsrp = np.where(has_cov, rsrp, np.nan)
        good_share = np.where(s_wv[idx] > 0, s_gd[idx] / s_wv[idx], np.nan)
    users = np.where(has_cov, samples, 0.0)
    popc = pop_g[idx]
    # 距离
    cxy = np.column_stack([cx, cy])
    dist = {}
    for r in RATS:
        dist[r] = cKDTree(site_xy[r]).query(cxy)[0] if len(site_xy[r]) else np.full(len(cxy), 1e9)
    dist_all = np.min(np.vstack([dist[r] for r in RATS]), axis=0)
    n1km = cKDTree(phys).query_ball_point(cxy, r=float(p["dense_radius_m"]), return_length=True)

    # 5) 分档
    user_cls, u_lo, u_hi = _qcut(users, users > 0, p["lo_q"], p["hi_q"])
    pop_cls, p_lo, p_hi = _qcut(popc, popc > 0, p["lo_q"], p["hi_q"])
    cov_cls = np.zeros(len(idx), np.int8)                      # 0 nodata
    cov_cls[has_cov & (rsrp >= p["good_dbm"])] = 3
    cov_cls[has_cov & (rsrp >= p["weak_dbm"]) & (rsrp < p["good_dbm"])] = 2
    cov_cls[has_cov & (rsrp < p["weak_dbm"])] = 1
    site_cls = np.where(dist_all <= p["near_m"], 0, np.where(dist_all <= p["far_m"], 1, 2)).astype(np.int8)
    dense = (dist_all <= p["near_m"]) & (n1km >= p["dense_n"])
    low_conf = has_cov & (users < p["low_conf_n"])
    L = {k: i for i, k in enumerate(LABELS)}
    label = np.full(len(idx), L["normal"], np.int8)           # 优先级：从最低到最高依次覆盖
    label[(cov_cls == 3) & (user_cls == 1) & (pop_cls <= 1) & dense] = L["user_growth"]
    label[(cov_cls == 3) & (user_cls == 3) & (dist_all > p["near_m"])] = L["capacity_risk"]
    label[(cov_cls == 1) & ((pop_cls == 3) | (user_cls == 3))] = L["coverage_gap"]
    label[cov_cls == 0] = L["nodata_other"]
    label[(cov_cls == 0) & (pop_cls == 3)] = L["nodata_populated"]
    return dict(params=p, ix0=ix0, iy0=iy0, nx=nx, ny=ny, ix=ixc, iy=iyc, lon=clon, lat=clat, e=cx, n=cy, n_sub50=nsub[idx],
                samples=users, rsrp=rsrp, good_share=good_share, low_conf=low_conf, pop=popc, sites_in_cell={r: sc[r][idx] for r in RATS},
                dist=dist, dist_all=dist_all, n1km=n1km, cov_cls=cov_cls, user_cls=user_cls, pop_cls=pop_cls, site_cls=site_cls,
                dense=dense, label=label, quant=dict(u_lo=u_lo, u_hi=u_hi, p_lo=p_lo, p_hi=p_hi), site_stat=site_stat,
                physical_sites=int(len(phys)), sample_total=float(w.sum()), pop_total=float(hpop.sum()),
                info=data.get("info", {}))


# ------------------------------------------------------------------ 输出
def _merc(lon, lat):
    r = 6378137.0
    return r * np.radians(lon), r * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _unmerc(x, y):
    r = 6378137.0
    return np.degrees(x / r), np.degrees(2 * np.arctan(np.exp(y / r)) - np.pi / 2)


def render_png(res: dict) -> tuple[object, dict]:
    from PIL import Image

    p = res["params"]
    cell = float(p["cell_m"])
    lon, lat = res["lon"], res["lat"]
    cl0, cl1 = float(lon.min()) - 0.002, float(lon.max()) + 0.002
    ca0, ca1 = float(lat.min()) - 0.002, float(lat.max()) + 0.002
    mx0, my0 = _merc(cl0, ca0)
    mx1, my1 = _merc(cl1, ca1)
    pm = p["px_m"] / math.cos(math.radians((ca0 + ca1) / 2))
    w, h = int(math.ceil((mx1 - mx0) / pm)), int(math.ceil((my1 - my0) / pm))
    mx1, my1 = mx0 + w * pm, my0 + h * pm
    west, south = _unmerc(mx0, my0)
    east, north = _unmerc(mx1, my1)
    nx, ny, ix0, iy0 = res["nx"], res["ny"], res["ix0"], res["iy0"]
    cell_of = np.full(nx * ny, -1, np.int32)
    cell_of[(res["ix"] - ix0) * ny + (res["iy"] - iy0)] = np.arange(len(res["ix"]), dtype=np.int32)
    lut = np.zeros((len(LABELS), 4), np.uint8)
    for i, k in enumerate(LABELS):
        lut[i] = LABEL_RGBA[k]
    lut_lc = lut.copy()
    lut_lc[:, 3] = (lut_lc[:, 3] * LOW_CONF_ALPHA).astype(np.uint8)
    rgba = np.zeros((h, w, 4), np.uint8)
    xs = mx0 + (np.arange(w) + 0.5) * pm
    band = 400
    for r0 in range(0, h, band):
        r1 = min(h, r0 + band)
        ys = my1 - (np.arange(r0, r1) + 0.5) * pm
        xx, yy = np.meshgrid(xs, ys)
        lo, la = _unmerc(xx.ravel(), yy.ravel())
        ee, nn = utm29_fwd(lo, la)
        ii = np.floor(ee / cell).astype(np.int64) - ix0
        jj = np.floor(nn / cell).astype(np.int64) - iy0
        ok = (ii >= 0) & (ii < nx) & (jj >= 0) & (jj < ny)
        ci = np.full(ii.shape, -1, np.int32)
        ci[ok] = cell_of[ii[ok] * ny + jj[ok]]
        out = np.zeros((ci.size, 4), np.uint8)
        m = ci >= 0
        lab, lc = res["label"][ci[m]], res["low_conf"][ci[m]]
        out[m] = np.where(lc[:, None], lut_lc[lab], lut[lab])
        rgba[r0:r1] = out.reshape(r1 - r0, w, 4)
    img = Image.fromarray(rgba, "RGBA")
    return img, {"bounds": [[float(south), float(west)], [float(north), float(east)]], "width": w, "height": h}


def pack_cells(res: dict) -> bytes:
    n = len(res["ix"])
    order = np.lexsort((res["iy"], res["ix"]))
    clip = lambda a, hi: np.minimum(np.nan_to_num(a, nan=0.0), hi)  # noqa: E731
    buf = bytearray(CELLS_HEAD.pack(CELLS_MAGIC, n, CELLS_REC.size, int(res["params"]["cell_m"])))
    d10 = lambda a: np.minimum(np.round(a / 10.0), 65535).astype(np.int64)  # noqa: E731
    for i in order:
        rs = res["rsrp"][i]
        gs = res["good_share"][i]
        cls = int(res["cov_cls"][i]) | (int(res["user_cls"][i]) << 2) | (int(res["pop_cls"][i]) << 4) | (int(res["site_cls"][i]) << 6)
        flags = int(res["low_conf"][i]) | (int(res["dense"][i]) << 1)
        buf += CELLS_REC.pack(
            int(res["ix"][i]), int(res["iy"][i]), int(min(res["samples"][i], 4294967295)),
            -32768 if np.isnan(rs) else int(round(rs * 10)), 255 if np.isnan(gs) else int(round(gs * 100)),
            int(min(round(res["pop"][i] * 10), 4294967295)),
            int(d10(res["dist_all"][i])), *(int(d10(res["dist"][r][i])) for r in RATS),
            *(int(clip(res["sites_in_cell"][r][i], 255)) for r in RATS), int(clip(res["n1km"][i], 255)), flags, cls, int(res["label"][i]))
    return bytes(buf)


def _atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_outputs(res: dict, out_dirs, csv_dir=None) -> dict:
    import io

    img, geo = render_png(res)
    bio = io.BytesIO()
    img.save(bio, "PNG", optimize=True)
    png = bio.getvalue()
    cells_bin = pack_cells(res)
    cnt = np.bincount(res["label"], minlength=len(LABELS))
    meta = {
        "version": 1, "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **geo,
        "projection": "Web Mercator pixels (L.imageOverlay)", "grid": f"UTM 29N EPSG:{EPSG}, {res['params']['cell_m']:.0f} m cells",
        "cell_m": res["params"]["cell_m"], "epsg": EPSG, "cell_px": res["params"]["cell_m"] / res["params"]["px_m"],
        "low_conf_alpha": LOW_CONF_ALPHA, "low_conf_n": res["params"]["low_conf_n"],
        "labels": [{"key": k, "zh": LABEL_ZH[k], "en": LABEL_EN[k], "rgba": list(LABEL_RGBA[k]), "cells": int(cnt[i])}
                   for i, k in enumerate(LABELS)],
        "cells": int(len(res["ix"])), "cells_with_samples": int((res["n_sub50"] > 0).sum()), "low_conf_cells": int(res["low_conf"].sum()),
        "sample_total": res["sample_total"], "pop_total": res["pop_total"], "physical_sites": res["physical_sites"],
        "quantiles": res["quant"], "thresholds": {k: res["params"][k] for k in
                                                  ("good_dbm", "weak_dbm", "near_m", "far_m", "dense_n", "dense_radius_m", "hi_q", "lo_q")},
        "sites": res["site_stat"], "source": res["info"], "cells_file": "composite_200m_cells.bin", "cells_bytes": len(cells_bin),
    }
    meta_b = json.dumps(meta, ensure_ascii=False, indent=1).encode("utf-8")
    written = []
    for d in out_dirs:
        d = Path(d)
        _atomic(d / "composite_200m_cells.bin", cells_bin)     # 数据先于 json，避免页面读到新 json 配旧数据
        _atomic(d / "composite_200m.png", png)
        _atomic(d / "composite_200m.json", meta_b)
        written.append(str(d))
    if csv_dir is not None:
        write_csv(res, Path(csv_dir) / "cells.csv.gz")
    return {"out_dirs": written, "png_bytes": len(png), "cells_bytes": len(cells_bin), "counts": {k: int(cnt[i]) for i, k in enumerate(LABELS)}, "meta": meta}


def write_csv(res: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    inv = lambda m: {v: k for k, v in m.items()}  # noqa: E731
    cov, lvl, site = inv(COV_CODE), inv(LVL_CODE), inv(SITE_CODE)
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["ix", "iy", "e_m", "n_m", "lat", "lon", "n_sub50", "samples", "rsrp_w_mean", "good_share", "low_conf", "pop", "pop_km2",
                     "sites_2g", "sites_3g", "sites_4g", "sites_5g", "dist_2g_m", "dist_3g_m", "dist_4g_m", "dist_5g_m", "dist_all_m",
                     "sites_within_1km", "cov_class", "user_class", "site_class", "pop_class", "site_dense", "label", "label_zh"])
        area = (res["params"]["cell_m"] / 1000.0) ** 2
        for i in range(len(res["ix"])):
            rs, gs = res["rsrp"][i], res["good_share"][i]
            lab = LABELS[int(res["label"][i])]
            wr.writerow([int(res["ix"][i]), int(res["iy"][i]), res["e"][i], res["n"][i], f"{res['lat'][i]:.6f}", f"{res['lon'][i]:.6f}",
                         int(res["n_sub50"][i]), int(res["samples"][i]), "" if np.isnan(rs) else f"{rs:.2f}", "" if np.isnan(gs) else f"{gs:.3f}",
                         int(res["low_conf"][i]), f"{res['pop'][i]:.2f}", f"{res['pop'][i] / area:.1f}",
                         *(int(res["sites_in_cell"][r][i]) for r in RATS), *(f"{res['dist'][r][i]:.0f}" for r in RATS),
                         f"{res['dist_all'][i]:.0f}", int(res["n1km"][i]), cov[int(res["cov_cls"][i])], lvl[int(res["user_cls"][i])],
                         site[int(res["site_cls"][i])], lvl[int(res["pop_cls"][i])], int(res["dense"][i]), lab, LABEL_ZH[lab]])
    os.replace(tmp, path)


# ------------------------------------------------------------------ 入口
def run_ngi_composite(source: str = "db", input_dir=None, out_dirs=None, pop_path=None, csv_dir="default") -> dict:
    """任务入口（定时任务 `ngi_composite_build`，u 组每周日 04:00，也可人工运行）：

    读数 → 计算 → 写 PNG/JSON/BIN，返回紧凑摘要。
    """
    started = time.monotonic()
    data = load_inputs_files(input_dir) if source == "files" else load_inputs_db()
    popg = load_population(pop_path or default_pop_path())
    res = compute(data, popg)
    n_cov = int((res["n_sub50"] > 0).sum())
    if n_cov < 5000 or res["pop_total"] < 1_000_000:        # 残片守卫：不要用空数据覆盖好图
        raise RuntimeError(f"数据量异常（有样本的格 {n_cov}、人口 {res['pop_total']:.0f}），拒绝覆盖现有图层")
    out = write_outputs(res, out_dirs or default_out_dirs(), default_csv_dir() if csv_dir == "default" else csv_dir)
    logger.info("[composite] 完成：%d 格，标签 %s，%.1fs", len(res["ix"]), out["counts"], time.monotonic() - started)
    return {"success": True, "cells": len(res["ix"]), "counts": out["counts"], "out_dirs": out["out_dirs"],
            "png_bytes": out["png_bytes"], "cells_bytes": out["cells_bytes"], "built_at": out["meta"]["built_at"],
            "duration_ms": int((time.monotonic() - started) * 1000)}


if __name__ == "__main__":  # python -m backend.services.ngi_data.ngi_composite [--source files --input-dir X --out-dir Y]
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", choices=("db", "files"), default="db")
    ap.add_argument("--input-dir")
    ap.add_argument("--out-dir", action="append", help="可重复；默认 public/layers 与 _fe_dist/layers")
    ap.add_argument("--pop", help="pop_hrsl_200m.npz 路径")
    ap.add_argument("--csv-dir", default="default", help="cells.csv.gz 目录；传空字符串则不写")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.selftest:
        print(json.dumps(selftest(), indent=1))  # noqa: T201
    else:
        print(json.dumps(run_ngi_composite(a.source, a.input_dir, a.out_dir, a.pop, a.csv_dir or None), ensure_ascii=False, indent=1))  # noqa: T201
