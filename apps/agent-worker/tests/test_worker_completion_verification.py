"""Worker 完成判定收紧（#333）：退出码 0 ≠ 完成。

覆盖：
- `verify_delivery` 纯判定：无新提交 → no-commit；要求 PR 但无 PR → no-pr；
  有提交 + PR → 通过；不要求 PR 时只校验提交。
- `find_open_or_merged_pr`：open 算、已合并算、closed 未合并不算。
- 端到端（`handle_task`）：退出码 0 但无提交 → blocked-no-commit 而非
  completed（#329 复现）；有提交无 PR → blocked-no-pr；有提交 + PR →
  completed；已合并的 PR 同样算数。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import gi, make_worker, tl, wk

BODY_SCOPE_ONLY = "## 目标\n写结果。\n## 改动文件\n- `result.txt`\n"
BODY_OK = (
    "## 目标\n写结果。\n## 改动文件\n- `result.txt`\n## 执行命令\n```\necho hi\n```\n"
)


def _issue(transport, number: int = 70, body: str = BODY_OK, agent: str = "muse-2"):
    return transport.create_issue(
        number, f"任务 {number}", body, labels=(f"agent:{agent}", "state:todo")
    )


def _lifecycle():
    return tl.TaskLifecycle(None, None, None, log=lambda *args: None)


def _active(base: str | None):
    return tl.ActiveTask(issue=70, task_id="issue-70", slug="task-70", base_commit_sha=base)


# ---------------------------------------------------------------------------
# verify_delivery 纯判定
# ---------------------------------------------------------------------------


def test_verify_no_commit_when_head_unchanged():
    verdict = _lifecycle().verify_delivery(
        _active("abc123"), head_after="abc123", pr=None, requires_pr=False
    )
    assert verdict.passed is False
    assert verdict.code == "no-commit"
    assert "没有新提交" in verdict.message


def test_verify_no_commit_when_head_missing():
    verdict = _lifecycle().verify_delivery(
        _active("abc123"), head_after=None, pr=None, requires_pr=False
    )
    assert verdict.passed is False
    assert verdict.code == "no-commit"


def test_verify_no_pr_when_required():
    verdict = _lifecycle().verify_delivery(
        _active("abc123"), head_after="def456", pr=None, requires_pr=True
    )
    assert verdict.passed is False
    assert verdict.code == "no-pr"
    assert "PR" in verdict.message


def test_verify_passes_with_new_commit_and_pr():
    verdict = _lifecycle().verify_delivery(
        _active("abc123"), head_after="def456", pr={"number": 101}, requires_pr=True
    )
    assert verdict.passed is True


def test_verify_passes_without_pr_when_not_required():
    verdict = _lifecycle().verify_delivery(
        _active("abc123"), head_after="def456", pr=None, requires_pr=False
    )
    assert verdict.passed is True


def test_verify_first_commit_passes_when_no_base():
    # 空仓库首个提交：执行前没有 HEAD（base 为 None），执行后有了 → 是新提交。
    verdict = _lifecycle().verify_delivery(
        _active(None), head_after="def456", pr=None, requires_pr=False
    )
    assert verdict.passed is True


# ---------------------------------------------------------------------------
# find_open_or_merged_pr（适配器层）
# ---------------------------------------------------------------------------


def test_find_pr_open_counts(transport, clock):
    transport.create_pull_request(101, "agent/task-70", state="open")
    adapter = gi.GitHubIssueAdapter(transport, "muse-2", clock=clock)
    pr = adapter.find_open_or_merged_pr("agent/task-70")
    assert pr is not None and pr["number"] == 101


def test_find_pr_merged_counts(transport, clock):
    transport.create_pull_request(
        102, "agent/task-70", state="closed", merged_at="2026-11-30T00:00:00Z"
    )
    adapter = gi.GitHubIssueAdapter(transport, "muse-2", clock=clock)
    pr = adapter.find_open_or_merged_pr("agent/task-70")
    assert pr is not None and pr["number"] == 102


def test_find_pr_closed_unmerged_does_not_count(transport, clock):
    transport.create_pull_request(103, "agent/task-70", state="closed")
    adapter = gi.GitHubIssueAdapter(transport, "muse-2", clock=clock)
    assert adapter.find_open_or_merged_pr("agent/task-70") is None


def test_find_pr_other_branch_does_not_count(transport, clock):
    transport.create_pull_request(104, "agent/task-999", state="open")
    adapter = gi.GitHubIssueAdapter(transport, "muse-2", clock=clock)
    assert adapter.find_open_or_merged_pr("agent/task-70") is None


# ---------------------------------------------------------------------------
# 端到端：handle_task
# ---------------------------------------------------------------------------


def _agent_command() -> tuple:
    """走 agent 模板的执行命令：往 result.txt 写一行（跨平台，用当前解释器）。"""
    return (
        sys.executable,
        "-c",
        "import pathlib; pathlib.Path('result.txt').write_text('ok\\n')",
    )


def _runner_noop(_path: Path) -> int:
    """#329 复现：退出码 0，但什么都没改、没提交。"""
    return 0


