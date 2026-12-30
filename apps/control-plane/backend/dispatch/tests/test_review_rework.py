"""review_rework：审核结论 → 返工工单 / 阻断单 / passed 自动关闭（零网络 fake）。"""

from __future__ import annotations

import pytest

from dispatch.review_gate import format_review_marker
from dispatch.review_rework import (
    GitHubError,
    extract_author,
    is_trusted_comment,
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
        self.comments = [self._trusted(b) for b in (comments or [])]
        self.issue_comments: dict[int, list[str]] = {}
        self.next_issue = 900
        self.issues: dict[int, dict] = {}
        self.requests: list[tuple[str, str]] = []
        self.fail_next_pr_comment = False

    @staticmethod
    def _trusted(body: str, login: str = "github-actions[bot]", assoc: str = "NONE") -> dict:
        return {"body": body, "user": {"login": login}, "author_association": assoc}

    def list_issue_comments(self, repo: str, number: int) -> list[dict]:
        return list(self.comments) if number == self.pr["number"] else []

    def search_issues(self, query: str) -> list[dict]:
        return self.request("GET", "/search/issues?q=" + query)["items"]

    def request(self, method: str, path: str, payload: dict | None = None):
        self.requests.append((method, path))
        if method == "GET" and path.endswith(f"/pulls/{self.pr['number']}"):
            return self.pr
        if method == "GET" and path.startswith("/search/issues?q="):
            return {"items": [x for x in self.issues.values() if x["state"] == "open"]}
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
                "user": {"login": "github-actions[bot]"},
                "author_association": "NONE",
            }
            self.issues[self.next_issue] = issue
            return issue
        if method == "POST" and "/comments" in path:
            body = payload["body"]
            if path.endswith(f"/issues/{self.pr['number']}/comments"):
                if self.fail_next_pr_comment:
                    self.fail_next_pr_comment = False
                    raise RuntimeError("simulated: PR comment post failed after issue create")
                self.comments.append(self._trusted(body))
            else:
                target = int(path.rsplit("/", 2)[1])
                self.issue_comments.setdefault(target, []).append(body)
            return {"id": len(self.comments)}
        if method == "GET" and "/issues/" in path:
            issue_no = int(path.rsplit("/", 1)[1])
            if issue_no not in self.issues:
                raise GitHubError(f"GET {path} → HTTP 404: simulated missing issue", 404)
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
    assert run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body="普通评论", comment_url="", builders=BUILDERS)["action"] == "skip"
    inline = f"示例：`{_marker()}` 不算"
    assert run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=inline, comment_url="", builders=BUILDERS)["action"] == "skip"
    assert not client.issues


def test_stale_head_or_other_pr_marker_is_ignored() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(sha=OLD_SHA), comment_url="", builders=BUILDERS)
    assert res["action"] == "skip" and "旧 head" in res["reason"]
    res2 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(pr=78), comment_url="", builders=BUILDERS)
    assert res2["action"] == "skip"
    assert not client.issues


def test_changes_requested_creates_rework_issue_for_lead_default_muse1() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="https://x/comment/1", builders=BUILDERS)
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
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["issue"] == 901 and res["label"] == "agent:muse-3" and res["defaulted"] is False
    assert _labels(client.issues[901]) == ["state:todo", "agent:muse-3"]


def test_muse2_author_is_never_assigned_on_changes_requested() -> None:
    pr = _pr(body="执行者标识：Agent: Muse 2\n")
    client = FakeClient(pr)
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["label"] == "agent:muse-1" and res["defaulted"] is True
    assert "agent:muse-2" not in _labels(client.issues[901])


def test_same_head_verdict_is_idempotent() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "skip" and "幂等" in res["reason"]
    assert len(client.issues) == 1


