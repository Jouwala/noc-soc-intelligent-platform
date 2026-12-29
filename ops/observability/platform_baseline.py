#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台运行基线采集器（只读）。

用途：给「平台基础」工作线的可观测性建设做第一块地基。当前不改后端、
不改前端，只从现成的只读接口汇总四类运行信息：

  1. ``GET /api/health``
     —— 后端与数据库连通状态；
  2. ``GET /api/tasks``
     —— 任务总数、启停、运行中与新鲜度分布；
  3. ``GET /api/tasks/db_freshness_check/history?limit=1``
     —— 最新一轮「数据库数据新鲜度巡检」的汇总与滞后明细；
  4. ``GET /api/tasks/failures?days=N``
     —— 最近 N 天的失败聚类（只取错误分类前缀，不输出原始报错全文，
        避免把上游地址、账号等信息带进报告）。

输出 Markdown（默认）或 JSON（``--json``），适合直接贴进周报/基线文档。
脚本只发 GET，不触发任务、不写库、不读取任何凭据。

用法::

    python ops/observability/platform_baseline.py
    python ops/observability/platform_baseline.py --days 7 --json
    python ops/observability/platform_baseline.py --base-url http://127.0.0.1:7038
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone


def _fetch_json(base_url: str, path: str, timeout: float) -> dict:
    """只读 GET，按 UTF-8 解析 JSON。"""
    url = base_url.rstrip("/") + path
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def _error_class(line: str) -> str:
    """从错误首行提取可公开的分类标签。

    优先取英文分类前缀（如 EWS_DEFERRED）；其次接受不含 URL、路径、@
    等敏感形态的短中文错误（如 eFlow Punchlist 请求失败）；其余一律
    标未归类，避免把原始报错里的地址/账号带进报告。
    """
    text = (line or "").strip()
    m = re.match(r"\s*([A-Za-z][A-Za-z0-9_\-]{1,39})\s*[:：]", text)
    if m:
        return m.group(1)
    if text and len(text) <= 40 and not re.search(r"://|[@\\/()=:]|password|token|key=", text, re.I):
        return text
    return "未归类"


