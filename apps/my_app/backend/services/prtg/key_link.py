# -*- coding: utf-8 -*-
"""PRTG 地图 control1（map id 2389）的 Key Link 页签。

数据是地图 View Map 上每一张流量图对应的传感器。时间窗跟那张图自己的
标题走：Live Graph 是 2 小时、个别图（如 AAA eth12）是 24 小时，不能一律
按 2 小时去画。2 小时用 60 秒平均；更长的图用 5 分钟平均，否则 1 分钟格子
会空出一堆 0，和 PRTG 上的平滑曲线对不上。速率优先用 historicdata 的显示值，
缺显示值时才用原始 byte/s × 8 ÷ 1000 换成 kbit/s。不足 10 kbit/s 保留两位
小数，避免 0.4 kbit/s 被四舍五入成 0。

名字取自地图那张图本身：`/chart.svg`（参数照抄 mapview.htm 里 `chart.png`
的查询串）会把标题画成 SVG 的 `<text>`，内容就是
`Sensor: <名称> (Live Graph, 2 hours)` + `分组 / 设备`。采集账号虽然没有
对象页读取权限（getsensordetails 返回 Access Denied），但地图出图是允许的，
所以这条路径能拿到真名。真名仍取不到时 name / group / device 为 null，
前端退回传感器编号，不编造名称。
"""
from __future__ import annotations

import html as html_lib
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from backend.services.prtg.client import PrtgClient, PrtgConfig, PrtgError
from backend.services.prtg.parsing import display_rate_to_bps, parse_historic_csv
from backend.services.prtg.settings import load_settings

logger = logging.getLogger(__name__)

MAP_ID = 2389
MAP_NAME = "control1"
WINDOW_HOURS = 2
HISTORIC_AVG_SECONDS = 60
CACHE_SECONDS = 60
_WORKERS = 4

CH_IN = 0
CH_OUT = 1

_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_PX_RE = re.compile(r"(top|left|width|height)\s*:\s*(-?\d+)px", re.I)
_DENIED_RE = re.compile(r"access denied", re.I)
_TAG_RE = re.compile(
    r"<(?P<tag>name|parentgroupname|parentdevicename)[^>]*>\s*(?:<!\[CDATA\[)?\s*(?P<value>.*?)\s*(?:\]\]>)?\s*</(?P=tag)>",
    re.I | re.S,
)

_TEXT_RE = re.compile(r"<text[^>]*>(.*?)</text>", re.S)
# 标题尾部模板后缀，例 " (Live Graph, 2 hours)" / " (24 hours)"
_TITLE_SUFFIX_RE = re.compile(
    r"\s*\(\s*(?:Live Graph|Historic Data|Graph)\b[^)]*\)\s*$|"
    r"\s*\(\s*\d*\s*(?:hours?|days?|minutes?)\s*\)\s*$",
    re.I,
)

# 地图图名缓存：名字很少变，按传感器缓存 1 小时，避免每分钟 24 次 chart.svg。
_NAME_TTL_SECONDS = 3600

_cache_lock = threading.Lock()
_cache: dict[str, Any] = {}
_name_lock = threading.Lock()
_name_cache: dict[int, dict[str, Any]] = {}
# single-flight 锁：只保护「整轮取数」，不是缓存锁。见 fetch_key_link 的注释。
_fetch_lock = threading.Lock()


