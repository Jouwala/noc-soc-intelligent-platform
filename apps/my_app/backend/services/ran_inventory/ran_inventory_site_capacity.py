# -*- coding: utf-8 -*-
"""RAN 资产台账「按设备」的站点属性与容量列。

五个新列（都在站点 ID 右侧）：
  · Site Type     ← PG `app.eflow_site.site_information`（REGULAR / ERA …）
  · 2G Capacity   ← `app.ngi_2g_cells`：按 azimuth 从小到大列出每个扇区的
                    trxnumber，band_indicator 为 P-GSM900 记 P、DCS1800 记 D，如 `P4/4/4;D3/3/3`
  · 3G Capacity   ← `app.ngi_3g_cells`：按 azimuth 顺序列出每扇区 cell_name 个数，
                    band_indicator 记 U900 / U2100，如 `U2100 3/3/3`
  · 4G Capacity   ← `app.ngi_lte_cell_param`：按 azimuth 顺序列出每扇区 cell_name 个数，
                    组标签是 dl_center_freq 频点，如 `1815.1 1/1/1;2310 1/1/1`
  · 5G Capacity   ← `app.ngi_nr_cell_param`：同上，如 `3450 1/1/1`

口径细节：
  · 站点关联用**站点名归一化**（大写、只留字母数字），因为 NE 表、eflow_site 与
    四张 NGI 表的主键体系不同（NE nbiId ≠ eflow site_id ≠ NGI siteid）。
  · 同一方位角的多条小区合并成一个数（2G 求和 trxnumber，3G/4G/5G 数 cell_name 个数），
    方位角按数值升序；多个 band / 频点之间用 `;` 连接，扇区之间用 `/`。
  · 取不到数据（无该站、该制式无小区、或 eflow 无 site_information）一律写 `-`，
    不写 0 —— 0 会被读成「有这个扇区但容量为 0」。
  · 本模块只读 PG，不写任何表；`enrich()` 自己兜住数据库异常（五列降级为 `-`），
    不让容量列拖垮整页台账。
"""
from __future__ import annotations

import logging
from collections import defaultdict

from backend.database import get_raw_connection

logger = logging.getLogger("ran_inventory_site_capacity")

SITE_TYPE_KEY = "site_type"
CAP_KEYS = ("cap2g", "cap3g", "cap4g", "cap5g")

# 2G 频段 → 容量串前缀（与现网台账习惯一致：P = 900，D = 1800）
_2G_PREFIX = {"P-GSM900": "P", "DCS1800": "D"}
_2G_ORDER = ("P", "D")
_3G_BANDS = ("U900", "U2100")


def norm_site(name) -> str:
    """站点名归一化：大写、只留字母与数字。空名返回空串（调用方跳过）。"""
    return "".join(ch for ch in str(name or "").upper() if ch.isalnum())


def _az_count(pairs) -> list[int]:
    """[(azimuth, value)] → 按方位角升序的每扇区合计；value 为 None 时按条数计。"""
    buckets: dict[float, int] = {}
    for az, value in pairs:
        try:
            key = float(az)
        except (TypeError, ValueError):
            key = -1.0
        buckets[key] = buckets.get(key, 0) + (1 if value is None else int(value or 0))
    return [buckets[a] for a in sorted(buckets)]


def _join_counts(counts: list[int]) -> str:
    return "/".join(str(c) for c in counts)


def _freq_label(value) -> str:
    """频点显示：801.0 → 801，1815.1 保持 1815.1。"""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value or "").strip()
    return str(int(f)) if f == int(f) else f"{f:g}"


def format_2g(rows) -> str:
    """rows: (band_indicator, azimuth, trxnumber) —— 四张表已统一为归一化列名。"""
    groups: dict[str, list] = defaultdict(list)
    for band, az, trx in rows:
        prefix = _2G_PREFIX.get(str(band or "").strip())
        if prefix:
            groups[prefix].append((az, trx))
    parts = [
        f"{p}{_join_counts(_az_count(groups[p]))}"
        for p in _2G_ORDER if groups.get(p)
    ]
    return ";".join(parts)


def format_3g(rows) -> str:
    """rows: (band_indicator, azimuth) —— 数 cell_name 个数。"""
    groups: dict[str, list] = defaultdict(list)
    for band, az, *_ in rows:
        b = str(band or "").strip()
        if b in _3G_BANDS:
            groups[b].append((az, None))
    parts = [
        f"{b} {_join_counts(_az_count(groups[b]))}"
        for b in _3G_BANDS if groups.get(b)
    ]
    return ";".join(parts)


