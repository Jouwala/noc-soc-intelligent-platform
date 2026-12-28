# -*- coding: utf-8 -*-
"""Key Link 的七天曲线：后台写入，页面只读库。

七天 × 24 张图如果跟实时图一样在请求里问 PRTG，冷启动会从现在的约 10 秒
变成几十秒。所以：

- 「跟地图」的实时请求仍然只拉每张图自己的时间窗（2 小时或 24 小时）；
- 拉完后顺手在后台把 5 分钟粒度的最近 7 天补进 prtg_keylink_points；
  已经覆盖到最近的链路只补最近 1 小时（增量），不再每次重拉 7 天；
- 「7 天」开关只读这张表，请求路径不再打 historicdata；
- 同一张表同时给门户「VIP 链路状态」卡提供 7 天同时刻 P90 基线。
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from backend.database import DB_MODE, SessionLocal
from backend.models.prtg_keylink import PrtgKeylinkPoint
from backend.services.prtg.key_link import (
    P90_MIN_DAYS,
    P90_WINDOW_HOURS,
    _build_key_link,
    assemble_key_link,
    same_slot_p90,
    series_stats,
)

logger = logging.getLogger(__name__)

ARCHIVE_HOURS = 168
ARCHIVE_AVG_SECONDS = 300
# 归档留 7.5 天：7 天窗口之外再给 12 小时余量，避免窗口左端的同一时刻档
# 在下一轮补数前被裁掉。
KEEP_HOURS = 180
FILL_OK_SECONDS = 600
FILL_RETRY_SECONDS = 90
# 已经覆盖到最近的链路，每次补数只回看 1 小时，覆盖 PRTG 的 5 分钟取整
# 和迟到数据；不再每次重拉整个 7 天。
INCREMENTAL_HOURS = 1
# 最近一条样本的最大年龄。停止上报的传感器不能因为「历史跨度够 7 天」
# 就算已覆盖：那样页面会一直显示停更前的数据，还不会触发补数。
# Key Link 当前粒度是 60 / 300 秒；若以后接入 >30 分钟一条的低频传感器，
# 需要同步评估这个阈值，否则正常低频链路会被误判成停更。
MAX_SAMPLE_AGE_SECONDS = 30 * 60
# 7 天 / 5 分钟 = 2016 个应有桶。有值桶低于 80% 视为窗口内有明显空洞。
# 2026-12-28 事故：行在、但 in/out 都是 NULL 的桶曾被当成「已覆盖」，
# 中间空洞永远不触发全量重拉。判洞一律以非空值为准。
EXPECTED_ARCHIVE_BUCKETS = ARCHIVE_HOURS * 3600 // ARCHIVE_AVG_SECONDS
HOLE_MIN_RATIO = 0.8
# 已存行里空值行占比达到该值也按空洞处理：此时有值桶可能仍高于 80%
# （例如 12% 的 NULL），但图上会持续出现零散断点，需要一次性全量回填。
NULL_ROW_HOLE_RATIO = 0.1


_state_lock = threading.Lock()
_fill_thread: threading.Thread | None = None
_last_attempt = 0.0
_last_success = 0.0
# 已经为「窗口内有空洞」额外补过一次的链路；同一进程内不再重复补。
_hole_retried: set[int] = set()
_structure_cache: dict[str, Any] = {}
_STRUCTURE_TTL = 60


def bucket_time(moment: datetime) -> datetime:
    """收到的采样落到最近的 5 分钟整点。同一格后来的覆盖先前的。

    PRTG 的 5 分钟行经常是「整点」和「差 1 微秒满 5 分钟」成对出现
    （10:30:00 与 10:34:59.999998）。向下取整会把这两行并成一格，
    两天曲线少掉大约两成点。就近取整才能分开。
    """
    floored = moment.replace(second=0, microsecond=0)
    remainder = floored.minute % 5
    if remainder >= 3:
        delta = 5 - remainder
    else:
        delta = -remainder
    return floored + timedelta(minutes=delta)


def points_to_rows(sensor_id: int, points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """historic 点 → 可入库的行。同一 5 分钟格只留最后一点。"""
    kept: dict[datetime, dict[str, Any]] = {}
    for point in points:
        moment = _parse_point_time(point.get("t"))
        if moment is None:
            continue
        slot = bucket_time(moment)
        kept[slot] = {
            "sensor_objid": int(sensor_id),
            "sample_time": slot,
            "in_kbit": _num(point.get("in_kbit_s")),
            "out_kbit": _num(point.get("out_kbit_s")),
        }
    return list(kept.values())


def overlay_saved(
    structure: dict[str, Any],
    rows: list[Any],
    *,
    filling: bool,
    generated_at: datetime,
) -> dict[str, Any]:
    """用库里的 5 分钟点替换结构里的空曲线。纯函数。"""
    by_sensor: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        sensor_id = int(row[0])
        moment = row[1]
        if not isinstance(moment, datetime):
            continue
        by_sensor.setdefault(sensor_id, []).append({
            "t": moment.isoformat() + "Z",
            "in_kbit_s": _num(row[2]),
            "out_kbit_s": _num(row[3]),
        })
    for points in by_sensor.values():
        points.sort(key=lambda item: item["t"])
    graphs = []
    for graph in structure.get("graphs") or []:
        sensor_id = int(graph["sensor_id"])
        points = by_sensor.get(sensor_id) or []
        item = dict(graph)
        item["points"] = points
        item.update(series_stats(points))
        item["window_hours"] = ARCHIVE_HOURS
        item["window_label"] = None
        graphs.append(item)
    payload = dict(structure)
    payload["graphs"] = graphs
    payload["window"] = "7d"
    payload["window_hours"] = ARCHIVE_HOURS
    payload["filling"] = filling
    payload["generated_at"] = generated_at.isoformat() + "Z"
    payload["count"] = len(graphs)
    return payload


def schedule_refresh(sensor_ids: list[int], *, full: bool = False) -> bool:
    """后台补最近 7 天。已在跑或刚成功过就不再打 PRTG。

    `full=True` 重拉整个 7 天窗口（首次铺装、覆盖不足或窗口内有空洞）；
    否则只补最近 `INCREMENTAL_HOURS`，避免每 10 分钟重拉 7 天。
    返回**本轮是否真的新起了填充**；调用方用它决定要不要向前端报「补数中」
    （节流期返回 False，页面不应继续轮询）。
    """
    if not sensor_ids:
        return False
    return _ensure_fill([int(sid) for sid in sensor_ids], full=full)


def load_seven_day() -> dict[str, Any]:
    """7 天视图：地图结构可缓存，曲线只读库。库还空着就后台补，不让请求等 PRTG。"""
    structure = _cached_structure()
    sensor_ids = [int(g["sensor_id"]) for g in structure.get("graphs") or []]
    now = datetime.now().replace(microsecond=0)
    rows = _read_rows(now - timedelta(hours=ARCHIVE_HOURS))
    covered = _covered_hours(rows, now, sensor_ids)
    holes = _sensor_holes(rows, sensor_ids)
    with _state_lock:
        new_holes = holes - _hole_retried
    started = False
    if sensor_ids:
        if covered < ARCHIVE_HOURS - 6 or new_holes:
            started = schedule_refresh(sensor_ids, full=True)
            if started and new_holes:
                # 空洞只额外补一次；补不回来（上游缺桶）就让它如实断着。
                with _state_lock:
                    _hole_retried.update(new_holes)
        else:
            # 覆盖已满时也补最近 1 小时：只开 7 天页、没开门户卡片时，
            # 归档不能停在首次铺装那一刻（节流由 schedule_refresh 管）。
            started = schedule_refresh(sensor_ids)
    with _state_lock:
        # 已经补满 / 不再有空洞的链路，下次出现新空洞时允许再补一次
        _hole_retried.intersection_update(holes)
    # 「补数中」只表示**确实有填充在跑**，或本轮刚起了一个：否则某条链路
    # 上游本来就没有数据时，covered 永远为 0，前端会每 5 秒轮询一个永远
    # 不会完成的填充、页面永远停在 loading。填充结束后下一轮会自然停下。
    filling = fill_running() or started
    return overlay_saved(structure, rows, filling=filling, generated_at=now)


def fill_running() -> bool:
    with _state_lock:
        thread = _fill_thread
    return thread is not None and thread.is_alive()


def _cached_structure() -> dict[str, Any]:
    now = time.monotonic()
    with _state_lock:
        hit = _structure_cache.get("payload")
        if hit and now - hit["at"] < _STRUCTURE_TTL:
            return copy.deepcopy(hit["data"])
    try:
        # 只要地图和标题。skip_history 不拉 historicdata，名字仍走图题缓存。
        payload = _build_key_link(skip_history=True)
    except Exception:  # noqa: BLE001 — 地图失败时 7 天开关不能 500
        logger.warning("Key Link 读取地图结构失败", exc_info=True)
        payload = empty_structure()
    with _state_lock:
        _structure_cache["payload"] = {"at": time.monotonic(), "data": payload}
    return copy.deepcopy(payload)


def _ensure_fill(sensor_ids: list[int], *, full: bool = False) -> bool:
    global _fill_thread
    with _state_lock:
        if _fill_thread is not None and _fill_thread.is_alive():
            return False
        elapsed = time.monotonic() - _last_attempt
        if _last_success and time.monotonic() - _last_success < FILL_OK_SECONDS:
            return False
        if _last_attempt and elapsed < FILL_RETRY_SECONDS:
            return False
        ids = list(dict.fromkeys(sensor_ids))
        thread = threading.Thread(
            target=_fill, args=(ids,), kwargs={"full": full},
            name="prtg-keylink-7d", daemon=True,
        )
        _fill_thread = thread
        thread.start()
        return True


def _fill(sensor_ids: list[int], *, full: bool = False) -> None:
    global _last_attempt, _last_success
    with _state_lock:
        _last_attempt = time.monotonic()
    ok = False
    try:
        from backend.services.prtg.client import PrtgClient
        from backend.services.prtg.parsing import parse_historic_csv
        from backend.services.prtg.key_link import points_from_historic
        from backend.services.prtg.settings import load_settings

        config = load_settings().config
        end = datetime.now().replace(microsecond=0)
        window_start = end - timedelta(hours=ARCHIVE_HOURS)
        latest: dict[int, datetime] = {}
        counts: dict[int, int] = {}
        if not full:
            for row in _read_rows(window_start):
                try:
                    sensor_id = int(row[0])
                except (TypeError, ValueError, IndexError):
                    continue
                moment = row[1]
                if not isinstance(moment, datetime):
                    continue
                counts[sensor_id] = counts.get(sensor_id, 0) + 1
                if sensor_id not in latest or moment > latest[sensor_id]:
                    latest[sensor_id] = moment
        # 连 P90 最少天数都不到的链路（首次铺装 / 新链路）直接拉满 7 天，
        # 否则「增量」只会补最近 1 小时，P90 永远攒不够 3 天。
        min_buckets = P90_MIN_DAYS * (24 * 3600 // ARCHIVE_AVG_SECONDS)
        wrote = False
        for sensor_id in sensor_ids:
            start = window_start
            last = latest.get(sensor_id)
            if last is not None and counts.get(sensor_id, 0) >= min_buckets:
                start = max(start, last - timedelta(hours=INCREMENTAL_HOURS))
            try:
                with PrtgClient(config, max_retries=1, backoff_seconds=0.3, read_timeout=40) as client:
                    text = client.historicdata_csv(
                        sensor_id, start, end, avg=ARCHIVE_AVG_SECONDS,
                    )
                points = points_from_historic(parse_historic_csv(text))
            except Exception:  # noqa: BLE001 — 单张失败不影响其它
                logger.warning("Key Link 7 天补数失败 sensor_id=%s", sensor_id, exc_info=True)
                continue
            batch = points_to_rows(sensor_id, points)
            if not batch:
                continue
            _write_rows(batch, end - timedelta(hours=KEEP_HOURS))
            wrote = True
        ok = wrote
    except Exception:  # noqa: BLE001
        logger.warning("Key Link 7 天补数整体失败", exc_info=True)
    with _state_lock:
        # 从**填充结束**开始算重试间隔：单轮超过 FILL_RETRY_SECONDS 时，
        # 若仍按开始时间算，结束后会立刻再起一轮，前端一直轮询。
        _last_attempt = time.monotonic()
        if ok:
            _last_success = _last_attempt


def _read_rows(since: datetime) -> list[Any]:
    try:
        db = SessionLocal()
    except Exception:  # noqa: BLE001
        logger.warning("Key Link 打开数据库失败", exc_info=True)
        return []
    try:
        return db.query(
            PrtgKeylinkPoint.sensor_objid,
            PrtgKeylinkPoint.sample_time,
            PrtgKeylinkPoint.in_kbit,
            PrtgKeylinkPoint.out_kbit,
        ).filter(
            PrtgKeylinkPoint.sample_time >= since,
        ).order_by(
            PrtgKeylinkPoint.sensor_objid,
            PrtgKeylinkPoint.sample_time,
        ).all()
    except SQLAlchemyError:
        logger.warning("Key Link 读取 2 天曲线失败（表可能还没迁移）", exc_info=True)
        return []
    finally:
        db.close()


def load_p90_baselines(
    sensor_ids: list[int],
    latest_by_sensor: dict[int, datetime] | None = None,
) -> dict[int, dict[str, Any]]:
    """每条链路「过去 7 天同一时刻档」的 Traffic In P90。

    `latest_by_sensor` 是实时接口里每条链路最后一个有值的样本时刻；基线必须
    对着**当前样本的时刻**取同一档，不能统一用 now —— 各链路最新样本可能差
    几分钟，跨过 5 分钟档就会取错桶。
    读库失败 / 样本不足 / P90=0 的链路直接不返回，由调用方记成 no_baseline
    （卡片显示「—」，不补 0）。
    """
    wanted = [int(sensor_id) for sensor_id in sensor_ids]
    if not wanted:
        return {}
    latest_by_sensor = latest_by_sensor or {}
    anchor = max(latest_by_sensor.values(), default=None) or datetime.now()
    try:
        rows = _read_rows(anchor - timedelta(hours=P90_WINDOW_HOURS))
    except Exception:  # noqa: BLE001 — 基线读不到时链路数照常显示
        logger.warning("Key Link 读取 7 天基线失败", exc_info=True)
        return {}
    by_sensor: dict[int, list[tuple[datetime, float]]] = {}
    for row in rows:
        try:
            sensor_id = int(row[0])
        except (TypeError, ValueError, IndexError):
            continue
        moment = row[1]
        value = _num(row[2])
        if not isinstance(moment, datetime) or value is None:
            continue
        by_sensor.setdefault(sensor_id, []).append((moment, value))
    result: dict[int, dict[str, Any]] = {}
    for sensor_id in wanted:
        target = latest_by_sensor.get(sensor_id)
        if target is None:
            continue
        found = same_slot_p90(sorted(by_sensor.get(sensor_id) or []), target)
        if found:
            result[sensor_id] = found
    return result


def _write_rows(rows: list[dict[str, Any]], cutoff: datetime) -> None:
    """写入 5 分钟归档点；冲突更新时 NULL 不覆盖已有非空值。

    PRTG 偶发返回同刻度的空行（尤其短窗口增量补数）。旧实现无条件用新行覆盖，
    会把已经归档好的正常值抹成 NULL，页面出现断线且不会自动恢复。
    这里按通道 COALESCE：上游明确给出非空值才更新该通道；
    新时刻的 NULL 行仍会插入（如实保留缺值），后续拿到好值再覆盖。
    """
    if DB_MODE == "pg":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    deduped = _dedupe(rows)
    db = SessionLocal()
    try:
        table = PrtgKeylinkPoint.__table__
        for offset in range(0, len(deduped), 400):
            chunk = deduped[offset:offset + 400]
            stmt = dialect_insert(table).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=["sensor_objid", "sample_time"],
                set_={
                    "in_kbit": func.coalesce(stmt.excluded.in_kbit, table.c.in_kbit),
                    "out_kbit": func.coalesce(stmt.excluded.out_kbit, table.c.out_kbit),
                },
            )
            db.execute(stmt)
        db.query(PrtgKeylinkPoint).filter(PrtgKeylinkPoint.sample_time < cutoff).delete(
            synchronize_session=False,
        )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.warning("Key Link 写入 2 天曲线失败", exc_info=True)
        raise
    finally:
        db.close()


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一条 INSERT 不能对同一主键出现两次，否则 PG 直接拒绝。"""
    by_key: dict[tuple[int, datetime], dict[str, Any]] = {}
    for row in rows:
        by_key[(int(row["sensor_objid"]), row["sample_time"])] = row
    return list(by_key.values())