def test_blocked_creates_event_ticket_without_agent_assignment() -> None:
    client = FakeClient(_pr())
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict="blocked"), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["verdict"] == "blocked" and res["issue"] == 901
    issue = client.issues[901]
    assert _labels(issue) == ["state:blocked"]  # 无 state:todo、无 agent 标签 → 不自动派单/不自动通过
    assert "不得自动通过、不得自动合入" in issue["body"]
    assert "审核阻断" in issue["title"]


def test_passed_closes_open_rework_issue_and_is_idempotent() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert client.issues[901]["state"] == "open"
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res["action"] == "closed" and res["closed"] == [901]
    assert client.issues[901]["state"] == "closed"
    res2 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res2["action"] == "noop-passed" and res2["closed"] == []


def test_new_head_changes_requested_supersedes_old_ticket() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    new_sha = "c" * 40
    client.pr["head"]["sha"] = new_sha
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(sha=new_sha), comment_url="", builders=BUILDERS)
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


def test_trusted_comment_identity_and_forged_markers_are_rejected() -> None:
    assert is_trusted_comment({"user": {"login": "Jouwala"}, "author_association": "OWNER"}, "Jouwala")
    assert is_trusted_comment({"user": {"login": "github-actions[bot]"}, "author_association": "NONE"}, "Jouwala")
    assert is_trusted_comment({"user": {"login": "collab"}, "author_association": "COLLABORATOR"}, "Jouwala")
    assert not is_trusted_comment({"user": {"login": "evil"}, "author_association": "NONE"}, "Jouwala")
    assert not is_trusted_comment({"user": {"login": "Jouwala-fan"}, "author_association": "CONTRIBUTOR"}, "Jouwala")

    client = FakeClient(_pr())
    # 1) 外部用户的“审核评论”即使有独占行标记也不能建单
    res = run_rework(
        client, repo=REPO, pr_number=77, comment_trusted=False,
        comment_body=_marker(), comment_url="", builders=BUILDERS,
    )
    assert res["action"] == "skip" and "受信名单" in res["reason"]
    assert not client.issues
    # 2) 外部用户伪造的 review-rework-opened 不能关掉真实存在的工单
    client.issues[901] = {"number": 901, "state": "open", "title": "真工单", "body": "", "labels": []}
    forged = f"<!-- review-rework-opened: pr-77 sha-{SHA} verdict-changes-requested issue-901 -->"
    client.comments.append({"body": forged, "user": {"login": "evil"}, "author_association": "NONE"})
    res2 = run_rework(
        client, repo=REPO, pr_number=77, comment_trusted=True,
        comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS,
    )
    assert res2["action"] == "noop-passed"
    assert client.issues[901]["state"] == "open"


def test_same_head_reclassification_after_passed_reopens_rework_ticket() -> None:
    client = FakeClient(_pr())
    r1 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert r1["action"] == "created" and r1["issue"] == 901
    r2 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert r2["action"] == "closed" and client.issues[901]["state"] == "closed"
    # 同一 head 重新 changes-requested：旧单已关闭，必须建新单而不是被历史标记幂等吞掉
    r3 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert r3["action"] == "created" and r3["issue"] == 902 and r3["superseded"] == []
    assert client.issues[902]["state"] == "open"


def test_same_head_open_changes_requested_then_blocked_creates_blocking_event() -> None:
    client = FakeClient(_pr())
    run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    res = run_rework(
        client, repo=REPO, pr_number=77, comment_trusted=True,
        comment_body=_marker(verdict="blocked"), comment_url="", builders=BUILDERS,
    )
    assert res["action"] == "created" and res["verdict"] == "blocked" and res["issue"] == 902
    assert res["superseded"] == [901]
    assert client.issues[901]["state"] == "closed"
    assert _labels(client.issues[902]) == ["state:blocked"]