def test_exit_zero_without_commit_is_blocked_not_completed(
    transport, clock, git_repo, scheduler, mirror
):
    issue = _issue(transport, body=BODY_OK)
    worker = make_worker(transport, git_repo, clock, scheduler, mirror, runner=_runner_noop)
    assert worker.handle_task(issue) == "blocked-no-commit"

    task = scheduler.tasks["issue-70"]
    assert task["state"] in ("blocked", "retryable")
    assert task["error_code"] == "no-commit"
    assert "没有新提交" in task["error_message"]
    assert scheduler.completions == []  # 绝不能调 complete()
    assert scheduler.leases.get("issue-70") is None
    assert worker.active is None


def test_agent_task_with_commit_but_no_pr_is_blocked(
    transport, clock, git_repo, scheduler, mirror
):
    issue = _issue(transport, body=BODY_SCOPE_ONLY)  # 无显式命令 → 走 agent 模板
    worker = make_worker(
        transport, git_repo, clock, scheduler, mirror, agent_command=_agent_command()
    )
    assert worker.handle_task(issue) == "blocked-no-pr"

    task = scheduler.tasks["issue-70"]
    assert task["state"] in ("blocked", "retryable")
    assert task["error_code"] == "no-pr"
    assert scheduler.completions == []


def test_agent_task_with_commit_and_open_pr_completes(
    transport, clock, git_repo, scheduler, mirror
):
    transport.create_pull_request(101, "agent/task-70", state="open")
    issue = _issue(transport, body=BODY_SCOPE_ONLY)
    worker = make_worker(
        transport, git_repo, clock, scheduler, mirror, agent_command=_agent_command()
    )
    assert worker.handle_task(issue) == "completed"

    snap = scheduler.get_task("issue-70")
    assert snap.state == "completed"
    assert len(scheduler.completions) == 1
    assert "PR #101" in scheduler.completions[0]["summary"]
    assert "提交" in scheduler.completions[0]["summary"]


def test_agent_task_with_merged_pr_completes(
    transport, clock, git_repo, scheduler, mirror
):
    transport.create_pull_request(
        102, "agent/task-70", state="closed", merged_at="2026-11-30T00:00:00Z"
    )
    issue = _issue(transport, body=BODY_SCOPE_ONLY)
    worker = make_worker(
        transport, git_repo, clock, scheduler, mirror, agent_command=_agent_command()
    )
    assert worker.handle_task(issue) == "completed"
    assert scheduler.get_task("issue-70").state == "completed"


def test_agent_task_with_closed_unmerged_pr_is_blocked(
    transport, clock, git_repo, scheduler, mirror
):
    transport.create_pull_request(103, "agent/task-70", state="closed")
    issue = _issue(transport, body=BODY_SCOPE_ONLY)
    worker = make_worker(
        transport, git_repo, clock, scheduler, mirror, agent_command=_agent_command()
    )
    assert worker.handle_task(issue) == "blocked-no-pr"
    assert scheduler.completions == []