def _covered_hours(rows: list[Any], now: datetime, sensor_ids: list[int]) -> float:
    """所有目标传感器里**最短**的那条覆盖时长（小时）。

    不能拿全表最早时间当覆盖度：只要一条链路写满 48 小时，其它还没补齐的
    传感器就会被误判为已覆盖，填充提前停止、2 天曲线缺一段。
    任一传感器没有任何行、或最近一条样本超过 `MAX_SAMPLE_AGE_SECONDS`
    （上游停更）时返回 0，让下一次补数重新尝试。

    中间空洞由 `_sensor_holes` 单独判定：这里只保证每条链路都覆盖到最近。
    """
    wanted = {int(sid) for sid in sensor_ids}
    if not wanted:
        return 0.0
    oldest: dict[int, datetime] = {}
    newest: dict[int, datetime] = {}
    for row in rows:
        try:
            sensor_id = int(row[0])
        except (TypeError, ValueError, IndexError):
            continue
        if sensor_id not in wanted or not isinstance(row[1], datetime):
            continue
        moment = row[1]
        if sensor_id not in oldest or moment < oldest[sensor_id]:
            oldest[sensor_id] = moment
        if sensor_id not in newest or moment > newest[sensor_id]:
            newest[sensor_id] = moment
    spans: list[float] = []
    for sensor_id in wanted:
        start = oldest.get(sensor_id)
        end = newest.get(sensor_id)
        if start is None or end is None:
            return 0.0
        if (now - end).total_seconds() > MAX_SAMPLE_AGE_SECONDS:
            return 0.0
        spans.append(max(0.0, (now - start).total_seconds() / 3600))
    return min(spans)


