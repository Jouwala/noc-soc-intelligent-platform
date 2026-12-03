"""github_issue.py 协议消息头解析测试（#351）。

背景：`dispatch/protocol.py` 的 `build_agent_header()` 自 2026-11-14 起
在 TASK_ASSIGNED 评论头末尾追加 `dispatch_id` 字段，但
`adapters/github_issue.py` 的 `_HEADER_RE` 不认识它——`at` 分组贪婪地
把 `, dispatch_id: ...` 一起吞掉，`parse_iso` 抛 ValueError，
`list_claimable()` → `lease_of()` 未捕获，整个 Worker 进程退出
（EXIT_CODE=1）。2026-12-02 在 #346 上实测复现。
"""

from __future__ import annotations

from datetime import datetime, timezone

from adapters.github_issue import (
    GitHubIssueAdapter,
    InMemoryGitHubTransport,
    parse_header,
)
from dispatch.protocol import build_agent_header

DISPATCH_ID = "issue-346-089be27ad3ea-5b0997ea41"
AT_TEXT = "2026-12-02T15:18:31Z"
AT = datetime(2026, 12, 2, 15, 18, 31, tzinfo=timezone.utc)

# #351 复现：#346 收到的那条真实 TASK_ASSIGNED 评论头（逐字抄录）。
HEADER_WITH_DISPATCH_ID = (
    "<!-- agent-msg: TASK_ASSIGNED, task: #346, from: github-actions, "
    f"to: msnoc1-claude, at: {AT_TEXT}, dispatch_id: {DISPATCH_ID} -->"
)
HEADER_OLD_FORMAT = (
    "<!-- agent-msg: TASK_ASSIGNED, task: #346, from: github-actions, "
    f"to: msnoc1-claude, at: {AT_TEXT} -->"
)


def test_parse_header_with_dispatch_id_does_not_raise():
    """带 dispatch_id 的头必须解析出正确的 at 时间，不抛异常。"""
    header = parse_header(HEADER_WITH_DISPATCH_ID)
    assert header is not None
    assert header["type"] == "TASK_ASSIGNED"
    assert header["task"] == 346
    assert header["from"] == "github-actions"
    assert header["to"] == "msnoc1-claude"
    assert header["at"] == AT
    assert header["dispatch_id"] == DISPATCH_ID


def test_parse_header_matches_real_sender_output():
    """发送侧与解析侧一致：build_agent_header 产出的头能被解析。"""
    sent = build_agent_header(
        "TASK_ASSIGNED",
        task=346,
        sender="github-actions",
        to="msnoc1-claude",
        at=AT_TEXT,
        dispatch_id=DISPATCH_ID,
    )
    assert sent == HEADER_WITH_DISPATCH_ID
    header = parse_header(sent)
    assert header is not None
    assert header["at"] == AT
    assert header["dispatch_id"] == DISPATCH_ID


def test_parse_header_old_format_unchanged():
    """不带 dispatch_id 的旧格式头解析行为不受影响（回归）。"""
    header = parse_header(HEADER_OLD_FORMAT)
    assert header is not None
    assert header["type"] == "TASK_ASSIGNED"
    assert header["task"] == 346
    assert header["at"] == AT
    assert header["dispatch_id"] is None


def test_parse_header_no_header_returns_none():
    assert parse_header("只是普通评论文本，没有机器可读头") is None
    assert parse_header("") is None
    assert parse_header(None) is None


def _adapter_with_dispatched_issue() -> GitHubIssueAdapter:
    """复现 #346 场景：待认领 Issue 的评论里有一条带 dispatch_id 的分派头。"""
    transport = InMemoryGitHubTransport()
    transport.create_issue(
        346, "t", labels=("agent:msnoc1-claude", "state:todo")
    )
    transport.add_comment(346, HEADER_WITH_DISPATCH_ID, author="github-actions")
    return GitHubIssueAdapter(transport, agent_id="msnoc1-claude")


def test_list_claimable_with_dispatch_id_header_does_not_crash():
    """评论历史含带 dispatch_id 的分派头时，list_claimable 不崩溃。"""
    adapter = _adapter_with_dispatched_issue()
    claimable = adapter.list_claimable()
    assert [issue.number for issue in claimable] == [346]


def test_claim_after_dispatch_id_header():
    """分派头之后仍能正常认领（#346 当时卡住的步骤）。"""
    adapter = _adapter_with_dispatched_issue()
    lease = adapter.claim(346)
    assert lease.holder == "msnoc1-claude"
    assert adapter.lease_of(346) is not None
    assert adapter.lease_of(346).holder == "msnoc1-claude"