def test_partial_failure_after_issue_created_reconciles_without_duplicate() -> None:
    client = FakeClient(_pr())
    client.fail_next_pr_comment = True
    with pytest.raises(RuntimeError):
        run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert len(client.issues) == 1 and 901 in client.issues
    assert client.comments == []
    # 评论回写失败 → 下一次同评论重放：按 Issue 正文标记找到 901，只补记 PR 标记
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "reconciled" and res["issue"] == 901 and res["marker_posted"] is True
    assert len(client.issues) == 1
    assert "review-rework-opened: pr-77" in client.comments[-1]["body"]
    res2 = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res2["action"] == "skip"
    assert len(client.issues) == 1


def test_ticket_contains_all_required_template_sections() -> None:
    required = ["## 任务说明", "## 负责人", "## 优先级", "## 文件修改范围", "## 依赖任务", "## 验收标准", "## 所属分支", "## 当前状态"]
    for verdict in ("changes-requested", "blocked"):
        client = FakeClient(_pr())
        run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict=verdict), comment_url="", builders=BUILDERS)
        body = next(iter(client.issues.values()))["body"]
        for section in required:
            assert section in body, f"{verdict} ticket missing {section}"


def test_untrusted_preseeded_issue_cannot_hijack_reconciliation() -> None:
    client = FakeClient(_pr())
    marker = f"<!-- review-rework: pr-77 sha-{SHA} verdict-changes-requested -->"
    client.issues[777] = {
        "number": 777, "state": "open", "title": "外部伪造预埋", "body": marker,
        "labels": [], "user": {"login": "evil"}, "author_association": "NONE",
    }
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["issue"] == 901
    assert _labels(client.issues[901]) == ["state:todo", "agent:muse-1"]
    assert client.issues[777]["state"] == "open"  # 外部单不被采信、也不替它关闭


def test_passed_closes_trusted_orphan_ticket_after_pr_comment_failure() -> None:
    client = FakeClient(_pr())
    client.fail_next_pr_comment = True
    with pytest.raises(RuntimeError):
        run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert client.issues[901]["state"] == "open" and client.comments == []
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res["action"] == "closed" and res["closed"] == [901]
    assert client.issues[901]["state"] == "closed"
    assert "review-rework-closed" in client.issue_comments[901][-1]


def test_new_head_supersedes_trusted_orphan_ticket_after_pr_comment_failure() -> None:
    client = FakeClient(_pr())
    client.fail_next_pr_comment = True
    with pytest.raises(RuntimeError):
        run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert client.issues[901]["state"] == "open" and client.comments == []
    new_sha = "d" * 40
    client.pr["head"]["sha"] = new_sha
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True, comment_body=_marker(sha=new_sha), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["issue"] == 902 and res["superseded"] == [901]
    assert client.issues[901]["state"] == "closed"
    assert client.issues[902]["state"] == "open"


def test_passed_does_not_close_ticket_referenced_for_another_pr() -> None:
    other_marker = f"<!-- review-rework-opened: pr-88 sha-{SHA} verdict-changes-requested issue-777 -->"
    client = FakeClient(_pr(), comments=[other_marker])
    client.issues[777] = {
        "number": 777, "state": "open", "title": "其他 PR 的返工单", "body": "",
        "labels": [], "user": {"login": "github-actions[bot]"}, "author_association": "NONE",
    }
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                     comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res["action"] == "noop-passed" and res["closed"] == []
    assert client.issues[777]["state"] == "open"


def _seed_ticket(client: FakeClient, number: int, sha: str, *, comment_marker: bool) -> None:
    body = f"<!-- review-rework: pr-77 sha-{sha} verdict-changes-requested -->"
    client.issues[number] = {
        "number": number, "state": "open", "title": f"工单 {number}", "body": body,
        "labels": [], "user": {"login": "github-actions[bot]"}, "author_association": "NONE",
    }
    if comment_marker:
        marker = f"<!-- review-rework-opened: pr-77 sha-{sha} verdict-changes-requested issue-{number} -->"
        client.comments.append(FakeClient._trusted(marker))