def parse_map_graphs(html: str) -> list[dict[str, Any]]:
    """从 mapview.htm 抽出流量图块。顺序不稳定，调用方再按 top/left 排。"""
    graphs: list[dict[str, Any]] = []
    for part in re.split(r'(?=<div class="map_object map_graph")', html or ""):
        if 'class="map_object map_graph"' not in part[:80]:
            continue
        # 只解析外层 div 的开头。内层 PNGGraph 的 style 只有宽高，
        # 混在一起解析会把 top/left 盖掉，页面顺序就和地图对不上。
        head = part.split(">", 1)[0]
        attrs = {key.lower(): value for key, value in _ATTR_RE.findall(head)}
        sensor_raw = attrs.get("objectid")
        if not sensor_raw or not sensor_raw.isdigit():
            continue
        box = {name.lower(): int(px) for name, px in _PX_RE.findall(attrs.get("style", ""))}
        graph_match = re.search(r'data-graphid="(\d+)"', part)
        src_match = re.search(r'src="/chart\.png\?([^"]+)"', part)
        chart_params: dict[str, str] = {}
        if src_match:
            chart_params = {
                key: values[-1]
                for key, values in parse_qs(src_match.group(1), keep_blank_values=True).items()
                if key.lower() not in ("username", "passhash")
            }
        graphs.append({
            "sensor_id": int(sensor_raw),
            "graph_id": int(graph_match.group(1)) if graph_match else None,
            "top": box.get("top"),
            "left": box.get("left"),
            "width": box.get("width"),
            "height": box.get("height"),
            "chart_params": chart_params,
        })
    return graphs


def _window_from_title(raw: str) -> tuple[int | None, str | None]:
    """标题尾巴里的时间窗。`(Live Graph, 2 hours)` / `(24 hours)`。"""
    match = re.search(
        r"\(\s*(?:(?:Live Graph|Historic Data|Graph)\s*,\s*)?(\d+)\s*hours?\s*\)\s*$",
        raw or "",
        re.I,
    )
    if not match:
        return None, None
    hours = int(match.group(1))
    if hours <= 0:
        return None, None
    label = match.group(0).strip()[1:-1].strip()
    return hours, label or None


def parse_chart_title(svg_text: str) -> dict[str, Any]:
    """chart.svg 的标题/副标题 → 传感器名、分组、设备、这张图自己的时间窗。

    标题形如 `Sensor: GGC_CACHE E1/19 (Live Graph, 2 hours)`，
    下一段文字是 `Core Routing / NEXUS4`。取不到就全为 None，不猜。
    """
    empty: dict[str, Any] = {
        "name": None,
        "group_name": None,
        "device_name": None,
        "window_hours": None,
        "window_label": None,
    }
    if not svg_text or "<svg" not in svg_text[:4000].lower():
        return empty
    values = [
        html_lib.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
        for match in _TEXT_RE.finditer(svg_text)
    ]
    values = [value for value in values if value]
    title_index = next(
        (index for index, value in enumerate(values) if value.startswith("Sensor: ")),
        None,
    )
    if title_index is None:
        return empty
    raw_name = values[title_index][len("Sensor: "):].strip()
    window_hours, window_label = _window_from_title(raw_name)
    name = _TITLE_SUFFIX_RE.sub("", raw_name).strip()
    labels = dict(
        empty,
        name=name or None,
        window_hours=window_hours,
        window_label=window_label,
    )
    subtitle = next(
        (
            value for value in values[title_index + 1: title_index + 4]
            if " / " in value and not value.lower().startswith(("min", "max"))
        ),
        None,
    )
    if subtitle:
        group, _, device = subtitle.partition(" / ")
        labels["group_name"] = _clean_label(group) or None
        labels["device_name"] = _clean_label(device) or None
    return labels


def _cached_name(sensor_id: int) -> dict[str, str | None] | None:
    with _name_lock:
        hit = _name_cache.get(sensor_id)
        if hit and time.monotonic() - hit["at"] < _NAME_TTL_SECONDS:
            return dict(hit["labels"])
    return None


def _store_name(sensor_id: int, labels: dict[str, str | None]) -> None:
    if not labels.get("name"):
        return
    with _name_lock:
        _name_cache[sensor_id] = {"at": time.monotonic(), "labels": dict(labels)}


def _fetch_chart_labels(config: PrtgConfig, chart_params: dict[str, str]) -> dict[str, str | None]:
    """拉这张图的 SVG，从标题里读名字。地图出图对采集账号是放行的。"""
    if not chart_params:
        return {"name": None, "group_name": None, "device_name": None}
    try:
        with PrtgClient(config, max_retries=0, read_timeout=25) as client:
            text = client.get_text("/chart.svg", dict(chart_params))
    except PrtgError:
        logger.warning("Key Link 读取图题失败 id=%s", chart_params.get("id"))
        return {"name": None, "group_name": None, "device_name": None}
    return parse_chart_title(text)