def _sensor_holes(rows: list[Any], sensor_ids: list[int]) -> set[int]:
    """窗口内有值桶不足、或空值行占比过高的链路。

    只用于**一次性**补数重试：真正的原因若是 PRTG 本身缺桶，重试也补不回来，
    所以同一链路在一个进程生命周期内最多额外补一次，不反复打上游。

    判定口径（2026-12-28 起）：
    - 只有 in_kbit / out_kbit 至少一个非空的行才算「有值桶」，
      NULL 行不再计入覆盖度；
    - 有值桶数低于 EXPECTED_ARCHIVE_BUCKETS * HOLE_MIN_RATIO（80%），
      或该链路窗口内空值行占已存行的比例 >= NULL_ROW_HOLE_RATIO（10%），
      都视为空洞，触发一次全量回填。
    """
    wanted = {int(sid) for sid in sensor_ids}
    if not wanted:
        return set()
    buckets: dict[int, set[datetime]] = {sid: set() for sid in wanted}
    observed: dict[int, set[datetime]] = {sid: set() for sid in wanted}
    for row in rows:
        try:
            sensor_id = int(row[0])
        except (TypeError, ValueError, IndexError):
            continue
        if sensor_id not in wanted or not isinstance(row[1], datetime):
            continue
        moment = row[1]
        observed[sensor_id].add(moment)
        if _row_has_value(row):
            buckets[sensor_id].add(moment)
    # 用浮点阈值，避免 int(460.8)=460 漏掉正好 460 个桶（低于 80%）
    threshold = EXPECTED_ARCHIVE_BUCKETS * HOLE_MIN_RATIO
    holes: set[int] = set()
    for sid in wanted:
        usable = len(buckets[sid])
        total = len(observed[sid])
        null_ratio = (total - usable) / total if total else 0.0
        if usable < threshold or null_ratio >= NULL_ROW_HOLE_RATIO:
            holes.add(sid)
    return holes


def _row_has_value(row: Any) -> bool:
    """行里 in_kbit / out_kbit 至少一个非空才算有值；缺列按旧口径视为有值。"""
    if len(row) <= 2:
        return True
    return any(row[index] is not None for index in range(2, min(len(row), 4)))


def _parse_point_time(value: Any) -> datetime | None:
    text = str(value or "")
    if text.endswith("Z"):
        text = text[:-1]
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# 结构拉取失败时仍给出和实时接口一样的空壳，避免 2 天开关 500。
def empty_structure(now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now()
    return assemble_key_link([], {}, {}, names_checked=False, generated_at=moment)
