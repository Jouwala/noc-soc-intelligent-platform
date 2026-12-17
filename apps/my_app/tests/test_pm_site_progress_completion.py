# -*- coding: utf-8 -*-
"""PM Site Progress 的审批动作关单时间核验。"""
import pytest

from test_pm_site_progress import local_db, site, svc, ticket


def approval(stamp="2026-12-2 17:25:00", result="Approve to Close", next_status="Closed"):
    return (f"Operation Step:FLM Leader Approve. Operation Result:{result}. "
            f"Operation Time:{stamp}. Operator:PRIVATE_OPERATOR. Operator Group:. "
            f"Next Status:{next_status}. Assign To:. Assignee Group:. Remark:")


def test_verified_terminal_approval_recovers_week_and_does_not_leak_history(svc, local_db):
    conn = local_db([ticket(status="Closed", last_flm_leader_approve_time="2026-12-02 17:25:00",
                            flm_leader_approve_detail=approval())], [site()])
    result = svc.build_site_progress()
    assert conn.closed
    assert result["tickets"][0]["completed_at"] == "2026-12-02 17:25:00"
    assert result["tickets"][0]["completed_week"] == "2026-W49"
    assert result["rows"][0]["weekly"]["2026-W49"] == 1
    assert sum(result["rows"][0]["weekly"].values()) == result["summary"]["closed"] == 1
    assert result["meta"]["closed_without_time"] == 0
    assert "PRIVATE_OPERATOR" not in repr(result)


@pytest.mark.parametrize("reverse", [False, True])
def test_rejected_then_approved_uses_latest_action_not_first_text(svc, reverse):
    actions = [approval("2026-12-2 15:25:32", "Reject to Reprocess", "Waiting for ReProcess"),
               approval("2026-12-14 16:04:01")]
    if reverse:
        actions.reverse()
    result = svc.aggregate_progress([ticket(
        status="Closed", last_flm_leader_approve_time="2026-12-14 16:04:01",
        flm_leader_approve_detail="\n".join(actions),
    )], [site()])
    assert result["tickets"][0]["completed_week"] == "2026-W51"
    assert result["rows"][0]["weekly"]["2026-W49"] == 0
    assert result["rows"][0]["weekly"]["2026-W51"] == 1


@pytest.mark.parametrize("changes", [
    {"flm_leader_approve_detail": None}, {"flm_leader_approve_detail": "invalid"},
    {"flm_leader_approve_detail": approval(result="Reject to Reprocess", next_status="Waiting for ReProcess")},
    {"flm_leader_approve_detail": approval(next_status="Waiting for ReProcess")},
    {"flm_leader_approve_detail": approval(stamp="invalid")},
    {"flm_leader_approve_detail": approval().replace("FLM Leader Approve", "Process")},
    {"flm_leader_approve_detail": approval() + "\n" + approval(result="Reject to Reprocess")},
    {"flm_leader_approve_detail": approval() + "\n" + approval("2026-12-03 12:00:00")},
    {"last_flm_leader_approve_time": "2026-12-01 17:25:00"},
    {"last_flm_leader_approve_time": None}, {"last_flm_leader_approve_time": "invalid"},
    {"status": "WaitFLMLeaderApprove"},
])
def test_unverified_or_nonterminal_approval_never_fabricates_completion(svc, changes):
    result = svc.aggregate_progress([ticket(
        status="Closed", last_flm_leader_approve_time="2026-12-02 17:25:00",
        flm_leader_approve_detail=approval(),
    ) | changes], [site()])
    assert result["tickets"][0]["completed_at"] is None
    assert result["tickets"][0]["completed_week"] is None


def test_explicit_close_timestamp_takes_precedence_over_verified_approval(svc):
    result = svc.aggregate_progress([ticket(
        status="Closed", last_close_time="2026-12-14 18:00:00",
        last_flm_leader_approve_time="2026-12-02 17:25:00", flm_leader_approve_detail=approval(),
    )], [site()])
    assert result["tickets"][0]["completed_week"] == "2026-W51"
