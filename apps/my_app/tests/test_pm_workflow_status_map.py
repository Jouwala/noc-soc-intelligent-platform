# -*- coding: utf-8 -*-
"""PMT 里程碑的 status 词表守卫（2026-12-19 新增）。

2026-12-18 eFlow 每日全量同步之后，`eflow_pm.status` 从 `Wait Accept` 等旧词
切换为 `Waiting for Accept` 等新词。`_STATUS_TO_MILESTONE` 只认旧词时
`_current_milestone()` 全部落空，所有里程碑 waiting 静默为 0；v3 门户
PMT 卡（`pmt_wait`）因此从 94 掉到 0。这里锁住当前导出词表到里程碑的映射
以及按映射算出的 waiting —— 上游再改状态词时先失败，而不是静默出 0。
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.pm import pm_workflow_service as w  # noqa: E402


def _row(status: str, pmt_no: str) -> dict:
    """只带状态的最小行 —— 没有进入时间时 waiting 仍按状态计数（见 _milestones）。"""
    return {
        "pmt_no": pmt_no,
        "status": status,
        "status_key": status.strip().upper(),
        "site_name": "",
        "overdue": "",
        "times": {key: None for key, *_ in w._MILESTONE_DEFS},
        "leave_hint": {},
    }


def test_current_eflow_statuses_map_to_expected_milestones():
    assert w._current_milestone("WAITING FOR ACCEPT") == "scheduled"
    assert w._current_milestone("WAITING FOR PROCESS") == "accepted"
    assert w._current_milestone("WAITING FOR PM MANAGER APPROVE") == "processed"
    assert w._current_milestone("WAITING FOR FLM LEADER APPROVE") == "pm_approved"
    # Transfer 不是流程节点；Closed 是终态；两者都不应滞留
    assert w._current_milestone("TRANSFER") == ""
    assert w._current_milestone("CLOSED") == ""


def test_legacy_eflow_statuses_still_map():
    """历史库 / 未全量同步的库还有 `Wait ...` 旧词，不能让它们重新变成 0。"""
    assert w._current_milestone("WAIT ACCEPT") == "scheduled"
    assert w._current_milestone("WAIT PROCESS") == "accepted"
    assert w._current_milestone("WAIT PM MANAGER APPROVE") == "processed"
    assert w._current_milestone("WAIT FLM LEADER APPROVE") == "pm_approved"


def test_milestone_waiting_counts_use_current_eflow_labels():
    """门户 PMT 卡走 `pm_approved` → 当前应等于 `Waiting for FLM Leader Approve` 的张数。"""
    rows = [
        *[_row("Waiting for Accept", f"ACCEPT-{i}") for i in range(3)],
        *[_row("Waiting for Process", f"PROCESS-{i}") for i in range(2)],
        *[_row("Waiting for PM Manager Approve", "PM-0")],
        *[_row("Waiting for FLM Leader Approve", f"FLM-{i}") for i in range(14)],
        _row("Transfer", "TRANSFER-0"),
        _row("Closed", "CLOSED-0"),
    ]
    milestones, warnings = w._milestones(rows, datetime(2026, 12, 19, 12, 0, 0))
    waiting = {item["key"]: item["waiting"] for item in milestones}

    assert waiting == {
        "created": 0,
        "scheduled": 3,
        "accepted": 2,
        "processed": 1,
        "pm_approved": 14,
        "flm_approved": 0,
        "closed": 0,
    }
    assert warnings == []


def test_unmapped_reprocess_stays_visible_as_warning():
    """`Waiting for ReProcess` 归到哪个里程碑尚未确认：必须告警，不能静默漏数。"""
    milestones, warnings = w._milestones(
        [_row("Waiting for ReProcess", "REPROCESS-0")], datetime(2026, 12, 19, 12, 0, 0))

    assert sum(item["waiting"] for item in milestones) == 0
    assert any("不在已知流程内" in message for message in warnings)
