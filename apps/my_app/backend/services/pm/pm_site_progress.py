# -*- coding: utf-8 -*-
"""Site PM Progress：按已同步的最新计划季度统计 PMT，而非当前日历季度。

计划标题明确的季度优先，缺季度标签时由计划号 PMPyyyymmddnnnn 的日期确定；
任务改期、工单补录和跨年不会改变计划归属。站点字段来自 PM 列表
assetId/assetName 的入库映射 asset_id/site_name。
完成沿用 PM 口径 status=Closed；周完成优先使用 last_close_time，缺失时只接受
经动作历史核实的最终审批关单时间，不使用流程进入或最后修改时间。
返回全量受控投影供搜索、过滤和一致下钻，动作历史不对外透传。
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

from backend.database import get_raw_connection
from backend.services.pm import pm_caliber as cal

logger = logging.getLogger(__name__)
_PLAN_DATE = re.compile(r"^PMP(\d{8})\d+$", re.IGNORECASE)
_PLAN_QUARTER = re.compile(r"(?<!\d)(\d{4})\s*[-_ ]?Q([1-4])(?!\d)", re.IGNORECASE)
_QUARTER_YEAR = re.compile(r"\bQ([1-4])\s*[,/_ -]\s*(\d{4})(?!\d)", re.IGNORECASE)
_MAX_TICKETS = 100_000


def plan_quarter(plan: str) -> tuple[int, int] | None:
    """接受实际 PMP 计划号或显式 YYYYQn；不猜测工单生成日和修改日。"""
    match = _PLAN_DATE.fullmatch(plan.strip())
    if match:
        try:
            day = datetime.strptime(match[1], "%Y%m%d").date()
        except ValueError:
            return None
        return (day.year, (day.month - 1) // 3 + 1) if 1000 <= day.year < 9999 else None
    match = _PLAN_QUARTER.search(plan)
    if match and 1000 <= int(match[1]) < 9999:
        return int(match[1]), int(match[2])
    match = _QUARTER_YEAR.search(plan)
    return (int(match[2]), int(match[1])) if match and 1000 <= int(match[2]) < 9999 else None


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _date(value) -> date | None:
    try:
        # 源字段为导出保存的时间文本，沿用源日期，不按浏览器时区重新分周。
        return datetime.fromisoformat(_text(value).replace("Z", "+00:00")).date()
    except (ValueError, TypeError):
        return None


def _completion_time(row: dict) -> str | None:
    """核实关单动作：不能把审批驳回或进入审批的时间当作完成时间。"""
    direct = _text(row.get("last_close_time"))
    if _date(direct):
        return direct
    try:
        normalized = datetime.fromisoformat(_text(row.get("last_flm_leader_approve_time")))
    except ValueError:
        return None
    actions = []
    # 同一列可含多次审批（例如先驳回、再批准）；必须核实最后一次动作。
    for part in re.split(r"(?=Operation Step:)", _text(row.get("flm_leader_approve_detail"))):
        if not part.strip():
            continue
        match = re.match(
            r"Operation Step:([^.]*)\. Operation Result:([^.]*)\. "
            r"Operation Time:([^.]*)\. Operator:.*?\. "
            r"Next Status:([^.]*)\. Assign To:", part.strip(), re.DOTALL,
        )
        if not match:
            return None
        try:
            # 导出动作时间允许 2026-12-2；规范列使用 2026-12-02。
            stamp = datetime.strptime(match[3].strip(), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        terminal = tuple(match[index].strip().casefold() for index in (1, 2, 4)) == (
            "flm leader approve", "approve to close", "closed",
        )
        actions.append((stamp, terminal))
    if not actions:
        return None
    latest = max(stamp for stamp, _terminal in actions)
    try:
        aligned = latest == normalized
    except TypeError:  # 时区表示不一致时不能确认是同一时刻，宁可不归类。
        return None
    if not aligned or not all(terminal for stamp, terminal in actions if stamp == latest):
        return None
    return normalized.isoformat(sep=" ")


def _week(day: date) -> dict:
    monday = day - timedelta(days=day.weekday())
    iso = monday.isocalendar()
    return {"key": f"{iso.year}-W{iso.week:02d}", "week": iso.week,
            "start": monday.isoformat(), "end": (monday + timedelta(days=6)).isoformat()}


def _rate(closed: int, planned: int) -> float | None:
    return round(closed / planned * 100, 1) if planned else None


def _empty() -> dict:
    return {"meta": {"quarter": None, "plans": [], "warnings": [],
                     "unmatched_sites": 0, "closed_without_time": 0},
            "weeks": [], "rows": [], "tickets": [], "total": 0,
            "summary": {"planned": 0, "closed": 0, "progress": None, "weekly": {}}}


def aggregate_progress(tickets: list[dict], sites: list[dict], *,
                       site_reference_available: bool = True) -> dict:
    """纯聚合：单号去重后选择最大计划季度，县汇总和下钻共用同一批工单。"""
    out = _empty()
    if not site_reference_available:
        out["meta"]["warnings"].append("site_progress_site_reference_unavailable")
    unique: dict[str, dict] = {}
    # 先按全部单号取最新版本，再选季度，避免已改归属的旧副本影响最大季度。
    for row in sorted(tickets, key=lambda item: (_text(item.get("last_modified_time")),
                                                _text(item.get("pmp_no"))), reverse=True):
        number = _text(row.get("pmt_no"))
        if not number:
            raise ValueError("PMT 单号缺失，无法可靠统计")
        unique.setdefault(number, row)
    duplicate = len(unique) != len(tickets)
    tickets = list(unique.values())
    # 实际标题如“PM Task for Q4, 2026”。季度标签是计划语义，优先于计划创建日期。
    titles: dict[str, set[tuple[int, int]]] = {}
    for row in tickets:
        plan = _text(row.get("pmp_no"))
        quarter = plan_quarter(_text(row.get("title")))
        if plan and quarter:
            titles.setdefault(plan, set()).add(quarter)
    if any(len(values) > 1 for values in titles.values()):
        raise ValueError("同一计划的季度标签冲突，无法可靠统计")
    quarters = {plan: next(iter(titles[plan])) if plan in titles else plan_quarter(plan)
                for plan in {_text(row.get("pmp_no")) for row in tickets}}
    valid_quarters = [quarter for quarter in quarters.values() if quarter]
    if any(quarter is None for quarter in quarters.values()):
        out["meta"]["warnings"].append("site_progress_unclassified_plan")
    if not valid_quarters:
        return out
    latest = max(valid_quarters)
    year, quarter = latest
    start = date(year, (quarter - 1) * 3 + 1, 1)
    end = date(year + 1, 1, 1) if quarter == 4 else date(year, quarter * 3 + 1, 1)
    plans = sorted(plan for plan, value in quarters.items() if value == latest)
    out["meta"].update(quarter=f"{year}Q{quarter}", quarter_start=start.isoformat(),
                       quarter_end_exclusive=end.isoformat(), plans=plans)

    # 按 ID 关联，禁止用非唯一站点名称联表放大计数；冲突归属留作未匹配。
    county_index: dict[str, set[str]] = {}
    for row in sites:
        site_id, county = _text(row.get("site_id")), _text(row.get("province_county"))
        if site_id and county:
            county_index.setdefault(site_id, set()).add(county)
    for row in tickets:
        if quarters.get(_text(row.get("pmp_no"))) != latest:
            continue
        number = _text(row.get("pmt_no"))
        site_id = _text(row.get("asset_id"))
        counties = county_index.get(site_id, set())
        county = next(iter(counties)) if len(counties) == 1 else None
        closed = _text(row.get("status")).upper() == cal.CLOSED_STATUS.upper()
        completed_at = _completion_time(row) if closed else None
        completed_day = _date(completed_at)
        out["tickets"].append({
            "pmt_no": number, "pmp_no": _text(row.get("pmp_no")),
            "site_id": site_id or None, "site_name": _text(row.get("site_name")) or None,
            "county": county, "status": _text(row.get("status")), "closed": closed,
            "completed_at": completed_at,
            "completed_week": _week(completed_day)["key"] if completed_day else None,
        })
    out["tickets"].sort(key=lambda row: (row["county"] or "", row["site_name"] or "", row["pmt_no"]))

    weeks = {}
    day = start
    while day < end:
        week = _week(day)
        weeks[week["key"]] = week
        day = date.fromisoformat(week["start"]) + timedelta(days=7)
    counties: dict[str | None, dict] = {}
    incomplete: set[str | None] = set()
    for ticket in out["tickets"]:
        county = ticket["county"]
        row = counties.setdefault(county, {"county": county, "planned": 0, "closed": 0,
                                          "progress": None, "weekly": {}})
        row["planned"] += 1
        row["closed"] += int(ticket["closed"])
        if ticket["closed"] and ticket["completed_week"] is None:
            incomplete.add(county)
            out["meta"]["closed_without_time"] += 1
        elif ticket["closed"]:
            week = _week(_date(ticket["completed_at"]))
            weeks[week["key"]] = week  # 跨季才关闭的单仍属原计划，不丢失后续完成周。
            key = week["key"]
            row["weekly"][key] = row["weekly"].get(key, 0) + 1
    out["weeks"] = sorted(weeks.values(), key=lambda week: week["start"])
    for county, row in counties.items():
        row["progress"] = _rate(row["closed"], row["planned"])
        # 部分闭单缺日期时，整县各周留空；不把已知子集冒充完整周完成数。
        row["weekly"] = {week["key"]: None if county in incomplete else row["weekly"].get(week["key"], 0)
                         for week in out["weeks"]}
    out["rows"] = sorted(counties.values(), key=lambda row: (row["county"] is None, row["county"] or ""))
    out["total"] = len(out["tickets"])
    planned = sum(row["planned"] for row in out["rows"])
    closed = sum(row["closed"] for row in out["rows"])
    # 表格置顶汇总行沿用同一批工单的周口径；任一 Closed 缺可核实时间时整周未知，
    # 不用已知子集冒充完整合计。全空周同样保留为有效 0，与县级行一致。
    weekly_totals: dict[str, int] = {}
    for ticket in out["tickets"]:
        week_key = ticket["completed_week"]
        if ticket["closed"] and week_key:
            weekly_totals[week_key] = weekly_totals.get(week_key, 0) + 1
    out["summary"] = {
        "planned": planned, "closed": closed, "progress": _rate(closed, planned),
        "weekly": {week["key"]: None if incomplete else weekly_totals.get(week["key"], 0)
                   for week in out["weeks"]},
    }
    out["meta"]["unmatched_sites"] = len({ticket["site_id"] or ticket["site_name"] or ticket["pmt_no"]
                                            for ticket in out["tickets"] if ticket["county"] is None})
    if incomplete:
        out["meta"]["warnings"].append("site_progress_completion_time_missing")
    if out["meta"]["unmatched_sites"]:
        out["meta"]["warnings"].append("site_progress_county_unmatched")
    if duplicate:
        out["meta"]["warnings"].append("site_progress_duplicate_ticket")
    return out


def _fetch(conn, sql: str, params=None) -> list[dict]:
    cur = conn.cursor()
    try:
        cur.execute(sql, params or [])
        columns = [column[0] for column in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]
    finally:
        cur.close()


def build_site_progress() -> dict:
    """仅查询本机主库；失败由路由显式返回错误，不回零值冒充成功。"""
    conn = get_raw_connection()
    try:
        tickets = _fetch(conn, f"""
            SELECT pmt_no, pmp_no, title, asset_id, site_name, status,
                   last_close_time, last_modified_time,
                   last_flm_leader_approve_time, flm_leader_approve_detail
            FROM {cal.TABLE} ORDER BY pmt_no LIMIT ?
        """, [_MAX_TICKETS + 1])
        if len(tickets) > _MAX_TICKETS:
            raise ValueError("PMT 数量超过安全读取上限，未返回不完整统计")
        available = True
        try:
            sites = _fetch(conn, "SELECT site_id, province_county FROM eflow_site")
        except Exception:  # noqa: BLE001 - 缺目录保留工单，明确未归属而不是丢行。
            logger.warning("[pm/site-progress] 站点县目录读取失败", exc_info=True)
            sites, available = [], False
        return aggregate_progress(tickets, sites, site_reference_available=available)
    finally:
        conn.close()