def test_idempotent_early_return_still_supersedes_old_head_ticket() -> None:
    client = FakeClient(_pr())
    _seed_ticket(client, 901, OLD_SHA, comment_marker=True)
    _seed_ticket(client, 902, SHA, comment_marker=True)
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                     comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "skip" and res["issue"] == 902 and res["superseded"] == [901]
    assert client.issues[901]["state"] == "closed" and client.issues[902]["state"] == "open"


def test_reconciled_early_return_supersedes_old_head_ticket() -> None:
    client = FakeClient(_pr())
    _seed_ticket(client, 901, OLD_SHA, comment_marker=True)
    _seed_ticket(client, 902, SHA, comment_marker=False)  # 当前 head 的孤儿单
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                     comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "reconciled" and res["issue"] == 902
    assert res["marker_posted"] is True and res["superseded"] == [901]
    assert client.issues[901]["state"] == "closed" and client.issues[902]["state"] == "open"


def test_parse_rework_markers_ignores_code_fence_examples() -> None:
    good = f"<!-- review-rework-opened: pr-77 sha-{SHA} verdict-changes-requested issue-901 -->"
    fenced = f"```html\n{good}\n```"
    assert parse_rework_markers([fenced]) == []
    assert parse_rework_markers([f"说明\n{fenced}\n{good}"])[0]["issue"] == 901


def test_existing_markers_must_point_to_trusted_ticket_with_matching_pr_body() -> None:
    m901 = f"<!-- review-rework-opened: pr-77 sha-{SHA} verdict-changes-requested issue-901 -->"
    m902 = f"<!-- review-rework-opened: pr-77 sha-{SHA} verdict-changes-requested issue-902 -->"
    client = FakeClient(_pr(), comments=[m901, m902])
    body77 = f"<!-- review-rework: pr-77 sha-{SHA} verdict-changes-requested -->"
    body88 = f"<!-- review-rework: pr-88 sha-{SHA} verdict-changes-requested -->"
    # 901：评论标记受信，但工单是外部用户预埋
    client.issues[901] = {"number": 901, "state": "open", "body": body77, "labels": [], "user": {"login": "evil"}}
    # 902：工单创建者受信，但正文标记属于别的 PR
    client.issues[902] = {"number": 902, "state": "open", "body": body88, "labels": [], "user": {"login": "github-actions[bot]"}}
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                     comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert res["action"] == "noop-passed"
    assert client.issues[901]["state"] == "open" and client.issues[902]["state"] == "open"


def test_markers_pointing_to_missing_issue_404_are_skipped_and_do_not_block_creation() -> None:
    missing = f"<!-- review-rework-opened: pr-77 sha-{SHA} verdict-changes-requested issue-999 -->"
    client = FakeClient(_pr(), comments=[missing])
    passed = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                        comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert passed["action"] == "noop-passed"
    res = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                     comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert res["action"] == "created" and res["issue"] == 901
    assert client.issues[901]["state"] == "open"


def test_dispatch_issue_returned_only_for_changes_requested_tickets_and_reruns() -> None:
    client = FakeClient(_pr())
    first = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                       comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert first["action"] == "created" and first["dispatch_issue"] == 901
    # 原评论重跑（幂等跳过）仍返回 dispatch_issue → workflow 可再次触发派单恢复失败
    again = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                       comment_body=_marker(), comment_url="", builders=BUILDERS)
    assert again["action"] == "skip" and again["dispatch_issue"] == 901
    passed = run_rework(client, repo=REPO, pr_number=77, comment_trusted=True,
                        comment_body=_marker(verdict="passed"), comment_url="", builders=BUILDERS)
    assert passed["action"] == "closed" and not passed.get("dispatch_issue")
    blocked_client = FakeClient(_pr())
    blocked = run_rework(blocked_client, repo=REPO, pr_number=77, comment_trusted=True,
                         comment_body=_marker(verdict="blocked"), comment_url="", builders=BUILDERS)
    assert blocked["action"] == "created" and not blocked.get("dispatch_issue")
