"""review_rework：审核结论 → 返工工单 / 阻断单 / passed 自动关闭（零网络 fake）。"""

from __future__ import annotations

import pytest

from dispatch.review_gate import format_review_marker
from dispatch.review_rework import (
    build_ticket,
    extract_author,
    normalize_agent_name,
    parse_rework_markers,
    run_rework,
)

SHA = "a" * 40
OLD_SHA = "b" * 40
BUILDERS = ("agent:muse-1", "agent:muse-3", "agent:muse-4", "agent:muse-5")
REPO = "Jouwala/noc-soc-intelligent-platform"


class FakeClient:
    def __init__(self, pr: dict, comments: list[str] | None = None) -> None:
        self.pr = pr
        self.comments = [{"body": b} for b in (comments or [])]
        self.next_issue = 900
        self.issues: dict[int, dict] = {}
        self.requests: list[tuple[str, str]] = []

    def list_issue_comments(self, repo: str, number: int) -> list[dict]:
        return list(self.comments) if number == self.pr["number"] else []

    def request(self, method: str, path: str, payload: dict | None = None):
        self.requests.append((method, path))
        if method == "GET" and path.endswith(f"/pulls/{self.pr['number']}"):
            return self.pr
        if method == "GET" and "/issues/" in path and path.endswith("/comments"):
            return []
        if method == "POST" and path.endswith("/issues"):
            self.next_issue += 1
            issue = {
                "number": self.next_issue,
                "state": "open",
                "title": payload["title"],
                "body": payload["body"],
                "labels": [{"name": x} for x in payload.get("labels", [])],
            }
            self.issues[self.next_issue] = issue
            return issue
        if method == "POST" and "/comments" in path:
            body = payload["body"]
            if path.endswith(f"/issues/{self.pr['number']}/comments"):
                self.comments.append({"body": body})
            return {"id": len(self.comments)}
        if method == "GET" and "/issues/" in path:
            issue_no = int(path.rsplit("/", 1)[1])
            return self.issues[issue_no]
        if method == "PATCH" and "/issues/" in path:
            issue_no = int(path.rsplit("/", 1)[1])
            self.issues[issue_no]["state"] = payload["state"]
            return self.issues[issue_no]
        raise AssertionError(f"unexpected request {method} {path}")


def _pr(**overrides) -> dict:
    pr = {
        "number": 77,
        "state": "open",
        "title": "修复登录页",
        "body": "## 说明\n\n执行者标识：Agent: lead\n",
        "head": {"sha": SHA, "ref": "agent/lead-login-fix"},
        "labels": [],
    }
    pr.update(overrides)
    return pr


def _marker(pr: int = 77, sha: str = SHA, verdict: str = "changes-requested") -> str:
    return format_review_marker(pr, sha, "muse-2", verdict)


def _labels(issue: dict) -> list[str]:
    return [x["name"] for x in issue["labels"]]


def test_non_marker_and_inline_marker_are_ignored() -> None:
    client = FakeClient(_pr())
    assert run_rework(client, repo=REPO, pr_number=77, comment_body="普通评论", comment_url="", builders=BUILDERS)["action"] == "skip"
    inline = f"示例：`{_marker()}` 不算"
    assert run_rework(client, repo=REPO, pr_number=77, comment_body=inline, comment_url="", builders=BUILDERS)["action"] == "skip"
    assert not client.issues


def test_stale_head_or_other_pr_marker_is_ignored() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(sha=OLD_SHA), comment_url="", builders=BUILDERS)
    assert res["action"] == "skip" and "旧 head" in res["reason"]
    res2 = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(pr=78), comment_url="", builders=BUILDERS)
    assert res2["action"] == "skip"
    assert not client.issues


def test_changes_requested_creates_rework_issue_for_lead_default_muse1() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="https://x/comment/1", builders=BUILDERS)
    assert res["action"] == "created" and res["verdict"] == "changes-requested"
    assert res["issue"] == 901 and res["label"] == "agent:muse-1" and res["defaulted"] is True
    issue = client.issues[901]
    assert _labels(issue) == ["state:todo", "agent:muse-1"]
    assert "审核返工" in issue["title"]
    assert "`agent/lead-login-fix`" in issue["body"]
    assert "https://x/comment/1" in issue["body"]
    assert "默认回派" in issue["body"]
    assert "review-rework-opened: pr-77 sha-" in client.comments[-1]["body"]


def test_changes_requested_dispatches_to_builder_author() -> None:
    pr = _pr(body="执行者标识：Agent: Muse 3\n", labels=[{"name": "agent:muse-3"}])
    client = FakeClient(pr)
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["issue"] == 901 and res["label"] == "agent:muse-3" and res["defaulted"] is False
    assert _labels(client.issues[901]) == ["state:todo", "agent:muse-3"]


def test_muse2_author_is_never_assigned_on_changes_requested() -> None:
    pr = _pr(body="执行者标识：Agent: Muse 2\n")
    client = FakeClient(pr)
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["label"] == "agent:muse-1" and res["defaulted"] is True
    assert "agent:muse-2" not in _labels(client.issues[901])


def test_same_head_verdict_is_idempotent() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "skip" and "幂等" in res["reason"]
    assert len(client.issues) == 1


def test_blocked_creates_event_ticket_without_agent_assignment() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(verdict="blocked"), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["verdict"] == "blocked" and res["issue"] == 901
    issue = client.issues[901]
    assert _labels(issue) == ["state:blocked"]  # 无 state:todo、无 agent 标签 → 不自动派单/不自动通过
    assert "不得自动通过、不得自动合入" in issue["body"]
    assert "审核阻断" in issue["title"]


def test_passed_closes_open_rework_issue_and_is_idempotent() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert client.issues[901]["state"] == "open"
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res["action"] == "closed" and res["closed"] == [901]
    assert client.issues[901]["state"] == "closed"
    res2 = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res2["action"] == "noop-passed" and res2["closed"] == []


def test_new_head_changes_requested_supersedes_old_ticket() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(), comment_url="", builders=BUILDERS)
    new_sha = "c" * 40
    client.pr["head"]["sha"] = new_sha
    res = run_rework(client, repo=REPO, pr_number=77, comment_body=_marker(sha=new_sha), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["issue"] == 902 and res["superseded"] == [901]
    assert client.issues[901]["state"] == "closed"
    assert client.issues[902]["state"] == "open"


def test_extract_author_and_normalize() -> None:
    assert normalize_agent_name("Agent: lead") == "lead"
    assert normalize_agent_name("Muse 3（前端）") == "muse-3"
    assert extract_author(_pr(body="执行者标识：`Agent: Muse 4`")) == "muse-4"
    assert extract_author(_pr(body="", labels=[{"name": "agent:muse-5"}])) == "muse-5"
    assert extract_author(_pr(body="", labels=[], head={"sha": SHA, "ref": "agent/muse-3-task-1-x"})) == "muse-3"


def test_parse_rework_markers_requires_full_exclusive_line() -> None:
    good = "<!-- review-rework-opened: pr-77 sha-" + SHA + " verdict-changes-requested issue-901 -->"
    assert parse_rework_markers([good])[0]["issue"] == 901
    assert parse_rework_markers(["说明 " + good]) == []