def _resolve_chart_names(
    config: PrtgConfig,
    items: list[tuple[int, dict[str, str]]],
) -> dict[int, dict[str, str | None]]:
    """并行为缺名的传感器读图题；命中缓存的不再打 PRTG。"""
    found: dict[int, dict[str, str | None]] = {}
    pending: list[tuple[int, dict[str, str]]] = []
    for sensor_id, params in items:
        cached = _cached_name(sensor_id)
        if cached:
            found[sensor_id] = cached
        else:
            pending.append((sensor_id, params))
    if not pending:
        return found
    with ThreadPoolExecutor(max_workers=min(_WORKERS, len(pending))) as pool:
        futures = {
            pool.submit(_fetch_chart_labels, config, params): sensor_id
            for sensor_id, params in pending
        }
        for future, sensor_id in ((item, futures[item]) for item in futures):
            try:
                labels = future.result()
            except Exception:  # noqa: BLE001 — 单张图失败不影响其它
                logger.warning("Key Link 图题解析失败 sensor_id=%s", sensor_id, exc_info=True)
                continue
            if labels.get("name"):
                _store_name(sensor_id, labels)
                found[sensor_id] = labels
    return found


def kbit_s_from_channel(channel: dict[str, Any] | None) -> int | float | None:
    """单个通道的速率 → kbit/s。没有样本返回 None，真实的 0 仍是 0。

    10 kbit/s 以上取整（和 PRTG 图上的千位分隔一致）。更小的值保留两位，
    否则 0.35 kbit/s 会变成 0，整张图被画成一条贴地的线。
    """
    if not channel:
        return None
    bps, _unit = display_rate_to_bps(channel.get("value_display"))
    if bps is None:
        raw = channel.get("value_num")
        if raw is None:
            return None
        bps = float(raw)
    value = bps * 8 / 1000
    if abs(value) >= 10:
        return int(round(value))
    return round(value, 2)


def points_from_historic(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """historicdata 行 → 对齐的 In/Out 点。时间按 PRTG 返回的 naive 时钟加 Z。"""
    points: list[dict[str, Any]] = []
    for row in rows:
        moment = row.get("datetime")
        if moment is None:
            continue
        channels = row.get("channels") or {}
        points.append({
            "t": moment.isoformat() + "Z",
            "in_kbit_s": kbit_s_from_channel(channels.get(CH_IN)),
            "out_kbit_s": kbit_s_from_channel(channels.get(CH_OUT)),
        })
    return points


def _finite(points: list[dict[str, Any]], key: str) -> list[int | float]:
    values: list[int | float] = []
    for point in points:
        value = point.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        values.append(value)
    return values


# 门户 Key Business「VIP 链路状态」与这一页共用这些数，不在前端重算。
# 基准 = 过去 7 天里「与当前样本同一时刻档（±5 分钟，不含今天）」的 5 分钟
# Traffic In 的 P90；比 P90 低超过 20% 判为异常（严格大于：正好 20% 不算）。
# 用同一时刻档而不是整段 7 天的 P90：核心链路有正常的昼夜波动，拿全段 P90
# 当基线会让夜间几乎每条链路都「下降」，那不是异常，是正常的低谷。
P90_WINDOW_HOURS = 168
P90_GRAIN_SECONDS = 300
P90_BAND_MINUTES = 5
P90_MIN_DAYS = 3
P90_THRESHOLD_PCT = 20.0


def _percentile(values: list[float], q: float) -> float | None:
    """最近秩百分位，与 anomaly.py / sla.py 同一个算法（不引入 numpy）。"""
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return float(ordered[index])


def _minute_of_day(clock: datetime) -> int:
    return clock.hour * 60 + clock.minute


def _point_clock(value: Any) -> datetime | None:
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1]
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _last_value(points: list[dict[str, Any]], key: str) -> int | float | None:
    """最后一个有值的样本。缺值不补 0。"""
    for point in reversed(points or []):
        value = point.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        return value
    return None