def collect(base_url: str, days: int, timeout: float, max_stale: int) -> dict:
    """采集基线数据；单个接口失败只降级该区块，不让整份报告失败。"""
    out: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "base_url": base_url,
    }
    try:
        out["health"] = _fetch_json(base_url, "/api/health", timeout)
    except Exception as exc:  # noqa: BLE001 —— 区块级降级，报告其余部分照常输出
        out["health"] = {"error": f"{type(exc).__name__}: {exc}"}

    try:
        tasks_payload = _fetch_json(base_url, "/api/tasks", timeout)
        tasks = tasks_payload.get("tasks") or []
        status_counts = Counter(str(t.get("freshness_status") or "unknown") for t in tasks)
        attention = []
        for t in tasks:
            if t.get("freshness_status") not in (
                "warning", "overdue", "unknown", "recovering", "queued"
            ):
                continue
            attention.append({
                "task_id": t.get("task_id"),
                "category": t.get("category"),
                "freshness_status": t.get("freshness_status"),
                "current_cron": t.get("current_cron"),
                "next_run": t.get("next_run"),
                "last_success_at": t.get("last_success_at"),
            })
        attention.sort(key=lambda x: (str(x["category"]), str(x["task_id"])))
        out["tasks"] = {
            "total": len(tasks),
            "enabled": sum(1 for t in tasks if t.get("enabled")),
            "disabled": sum(1 for t in tasks if not t.get("enabled")),
            "running": sum(1 for t in tasks if t.get("running")),
            "freshness": dict(sorted(status_counts.items())),
            "attention": attention,
            "categories": dict(sorted(Counter(str(t.get("category") or "") for t in tasks).items())),
        }
    except Exception as exc:  # noqa: BLE001 —— 区块级降级
        out["tasks"] = {"error": f"{type(exc).__name__}: {exc}"}

    try:
        hist_payload = _fetch_json(
            base_url, "/api/tasks/db_freshness_check/history?limit=1", timeout
        )
        hist = (hist_payload.get("history") or [None])[0]
        freshness: dict = {"available": False}
        if hist:
            result_json = hist.get("result_json")
            result = json.loads(result_json) if isinstance(result_json, str) else (result_json or {})
            stale = result.get("stale") or []
            freshness = {
                "available": True,
                "checked_at": hist.get("completed_at"),
                "success": hist.get("success"),
                "elapsed_seconds": hist.get("elapsed_seconds"),
                "fresh": result.get("fresh"),
                "checked_items": result.get("checked_items"),
                "stale_count": result.get("stale_count"),
                "db_reachable": result.get("db_reachable"),
                "db_total": result.get("db_total"),
                "task_health_ok": result.get("task_health_ok"),
                "task_health_issues": result.get("task_health_issues"),
                "stale_by_db": dict(Counter(str(s.get("db") or "") for s in stale)),
                "stale_items": [
                    {
                        "db": s.get("db"),
                        "table": s.get("table"),
                        "reason": str(s.get("reason") or "")[:200],
                    }
                    for s in stale[:max_stale]
                ],
                "stale_truncated": max(0, len(stale) - max_stale),
            }
        out["data_freshness"] = freshness
    except Exception as exc:  # noqa: BLE001 —— 区块级降级，报告其余部分照常输出
        out["data_freshness"] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        fail_payload = _fetch_json(
            base_url, f"/api/tasks/failures?days={days}&limit=200", timeout
        )
        clusters = []
        for c in (fail_payload.get("clusters") or [])[:10]:
            clusters.append({
                "count": c.get("count"),
                "status": c.get("status"),
                "error_class": _error_class(str(c.get("error_first_line") or "")),
                "tasks": sorted((c.get("tasks") or {}).keys()),
                "last_seen": c.get("last_seen"),
            })
        out["failures"] = {
            "days": fail_payload.get("days", days),
            "total_failures": fail_payload.get("total_failures"),
            "capped_at_limit": fail_payload.get("total_failures") == 200,
            "cluster_count": len(fail_payload.get("clusters") or []),
            "top": clusters,
        }
    except Exception as exc:  # noqa: BLE001
        out["failures"] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    return out


