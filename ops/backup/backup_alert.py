#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把备份失败/降级状态送到已有的内部微信推送通道。

由 ``daily_backup.ps1`` 在写完 ``state\\last-backup.json`` 后调用。
只处理 ``failed`` / ``degraded``；``success`` 不推送。推送失败不改变备份状态，
也不改变备份退出码，避免“告警通道故障”掩盖真正的备份结果。

复用 ``ops/agent-nudge/status_probe.py`` 的 ``push_wechat`` 与已有凭据读取逻辑，
不新增收件人、不在命令行/日志中打印凭据。--dry-run 只打印告警内容，不访问网络。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
ALERT_STATUSES = {"failed", "degraded"}
MAX_ERROR_CHARS = 500


def _clean(value: Any, limit: int = 160) -> str:
    """压成单行并截断，避免日志/告警里出现多行或超长错误。"""
    text = " ".join(str(value or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def build_alert(state: dict) -> tuple[str, str] | None:
    """根据备份状态生成 (title, body)；正常状态返回 None。"""
    status = _clean(state.get("status"), 32).lower()
    if status not in ALERT_STATUSES:
        return None
    backup_id = _clean(state.get("backup_id"), 64) or "unknown"
    if status == "failed":
        title = "【OLBR】数据备份失败"
    else:
        title = "【OLBR】数据备份降级"
    error = _clean(state.get("error"), MAX_ERROR_CHARS) or "（未提供错误摘要）"
    lines = [
        f"备份集：{backup_id}",
        f"状态：{status}（published={bool(state.get('published'))}）",
        f"开始：{_clean(state.get('started_utc'), 40)}",
        f"结束：{_clean(state.get('finished_utc'), 40)}",
        f"用时：{_clean(state.get('duration_seconds'), 20)}s",
        f"错误：{error}",
    ]
    if status == "failed":
        lines.append("旧备份未清理；请检查备份任务与备份目录日志，修复后手动补跑。")
    else:
        lines.append("新备份集已完整发布，但保留清理失败；请检查磁盘空间与目录权限。")
    return title, "\n".join(lines)


def _default_sender() -> Callable[[str, str], dict]:
    """延迟导入已有推送实现，避免 --dry-run/单元测试触发无关模块。"""
    sys.path.insert(0, str(REPO_ROOT / "ops" / "agent-nudge"))
    from status_probe import push_wechat  # type: ignore[import-not-found]

    return push_wechat


def notify_backup(
    state: dict,
    *,
    sender: Callable[[str, str], dict] | None = None,
    dry_run: bool = False,
) -> dict:
    """执行告警；返回不含凭据的结果。"""
    alert = build_alert(state)
    if alert is None:
        return {"sent": False, "skipped": True, "reason": "状态无需告警", "status": state.get("status")}
    title, body = alert
    if dry_run:
        return {"sent": False, "dry_run": True, "title": title, "body": body}
    send = sender or _default_sender()
    try:
        result = send(title, body) or {}
    except Exception as exc:  # noqa: BLE001 - 告警失败不能反过来打断状态落盘
        return {"sent": False, "backend": "unknown", "error": f"{type(exc).__name__}: {exc}"[:200]}
    return {
        "sent": bool(result.get("success")),
        "backend": result.get("backend", ""),
        "error": str(result.get("error") or "")[:200],
        "title": title,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="备份失败/降级告警（复用已有微信推送通道）")
    parser.add_argument("--state-file", required=True, help="last-backup.json 路径")
    parser.add_argument("--dry-run", action="store_true", help="只输出告警内容，不发送")
    args = parser.parse_args(argv)
    path = Path(args.state_file)
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(state, dict):
            raise ValueError("state 必须是 JSON 对象")
    except (OSError, ValueError) as exc:
        # CLI 输出保持 ASCII（JSON 转义），避免 01:30 计划任务在 Windows 代码页下
        # 因中文标题/正文触发 UnicodeEncodeError；实际推送内容仍是原文。
        print(json.dumps({"sent": False, "error": f"读取状态失败: {type(exc).__name__}"}, ensure_ascii=True))
        return 2
    result = notify_backup(state, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=True))
    if args.dry_run or result.get("skipped"):
        return 0
    return 0 if result.get("sent") else 2


if __name__ == "__main__":
    raise SystemExit(main())