def _last_value_clock(
    points: list[dict[str, Any]], key: str = "in_kbit_s",
) -> datetime | None:
    """最后一个**有值**样本的时刻；缺值点不能拿来当「最新采样」。"""
    for point in reversed(points or []):
        value = point.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        return _point_clock(point.get("t"))
    return None


def same_slot_p90(
    samples: list[tuple[datetime, float]], target: datetime | None,
) -> dict[str, Any] | None:
    """过去 7 天同一时刻档的 Traffic In P90。

    `samples` 是调用方已裁到 7 天窗口的 5 分钟归档点，`target` 是当前样本的
    时刻。只取与 target 同一分钟档 ±5 分钟、且**不是同一天**的样本：今天的
    样本就是当前值本身，放进基线会把下跌稀释掉。跨零点按环形的分钟档算。
    至少 P90_MIN_DAYS 个不同日期、且 P90 > 0 才下结论；否则这条链路没有基线
    （空闲链路 P90=0，百分比没有意义）。
    """
    if target is None or not samples:
        return None
    target_minute = _minute_of_day(target)
    today = target.date()
    values: list[float] = []
    days: set = set()
    for clock, value in samples:
        if clock is None or clock.date() == today or clock > target:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        delta = abs(_minute_of_day(clock) - target_minute)
        delta = min(delta, 24 * 60 - delta)  # 跨零点
        if delta > P90_BAND_MINUTES:
            continue
        values.append(float(value))
        days.add(clock.date())
    if len(days) < P90_MIN_DAYS:
        return None
    p90 = _percentile(values, 0.9)
    if p90 is None or p90 <= 0:
        return None
    return {"p90": p90, "samples": len(values), "days": len(days)}


def p90_summary(items: list[dict[str, Any]], *, latest_at: str | None = None) -> dict[str, Any]:
    """把每条链路的判定收成门户卡片直接展示的计数字段。"""
    abnormal = compared = no_baseline = 0
    days: list[int] = []
    for row in items:
        if row.get("p90_drop_pct") is None:
            no_baseline += 1
            continue
        compared += 1
        if row.get("p90_abnormal"):
            abnormal += 1
        if isinstance(row.get("p90_days"), int):
            days.append(row["p90_days"])
    return {
        "series": "in",
        "window_hours": P90_WINDOW_HOURS,
        "sample_seconds": P90_GRAIN_SECONDS,
        "band_minutes": P90_BAND_MINUTES,
        "min_days": P90_MIN_DAYS,
        "threshold_pct": int(P90_THRESHOLD_PCT),
        "abnormal_count": abnormal,
        "compared": compared,
        "no_baseline": no_baseline,
        "baseline_days": min(days) if days else None,
        "latest_at": latest_at,
    }


def series_stats(points: list[dict[str, Any]]) -> dict[str, int | float | None]:
    """Min/Max 只统计 Traffic In。纵轴同时包住 In 与 Out，避免粉色线被裁掉。"""
    inbound = _finite(points, "in_kbit_s")
    outbound = _finite(points, "out_kbit_s")
    both = inbound + outbound
    y_min, y_max = _y_domain(both)
    return {
        "in_min_kbit_s": min(inbound) if inbound else None,
        "in_max_kbit_s": max(inbound) if inbound else None,
        "y_min_kbit_s": y_min,
        "y_max_kbit_s": y_max,
    }


def _y_domain(values: list[int | float]) -> tuple[int | None, int | None]:
    """贴近 PRTG Live Graph：下限离 0 还有一截时不从 0 起画，只留约 8% 边距。"""
    if not values:
        return None, None
    lo = min(values)
    hi = max(values)
    if hi <= lo:
        pad = max(int(abs(hi) * 0.08), 1)
        lower, upper = lo - pad, hi + pad
    else:
        span = hi - lo
        pad = max(int(span * 0.08), 1)
        # 下限仍占上沿 5% 以上时，按数据范围缩放（截图里 86 万相对 700 万也没有从 0 起画）
        if lo > hi * 0.05:
            lower, upper = lo - pad, hi + pad
        else:
            lower, upper = 0, hi + pad
    # 流量不会是负数；边距扣穿 0 时贴回 0，避免纵轴出现负的 kbit/s
    if lo >= 0:
        lower = max(0, lower)
    return lower, upper