def _md(value: object) -> str:
    """Markdown 表格单元格转义：去换行、转义竖线、空值显示 —。"""
    if value in (None, ""):
        return "—"
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(data: dict) -> str:
    """把采集结果渲染成可直接贴进文档的 Markdown。"""
    out: list[str] = []
    out.append("# 平台运行基线快照")
    out.append("")
    out.append(f"- 采样时间（UTC）：{data.get('generated_at')}")
    out.append(f"- 数据入口：{data.get('base_url')}")
    out.append("")

    health = data.get("health") or {}
    out.append("## 1. 健康检查")
    out.append("")
    out.append("| 项 | 值 |")
    out.append("| --- | --- |")
    for key in ("status", "db_mode", "database", "db_exists"):
        out.append(f"| {key} | {_md(health.get(key))} |")
    if health.get("error"):
        out.append("")
        out.append(f"暂不可用：{_md(health.get('error'))}")
    out.append("")

    tasks = data.get("tasks") or {}
    out.append("## 2. 任务执行概况")
    out.append("")
    if tasks.get("error"):
        out.append(f"暂不可用：{_md(tasks.get('error'))}")
        out.append("")
    else:
        out.append("| 指标 | 数量 |")
        out.append("| --- | --- |")
        out.append(f"| 已注册任务 | {_md(tasks.get('total'))} |")
        out.append(f"| 已启用 | {_md(tasks.get('enabled'))} |")
        out.append(f"| 已停用 | {_md(tasks.get('disabled'))} |")
        out.append(f"| 运行中 | {_md(tasks.get('running'))} |")
        out.append("")
        out.append("### 2.1 任务新鲜度状态分布")
        out.append("")
        out.append("| 状态 | 数量 |")
        out.append("| --- | --- |")
        for key, val in (tasks.get("freshness") or {}).items():
            out.append(f"| {_md(key)} | {_md(val)} |")
        out.append("")
        attention = tasks.get("attention") or []
        out.append(f"### 2.2 需要关注的任务（warning / overdue / unknown 等，共 {len(attention)} 个）")
        out.append("")
        if attention:
            out.append("| task_id | 分类 | 状态 | cron | 最近成功（UTC） |")
            out.append("| --- | --- | --- | --- | --- |")
            for t in attention:
                out.append(
                    "| {task_id} | {category} | {status} | {cron} | {last} |".format(
                        task_id=_md(t.get("task_id")),
                        category=_md(t.get("category")),
                        status=_md(t.get("freshness_status")),
                        cron=_md(t.get("current_cron")),
                        last=_md(t.get("last_success_at")),
                    )
                )
        else:
            out.append("无。")
        out.append("")

    fr = data.get("data_freshness") or {}
    out.append("## 3. 数据新鲜度巡检")
    out.append("")
    if not fr.get("available"):
        out.append(f"暂不可用：{_md(fr.get('error'))}")
        out.append("")
    else:
        out.append("| 项 | 值 |")
        out.append("| --- | --- |")
        for label, key in (
            ("巡检完成时间", "checked_at"),
            ("巡检执行成功", "success"),
            ("耗时（秒）", "elapsed_seconds"),
            ("数据全部新鲜", "fresh"),
            ("检查项数", "checked_items"),
            ("滞后/异常项数", "stale_count"),
            ("可达数据库", "db_reachable"),
            ("数据库总数", "db_total"),
            ("任务健康检查可用", "task_health_ok"),
            ("任务执行健康问题数", "task_health_issues"),
        ):
            out.append(f"| {label} | {_md(fr.get(key))} |")
        out.append("")
        out.append("### 3.1 滞后/异常项按库汇总")
        out.append("")
        out.append("| 库 / 域 | 项数 |")
        out.append("| --- | --- |")
        for key, val in (fr.get("stale_by_db") or {}).items():
            out.append(f"| {_md(key)} | {_md(val)} |")
        out.append("")
        items = fr.get("stale_items") or []
        out.append(f"### 3.2 滞后/异常明细（展示 {len(items)} 条）")
        out.append("")
        if items:
            out.append("| 库 / 域 | 表 | 原因 |")
            out.append("| --- | --- | --- |")
            for s in items:
                out.append(f"| {_md(s.get('db'))} | {_md(s.get('table'))} | {_md(s.get('reason'))} |")
        else:
            out.append("无。")
        if fr.get("stale_truncated"):
            out.append("")
            out.append(f"另有 {fr.get('stale_truncated')} 条未展示。")
        out.append("")

    failures = data.get("failures") or {}
    out.append(f"## 4. 近 {_md(failures.get('days'))} 天失败聚类（Top {len(failures.get('top') or [])}）")
    out.append("")
    if failures.get("available") is False:
        out.append(f"暂不可用：{_md(failures.get('error'))}")
        out.append("")
    else:
        suffix = "（达到接口上限 200，实际可能更多）" if failures.get("capped_at_limit") else ""
        out.append(
            f"- 失败记录：{_md(failures.get('total_failures'))} 条{suffix}，"
            f"聚类：{_md(failures.get('cluster_count'))} 个"
        )
        out.append("")
        top = failures.get("top") or []
        if top:
            out.append("| 次数 | 状态 | 错误分类 | 涉及任务 | 最近发生（UTC） |")
            out.append("| --- | --- | --- | --- | --- |")
            for c in top:
                out.append(
                    f"| {_md(c.get('count'))} | {_md(c.get('status'))} | "
                    f"{_md(c.get('error_class'))} | {_md(', '.join(c.get('tasks') or []))} | "
                    f"{_md(c.get('last_seen'))} |"
                )
        else:
            out.append("无。")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="平台运行基线采集器（只读）")
    parser.add_argument("--base-url", default="http://127.0.0.1:7038", help="my_app 后端地址")
    parser.add_argument("--days", type=int, default=7, help="失败聚类回看天数")
    parser.add_argument("--timeout", type=float, default=90.0, help="单次 HTTP 超时（秒）")
    parser.add_argument("--max-stale", type=int, default=80, help="最多展示多少条滞后明细")
    parser.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    data = collect(args.base_url, args.days, args.timeout, args.max_stale)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(data), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
