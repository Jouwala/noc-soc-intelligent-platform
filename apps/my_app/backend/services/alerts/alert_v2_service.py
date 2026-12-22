"""实时告警 V2：把 realtime_alarm 映射为控制台行，并持久化人工处置状态。

口径（与前端说明保持一致）：

- 列表只读当前 ``realtime_alarm`` 快照（上游每轮整表重建，当前活动告警）。
- 严重度按页面四档归并：Critical→CRITICAL、Major→HIGH、Minor/Warning→MEDIUM、
  Event/其它→LOW；``severity_source`` 保留上游原文，抽屉里可见。
- ACK / RESOLVED 是 V2 页面在 ``alert_triage`` 中记录的人工处置状态，不回写
  eFlow，也不代表上游告警已清除或工单已关闭；realtime_alarm 消失仍由上游同步决定。
- 处置按告警 ID 幂等 upsert；已 RESOLVED 的告警不能回退成 ACKED。
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

SEVERITY_LABEL = {
    1: "CRITICAL",
    2: "HIGH",
    3: "MEDIUM",
    4: "MEDIUM",
    5: "LOW",
}
SEVERITY_NAME_LABEL = {
    "critical": "CRITICAL", "crit": "CRITICAL",
    "major": "HIGH", "high": "HIGH",
    "minor": "MEDIUM", "warning": "MEDIUM", "warn": "MEDIUM", "medium": "MEDIUM",
    "event": "LOW", "info": "LOW", "low": "LOW",
}

_RAW_KEYS = (
    "id", "aid", "alarmkey", "alarmcode", "alarm_title", "codename",
    "alarmtypename", "perceivedseverity", "perceivedseverityname",
    "clearstate", "clearstatename", "ackstate", "ackstatename",
    "alarmraisedtime", "servertime", "durationname", "site_id", "site_name",
    "region", "networktype", "type", "restypename", "object_name", "cell_name",
    "vendor", "transmission_type", "tt_id", "assigned_status", "assigned_user",
    "acktime", "additionaltext",
)


class AlertTriageError(ValueError):
    """带 HTTP 语义的处置错误，路由层负责转成统一错误响应。"""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "null", "--"}:
        return None
    return text


def _rows(conn, sql: str, params=()) -> list[dict]:
    """双模取行：SQLite Row 与 PG 包装行都按 cursor.description 转 dict。"""
    cur = conn.execute(sql, params) if params else conn.execute(sql)
    cols = [desc[0] for desc in (cur.description or [])]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return int(num) if num.is_integer() else num


def _iso_from_ms(value) -> tuple[str | None, int | None]:
    num = _number(value)
    if num is None:
        return None, None
    ms = int(num)
    try:
        dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None, None
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z"), ms


def _alert_id(row: dict) -> str:
    for key in ("id", "aid", "alarmkey"):
        value = _text(row.get(key))
        if value:
            return value
    return ""


def _tech_from_record(row: dict) -> str:
    match = re.search(r"-(\d+G)\b", str(row.get("type") or ""))
    if match:
        return match.group(1)
    restype = str(row.get("restypename") or "")
    if "GNB" in restype.upper() or "ENODEB" in restype.upper():
        return "4G"
    if "NODEB" in restype.upper():
        return "3G"
    if "BTS" in restype.upper():
        return "2G"
    return "OTHER"


def map_alert(row: dict, triage: dict | None = None) -> dict:
    """realtime_alarm 原始行 + alert_triage 行 → 前端 AlertItem。"""
    raised_at, raised_ms = _iso_from_ms(row.get("alarmraisedtime"))
    severity_num = _number(row.get("perceivedseverity"))
    severity_source = _text(row.get("perceivedseverityname"))
    # 与旧告警总览口径一致：名称优先，数字兜底；避免名称已是 Critical 但数字为空时误降为 LOW。
    severity = SEVERITY_NAME_LABEL.get((severity_source or "").strip().lower())
    if severity is None:
        severity = SEVERITY_LABEL.get(int(severity_num), "LOW") if severity_num is not None else "LOW"
    if not severity_source and severity_num is not None:
        severity_source = f"P{int(severity_num)}"
    rule_name = _text(row.get("alarm_title")) or _text(row.get("codename")) or _text(row.get("reasonname")) or "—"
    message = _text(row.get("additionaltext")) or rule_name
    triage = triage or {}
    status = triage.get("status") if triage.get("status") in {"ACKED", "RESOLVED"} else "FIRING"
    triage_ms = _number(triage.get("updated_at"))
    triage_at = _iso_from_ms(triage_ms)[0] if triage_ms is not None else None

    metrics = {
        "alarm_code": _number(row.get("alarmcode")),
        "perceived_severity": severity_num,
        "match_count": _number(row.get("match_count")),
        "root_count": _number(row.get("rootcount")),
    }
    metrics = {key: value for key, value in metrics.items() if value is not None}
    raw = {key: row.get(key) for key in _RAW_KEYS if row.get(key) is not None}

    return {
        "id": _alert_id(row),
        "raised_at": raised_at,
        "raised_at_ms": raised_ms,
        "severity": severity,
        "severity_source": severity_source,
        "status": status,
        "triage_updated_at": triage_at,
        "triage_updated_by": _text(triage.get("updated_by")),
        "site_id": _text(row.get("site_id")) or "—",
        "site_name": _text(row.get("site_name")) or "—",
        "region": _text(row.get("region")) or "—",
        "tech": _tech_from_record(row),
        "network_type": _text(row.get("networktype")) or "—",
        "vendor": _text(row.get("vendor")),
        "rule_name": rule_name,
        "message": message,
        "duration": _text(row.get("durationname")) or "—",
        "tt_id": _text(row.get("tt_id")),
        "alarm_code": _text(row.get("alarmcode")),
        "alarm_type": _text(row.get("alarmtypename")),
        "object_name": _text(row.get("object_name")),
        "alarm_key": _text(row.get("alarmkey")),
        "upstream_ack": _text(row.get("ackstatename")),
        "assignee": _text(row.get("assigned_user")),
        "metrics": metrics,
        "raw": raw,
    }


def _sync_updated_at(conn) -> str | None:
    try:
        cur = conn.execute(
            "SELECT completed_at FROM task_execution_log "
            "WHERE task_id='eflow_active_alarm' AND success=1 AND completed_at IS NOT NULL "
            "ORDER BY completed_at DESC LIMIT 1"
        )
        row = cur.fetchone()
        value = row[0] if row else None
        if value:
            text = str(value).strip().replace(" ", "T")
            if text.endswith("Z") or re.search(r"[+-]\d{2}:\d{2}$", text):
                return text
            return text + "Z"
    except Exception:  # noqa: BLE001
        return None
    return None


def list_alerts(conn) -> dict:
    """返回全量当前活动告警（V2 全量结果集，供前端本地搜索/逐列过滤）。"""
    rows = _rows(conn, "SELECT * FROM realtime_alarm")
    active_ids: list[str] = []
    seen_ids: set[str] = set()
    for row in rows:
        alert_id = _alert_id(row)
        if alert_id and alert_id not in seen_ids:
            seen_ids.add(alert_id)
            active_ids.append(alert_id)
    # 只取当前快照涉及的处置记录：alert_triage 会长期累积，不能每次全表读。
    triage_rows: list[dict] = []
    for start in range(0, len(active_ids), 400):
        chunk = active_ids[start:start + 400]
        placeholders = ",".join("?" for _ in chunk)
        triage_rows.extend(_rows(
            conn,
            "SELECT alert_id, status, updated_by, updated_at FROM alert_triage "
            f"WHERE alert_id IN ({placeholders})",
            chunk,
        ))
    triage = {str(row["alert_id"]): row for row in triage_rows}
    items = [map_alert(row, triage.get(_alert_id(row))) for row in rows]
    items = [item for item in items if item["id"]]
    items.sort(
        key=lambda item: (item["raised_at_ms"] or 0, item["id"]),
        reverse=True,
    )
    counts = {
        "total": len(items),
        "firing": sum(1 for item in items if item["status"] == "FIRING"),
        "acked": sum(1 for item in items if item["status"] == "ACKED"),
        "resolved": sum(1 for item in items if item["status"] == "RESOLVED"),
        "critical": sum(
            1 for item in items
            if item["severity"] == "CRITICAL" and item["status"] != "RESOLVED"
        ),
    }
    updated_at = _sync_updated_at(conn) or max(
        (item["raised_at"] for item in items if item["raised_at"]), default=None
    )
    return {
        "items": items,
        "counts": counts,
        "updated_at": updated_at,
        "meta": {"truncated": False, "source": "realtime_alarm"},
    }


def apply_triage(conn, alert_ids: list[str], action: str, actor: str) -> dict:
    """批量 ACK / RESOLVED，整批校验通过后在同一事务内 upsert。"""
    if action not in {"ACKED", "RESOLVED"}:
        raise AlertTriageError(422, "非法处置动作")
    ids = []
    seen = set()
    for raw in alert_ids:
        value = str(raw or "").strip()
        if not value or len(value) > 96:
            raise AlertTriageError(422, "告警 ID 非法")
        if value not in seen:
            seen.add(value)
            ids.append(value)
    if not ids:
        raise AlertTriageError(422, "至少选择一条告警")
    if len(ids) > 500:
        raise AlertTriageError(422, "一次最多处置 500 条告警")
    actor = str(actor or "").strip()
    if not actor:
        raise AlertTriageError(401, "未登录：请通过统一门户登录")

    # 路由每次用新连接；显式 BEGIN 让 PG 的自动提交连接也把校验与全部 upsert
    # 放进同一事务（SQLite 默认延迟事务；异常由上下文管理器统一回滚）。
    conn.execute("BEGIN")
    active = {
        _alert_id(row)
        for row in _rows(conn, "SELECT id, aid, alarmkey FROM realtime_alarm")
    }
    active.discard("")
    missing = [alert_id for alert_id in ids if alert_id not in active]
    if missing:
        raise AlertTriageError(404, f"告警已不在当前活动快照中: {', '.join(missing[:5])}")

    now_ms = int(time.time() * 1000)
    sql = (
        "INSERT INTO alert_triage (alert_id, status, updated_by, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT (alert_id) DO UPDATE SET "
        "status = excluded.status, updated_by = excluded.updated_by, updated_at = excluded.updated_at "
        # 并发安全：条件写进同一条 upsert，不依赖先查后写；RESOLVED→ACKED 的
        # DO UPDATE 不生效，rowcount=0 立即抛 409，由外层事务整批回滚。
        "WHERE NOT (alert_triage.status = 'RESOLVED' AND excluded.status = 'ACKED')"
    )
    for alert_id in ids:
        result = conn.execute(sql, (alert_id, action, actor[:160], now_ms))
        if result.rowcount == 0:
            raise AlertTriageError(409, f"已解决的告警不能回退为已确认: {alert_id}")
    updated_at = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {
        "updated": len(ids),
        "alert_ids": ids,
        "status": action,
        "updated_by": actor[:160],
        "updated_at": updated_at,
    }