def _merge_chart_labels(
    labels: dict[int, dict[str, Any]],
    chart_found: dict[int, dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """目录名优先；时间窗始终跟地图图题。"""
    merged = {sid: dict(row) for sid, row in labels.items()}
    for sid, chart in chart_found.items():
        current = dict(merged.get(sid) or {})
        if not current.get("name"):
            for key in ("name", "group_name", "device_name"):
                if chart.get(key):
                    current[key] = chart[key]
        if chart.get("window_hours"):
            current["window_hours"] = chart["window_hours"]
            current["window_label"] = chart.get("window_label")
        merged[sid] = current
    return merged


def _hours_from_label(raw: Any) -> int:
    try:
        hours = int(raw)
    except (TypeError, ValueError):
        return WINDOW_HOURS
    if hours <= 0 or hours > 48:
        return WINDOW_HOURS
    return hours


def _sort_key(graph: dict[str, Any]) -> tuple[int, int, int]:
    return (
        graph["top"] if isinstance(graph.get("top"), int) else 10**9,
        graph["left"] if isinstance(graph.get("left"), int) else 10**9,
        int(graph["sensor_id"]),
    )


def _clean_label(value: str | None) -> str | None:
    if not value:
        return None
    text = re.sub(r"\s+", " ", value).strip()
    if not text or _DENIED_RE.search(text):
        return None
    return text


def parse_sensor_labels(xml: str) -> dict[str, str | None]:
    """getsensordetails.xml 里的名字。Access Denied 当成没有，不往外传这句原文。"""
    found: dict[str, str | None] = {"name": None, "group_name": None, "device_name": None}
    mapping = {
        "name": "name",
        "parentgroupname": "group_name",
        "parentdevicename": "device_name",
    }
    for match in _TAG_RE.finditer(xml or ""):
        key = mapping.get(match.group("tag").lower())
        if key:
            found[key] = _clean_label(match.group("value"))
    return found


def _local_labels(sensor_ids: list[int]) -> dict[int, dict[str, str | None]]:
    """目录里已有的传感器直接用本地名字，不再打 PRTG。"""
    if not sensor_ids:
        return {}
    try:
        from sqlalchemy import bindparam, text

        from backend.database import SessionLocal
    except Exception:  # noqa: BLE001 — 库不可用时退回 PRTG，不让页签整个失败
        logger.warning("Key Link 读本地传感器名失败", exc_info=True)
        return {}
    sql = text(
        "SELECT objid, sensor_name, group_name, device_name "
        "FROM prtg_sensors WHERE objid IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    try:
        db = SessionLocal()
    except Exception:  # noqa: BLE001
        logger.warning("Key Link 打开数据库失败", exc_info=True)
        return {}
    try:
        rows = db.execute(sql, {"ids": sensor_ids}).fetchall()
    except Exception:  # noqa: BLE001
        logger.warning("Key Link 查询 prtg_sensors 失败", exc_info=True)
        return {}
    finally:
        db.close()
    labels: dict[int, dict[str, str | None]] = {}
    for objid, sensor_name, group_name, device_name in rows:
        labels[int(objid)] = {
            "name": _clean_label(sensor_name),
            "group_name": _clean_label(group_name),
            "device_name": _clean_label(device_name),
        }
    return labels


def _remote_labels(client: Any, sensor_ids: list[int]) -> tuple[dict[int, dict[str, str | None]], bool]:
    """逐个问对象名。第一个就被拒绝时不再继续打，避免 24 次无效请求。"""
    found: dict[int, dict[str, str | None]] = {}
    denied = False
    for sensor_id in sensor_ids:
        try:
            xml = client.get_text("/api/getsensordetails.xml", {"id": str(sensor_id)})
        except PrtgError:
            logger.warning("Key Link 读取传感器名失败 sensor_id=%s", sensor_id)
            denied = True
            break
        labels = parse_sensor_labels(xml)
        if labels["name"] is None and _DENIED_RE.search(xml or ""):
            denied = True
            break
        found[sensor_id] = labels
    return found, denied


def _avg_seconds_for_span(start: datetime, end: datetime) -> int:
    """2 小时及以内用 60 秒，和 Live Graph 一致。更长的图用 5 分钟。

    AAA eth12 这类 24 小时图如果按 60 秒去要，大约四成格子是 0、夹着尖峰，
    PRTG 自己的图却是 5 分钟平滑曲线（最小值也在百万 kbit/s）。
    """
    span = max((end - start).total_seconds(), 0)
    if span > 3 * 3600:
        return 300
    return HISTORIC_AVG_SECONDS


def _fetch_points(config: PrtgConfig, sensor_id: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
    with PrtgClient(config, max_retries=1, backoff_seconds=0.3, read_timeout=25) as client:
        text = client.historicdata_csv(
            sensor_id, start, end, avg=_avg_seconds_for_span(start, end),
        )
    return points_from_historic(parse_historic_csv(text))


def assemble_key_link(
    graphs: list[dict[str, Any]],
    points_by_sensor: dict[int, list[dict[str, Any]]],
    labels_by_sensor: dict[int, dict[str, str | None]],
    *,
    names_checked: bool,
    generated_at: datetime,
    baselines: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把地图位置、时序和名字合成接口载荷。纯函数，测试走这里。

    `baselines` 为 None 表示这次调用没有做 P90 判定（测试 / 没接库的调用），
    载荷里 `p90` 也是 None，前端显示「—」而不是「未超过 20%」。传空字典
    则表示「判定做了，但没有任何链路有基线」，与前者区分得开。
    """
    ordered = sorted(graphs, key=_sort_key)
    items = []
    latest_clock: datetime | None = None
    missing_name = False
    for graph in ordered:
        sensor_id = int(graph["sensor_id"])
        points = points_by_sensor.get(sensor_id) or []
        labels = labels_by_sensor.get(sensor_id) or {}
        name = labels.get("name")
        if not name:
            missing_name = True
        window_hours = _hours_from_label(labels.get("window_hours"))
        baseline = (baselines or {}).get(sensor_id) if baselines is not None else None
        p90 = baseline.get("p90") if baseline else None
        current = _last_value(points, "in_kbit_s")
        drop_pct = None
        if isinstance(p90, (int, float)) and p90 > 0 and current is not None:
            drop_pct = (p90 - current) / p90 * 100
        clock = _last_value_clock(points)
        if clock is not None and (latest_clock is None or clock > latest_clock):
            latest_clock = clock
        items.append({
            "sensor_id": sensor_id,
            "graph_id": graph.get("graph_id"),
            "top": graph.get("top"),
            "left": graph.get("left"),
            "name": name,
            "group_name": labels.get("group_name"),
            "device_name": labels.get("device_name"),
            "window_hours": window_hours,
            "window_label": labels.get("window_label"),
            "points": points,
            **series_stats(points),
            "p90_in_kbit_s": p90 if isinstance(p90, (int, float)) else None,
            "p90_drop_pct": round(drop_pct, 1) if drop_pct is not None else None,
            "p90_abnormal": (drop_pct > P90_THRESHOLD_PCT) if drop_pct is not None else None,
            "p90_samples": baseline.get("samples") if baseline else None,
            "p90_days": baseline.get("days") if baseline else None,
        })
    return {
        "map_id": MAP_ID,
        "map_name": MAP_NAME,
        "window": "2h",
        "window_hours": WINDOW_HOURS,
        "unit": "kbit/s",
        "generated_at": generated_at.isoformat() + "Z",
        "names_available": names_checked and not missing_name,
        "count": len(items),
        # 门户 VIP 链路状态卡只读这一份，不在前端重算 P90 / 20% 阈值。
        "p90": (
            p90_summary(
                items,
                latest_at=latest_clock.isoformat() + "Z" if latest_clock else None,
            )
            if baselines is not None
            else None
        ),
        "graphs": items,
    }


def _load_baselines(
    fetcher: Callable[[list[int], dict[int, datetime]], dict[int, dict[str, Any]]] | None,
    sensor_ids: list[int],
    points_by_sensor: dict[int, list[dict[str, Any]]],
) -> dict[int, dict[str, Any]] | None:
    """取每条链路的 7 天同时刻 P90；取不到时返回空字典（卡片显示「—」）。"""
    if fetcher is None:
        return None
    latest_by_sensor: dict[int, datetime] = {}
    for sensor_id, points in points_by_sensor.items():
        clock = _last_value_clock(points)
        if clock is not None:
            latest_by_sensor[sensor_id] = clock
    try:
        return fetcher(sensor_ids, latest_by_sensor)
    except Exception:  # noqa: BLE001 — 基线读不到时链路数照常显示
        logger.warning("Key Link 7 天基线读取失败", exc_info=True)
        return {}


def _p90_baselines(
    sensor_ids: list[int], latest_by_sensor: dict[int, datetime],
) -> dict[int, dict[str, Any]]:
    """延迟导入，避免 key_link ↔ key_link_store 的循环依赖。"""
    from backend.services.prtg.key_link_store import load_p90_baselines

    return load_p90_baselines(sensor_ids, latest_by_sensor)


def _build_key_link(
    *,
    client: Any | None = None,
    config: PrtgConfig | None = None,
    now: datetime | None = None,
    local_labels: Callable[[list[int]], dict[int, dict[str, str | None]]] | None = None,
    point_fetcher: Callable[[PrtgConfig, int, datetime, datetime], list[dict[str, Any]]] | None = None,
    chart_name_fetcher: (
        Callable[[PrtgConfig, list[tuple[int, dict[str, str]]]], dict[int, dict[str, Any]]] | None
    ) = None,
    skip_history: bool = False,
    baseline_fetcher: (
        Callable[[list[int], dict[int, datetime]], dict[int, dict[str, Any]]] | None
    ) = None,
) -> dict[str, Any]:
    """真正取数：地图 HTML、每张图的对象名、各自时间窗的历史。**不碰缓存**，由调用方决定。

    skip_history 只拿地图和图题（7 天视图用），不打 historicdata。
    baseline_fetcher 是门户卡片的 7 天同时刻 P90 取数口；测试不传就不读库。
    """
    owns_client = client is None
    if client is None or (config is None and point_fetcher is None):
        settings = load_settings()
        config = config or settings.config
        if client is None:
            client = PrtgClient(config, max_retries=1, backoff_seconds=0.3, read_timeout=30)
    fetcher = point_fetcher or _fetch_points
    end = now or datetime.now()
    try:
        html = client.get_text("/controls/mapview.htm", {"id": str(MAP_ID)})
        graphs = parse_map_graphs(html)
        sensor_ids = list(dict.fromkeys(int(g["sensor_id"]) for g in graphs))
        labels = (local_labels or _local_labels)(sensor_ids)
        # 时间窗以地图那张图的标题为准。目录里即使已有名字，也要读图题，
        # 否则 24 小时图会被当成 2 小时。测试替身不在这里打真 PRTG。
        if chart_name_fetcher is not None or point_fetcher is None:
            params_by_sensor = {
                int(graph["sensor_id"]): graph.get("chart_params") or {}
                for graph in graphs
            }
            items = [(sid, params_by_sensor.get(sid) or {}) for sid in sensor_ids]
            resolver = chart_name_fetcher or _resolve_chart_names
            try:
                chart_found = resolver(config, items)
            except Exception:  # noqa: BLE001 — 取不到名字不影响出图
                logger.warning("Key Link 图题取名失败", exc_info=True)
                chart_found = {}
            labels = _merge_chart_labels(labels, chart_found)
        still_missing = [sid for sid in sensor_ids if not (labels.get(sid) or {}).get("name")]
        if still_missing:
            for sid, remote in _remote_labels(client, still_missing)[0].items():
                current = dict(labels.get(sid) or {})
                current.update(remote)
                labels[sid] = current
        points_by_sensor: dict[int, list[dict[str, Any]]] = {}
        if skip_history:
            points_by_sensor = {sid: [] for sid in sensor_ids}
        elif sensor_ids and config is not None:
            workers = 1 if point_fetcher is not None else min(_WORKERS, len(sensor_ids))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(
                        fetcher, config, sid,
                        end - timedelta(hours=_hours_from_label((labels.get(sid) or {}).get("window_hours"))),
                        end,
                    ): sid
                    for sid in sensor_ids
                }
                for future, sid in ((item, futures[item]) for item in futures):
                    try:
                        points_by_sensor[sid] = future.result()
                    except Exception:  # noqa: BLE001 — 单传感器失败留空，不拖垮整页
                        logger.warning("Key Link 历史数据失败 sensor_id=%s", sid, exc_info=True)
                        points_by_sensor[sid] = []
        payload = assemble_key_link(
            graphs, points_by_sensor, labels,
            names_checked=True, generated_at=end,
            baselines=_load_baselines(baseline_fetcher, sensor_ids, points_by_sensor),
        )
    finally:
        if owns_client and client is not None:
            client.close()

    return payload


def _read_cached_payload() -> dict[str, Any] | None:
    """命中未过期的缓存则返回 payload，否则 None。"""
    with _cache_lock:
        hit = _cache.get("payload")
        if hit and time.monotonic() - hit["at"] < CACHE_SECONDS:
            return hit["data"]
    return None


def _store_cached_payload(payload: dict[str, Any]) -> None:
    with _cache_lock:
        _cache["payload"] = {"at": time.monotonic(), "data": payload}


def fetch_key_link(
    *,
    client: Any | None = None,
    config: PrtgConfig | None = None,
    now: datetime | None = None,
    use_cache: bool = True,
    local_labels: Callable[[list[int]], dict[int, dict[str, str | None]]] | None = None,
    point_fetcher: Callable[[PrtgConfig, int, datetime, datetime], list[dict[str, Any]]] | None = None,
    chart_name_fetcher: (
        Callable[[PrtgConfig, list[tuple[int, dict[str, str]]]], dict[int, dict[str, Any]]] | None
    ) = None,
    span: str = "2h",
) -> dict[str, Any]:
    """拉地图和各图自己的历史。client 只用于地图 HTML 与对象名；历史各开自己的连接。

    span=7d 只读本地已保存的 5 分钟曲线，不在这次请求里向 PRTG 拉 7 天。

    冷缓存时做 single-flight：并发请求只让一个线程真正打 PRTG（一轮是 1 次
    mapview + 24 次 historicdata + 至多 24 次 chart.svg，实测约 10 秒），其余
    线程在这把锁上等，醒来直接复用刚写回的缓存，避免门户多用户同时打开时并发
    放大。传了测试替身（client / point_fetcher / 固定 now 等）的调用不走这把锁：
    那些调用各自独立，串行化没有意义，还可能串数据。
    """
    if span == "7d" and client is None and point_fetcher is None and chart_name_fetcher is None:
        from backend.services.prtg.key_link_store import load_seven_day

        return load_seven_day()

    if use_cache:
        cached = _read_cached_payload()
        if cached is not None:
            return cached

    production = (
        client is None
        and config is None
        and now is None
        and local_labels is None
        and point_fetcher is None
        and chart_name_fetcher is None
    )
    if not production:
        payload = _build_key_link(
            client=client,
            config=config,
            now=now,
            local_labels=local_labels,
            point_fetcher=point_fetcher,
            chart_name_fetcher=chart_name_fetcher,
        )
        if use_cache:
            _store_cached_payload(payload)
        return payload

    with _fetch_lock:
        if use_cache:
            cached = _read_cached_payload()
            if cached is not None:
                return cached
        payload = _build_key_link(baseline_fetcher=_p90_baselines)
        _kick_archive(payload)
        if use_cache:
            _store_cached_payload(payload)
        return payload


def _kick_archive(payload: dict[str, Any]) -> None:
    """实时图返回之后再后台补 7 天（增量），不占这次页面请求。"""
    try:
        from backend.services.prtg.key_link_store import schedule_refresh

        schedule_refresh([int(item["sensor_id"]) for item in payload.get("graphs") or []])
    except Exception:  # noqa: BLE001
        logger.warning("Key Link 7 天归档调度失败", exc_info=True)