def format_freq(rows) -> str:
    """rows: (dl_center_freq, azimuth) —— 按频点分组、数 cell_name 个数。"""
    groups: dict[str, list] = defaultdict(list)
    for freq, az, *_ in rows:
        label = _freq_label(freq)
        if label:
            groups[label].append((az, None))

    def _sort_key(kv):
        try:
            return (0, float(kv[0]))
        except ValueError:
            return (1, 0.0)

    parts = [
        f"{label} {_join_counts(_az_count(items))}"
        for label, items in sorted(groups.items(), key=_sort_key)
    ]
    return ";".join(parts)


def load_site_attributes() -> dict[str, str]:
    """归一化站点名 → site_information。重名站点取第一个非空值。"""
    out: dict[str, str] = {}
    with get_raw_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT site_name, site_information FROM app.eflow_site")
        for name, info in cur.fetchall():
            key = norm_site(name)
            if not key:
                continue
            text = str(info or "").strip()
            if key not in out or (not out[key] and text):
                out[key] = text
    return out


def load_capacities() -> dict[str, dict[str, str]]:
    """归一化站点名 → {cap2g, cap3g, cap4g, cap5g}。"""
    caps: dict[str, dict[str, str]] = {}

    def _put(key: str, field: str, value: str) -> None:
        if value:
            caps.setdefault(key, {})[field] = value

    with get_raw_connection() as conn:
        cur = conn.cursor()

        # 2G/3G 表由 ngi_legacy_import 归一化（2026-12-18 起旧形状会在 ensure_schema 前自动升级），
        # 列名与 LTE/NR 共用：enodeb_name / band_indicator / azimuth / cell_name。
        cur.execute(
            "SELECT enodeb_name, band_indicator, azimuth, trxnumber "
            "FROM app.ngi_2g_cells WHERE band_indicator IN ('P-GSM900','DCS1800')"
        )
        rows_2g: dict[str, list] = defaultdict(list)
        for site, band, az, trx in cur.fetchall():
            rows_2g[norm_site(site)].append((band, az, trx))
        for key, rows in rows_2g.items():
            _put(key, "cap2g", format_2g(rows))

        cur.execute("SELECT enodeb_name, band_indicator, azimuth FROM app.ngi_3g_cells")
        rows_3g: dict[str, list] = defaultdict(list)
        for site, band, az in cur.fetchall():
            rows_3g[norm_site(site)].append((band, az))
        for key, rows in rows_3g.items():
            _put(key, "cap3g", format_3g(rows))

        cur.execute("SELECT enodeb_name, dl_center_freq, azimuth FROM app.ngi_lte_cell_param")
        rows_4g: dict[str, list] = defaultdict(list)
        for site, freq, az in cur.fetchall():
            rows_4g[norm_site(site)].append((freq, az))
        for key, rows in rows_4g.items():
            _put(key, "cap4g", format_freq(rows))

        cur.execute("SELECT gnb_name, dl_center_freq, azimuth FROM app.ngi_nr_cell_param")
        rows_5g: dict[str, list] = defaultdict(list)
        for site, freq, az in cur.fetchall():
            rows_5g[norm_site(site)].append((freq, az))
        for key, rows in rows_5g.items():
            _put(key, "cap5g", format_freq(rows))
    return caps


def enrich(payload: dict) -> None:
    """把 5 个字段补进 payload['ne']；DB 不可用时只记一条 warning，字段留空（前端显示 -）。"""
    rows = payload.get("ne") or []
    if not rows:
        return
    try:
        attrs = load_site_attributes()
        caps = load_capacities()
    except Exception as exc:  # noqa: BLE001 —— 容量列是增强信息，不该让整页取数失败
        logger.warning("[RAN-INV] 站点属性/容量取数失败，按空值降级: %s", exc)
        for row in rows:
            row.setdefault(SITE_TYPE_KEY, "-")
            for key in CAP_KEYS:
                row.setdefault(key, "-")
        return

    for row in rows:
        key = norm_site(row.get("site") or row.get("display"))
        row[SITE_TYPE_KEY] = attrs.get(key) or "-"
        site_caps = caps.get(key) or {}
        for cap_key in CAP_KEYS:
            row[cap_key] = site_caps.get(cap_key) or "-"
