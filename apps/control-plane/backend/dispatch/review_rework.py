"""审核结论 → 返工工单 / 阻断事件单 / 通过后自动关闭（2026-12-28 无人值守）。

由 `.github/workflows/review-rework.yml` 在 PR 评论创建时调用，只处理**独占行**的
`review-result` 标记（复用 review_gate 的解析），并且要求：

- 标记里的 pr 等于当前 PR、sha 等于当前 head（旧 head 的结论不建新单）；
- verdict 为 `changes-requested` / `blocked` 时建单，`passed` 时关闭该 PR 的旧返工单；
- 同一 `(pr, sha, verdict)` 用 PR 评论里的 `review-rework-opened` 标记幂等去重；
- `changes-requested`：建 `state:todo` 返工 Issue，优先回派原执行者；作者不在
  builder 白名单（如 lead / 未知 / 已转为审核者的 muse-2）时默认回派 muse-1，
  在正文注明「请协调者复核」——这条任务会被 auto-dispatch 当成普通就绪任务派给 builder；
- `blocked`：只建 `state:blocked` 事件单（不带 agent 标签，不会被自动派单，更不会自动通过/合入）。

本模块只依赖标准库 + 同目录 review_gate / builder_registry；网络走 GitHub REST，
可用 FakeClient 在单测中替换。零 LLM、零第三方依赖。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from dispatch.builder_registry import load_builders  # noqa: E402
from dispatch.review_gate import parse_review_markers  # noqa: E402

REWORK_OPENED_RE = re.compile(
    r"^<!-- review-rework-opened: pr-(\d+) sha-([0-9a-f]{40}) "
    r"verdict-(changes-requested|blocked) issue-(\d+) -->$"
)
AUTHOR_RE = re.compile(r"执行者标识\s*[:：]\s*([^\n]+)")
AGENT_PREFIX_RE = re.compile(r"^\s*(?:Agent\s*[:：]\s*)?", re.I)
NAME_RE = re.compile(r"([A-Za-z0-9_-]+(?:\s+[0-9]+)?)")
BRANCH_AGENT_RE = re.compile(r"^agent/(muse-[1-5]|msnoc1-claude|lead)-")


class GitHubError(RuntimeError):
    """GitHub REST 非 2xx；由工作流 fail-closed 显示红色。"""


class GitHubClient:
    def __init__(self, token: str, api_base: str = "https://api.github.com", timeout: int = 30) -> None:
        self.token = token
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        url = path if path.startswith("http") else f"{self.api_base}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "review-rework",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise GitHubError(f"{method} {path} → HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise GitHubError(f"{method} {path} → {exc}") from exc

    def list_issue_comments(self, repo: str, number: int) -> list[dict[str, Any]]:
        all_comments: list[dict[str, Any]] = []
        for page in range(1, 31):
            data = self.request(
                "GET",
                f"/repos/{repo}/issues/{number}/comments?per_page=100&page={page}",
            )
            if not data:
                break
            all_comments.extend(data)
            if len(data) < 100:
                break
        return all_comments


def parse_rework_markers(bodies: list[str]) -> list[dict[str, Any]]:
    """按评论顺序解析 `review-rework-opened` 独占行标记。"""
    found: list[dict[str, Any]] = []
    for body in bodies:
        for raw in (body or "").splitlines():
            match = REWORK_OPENED_RE.fullmatch(raw.strip())
            if not match:
                continue
            found.append(
                {
                    "pr": int(match.group(1)),
                    "sha": match.group(2),
                    "verdict": match.group(3),
                    "issue": int(match.group(4)),
                }
            )
    return found


def normalize_agent_name(raw: str) -> str:
    raw = (raw or "").strip().strip("`* ")
    raw = AGENT_PREFIX_RE.sub("", raw).strip().strip("`* ")
    match = NAME_RE.search(raw)
    if not match:
        return ""
    return re.sub(r"\s+", "-", match.group(1).strip().lower())


def extract_author(pr: dict[str, Any]) -> str:
    """从 PR 正文执行者标识 / PR 标签 / 分支名依次推断作者 slug。"""
    body = pr.get("body") or ""
    m = AUTHOR_RE.search(body)
    if m:
        name = normalize_agent_name(m.group(1))
        if name:
            return name
    for label in pr.get("labels") or []:
        name = (label.get("name") if isinstance(label, dict) else str(label)) or ""
        if name.startswith("agent:"):
            return normalize_agent_name(name.split(":", 1)[1])
    branch = ((pr.get("head") or {}).get("ref")) or ""
    m = BRANCH_AGENT_RE.match(branch)
    if m:
        return m.group(1)
    return ""


def choose_assignee(author: str, builders: list[str] | tuple[str, ...]) -> tuple[str, bool]:
    """返回 (agent:<slug> 标签, 是否默认回派)。Muse 2 等非 builder 作者落到 muse-1。"""
    allowed = list(builders)
    if author and f"agent:{author}" in allowed:
        return f"agent:{author}", False
    if "agent:muse-1" in allowed:
        return "agent:muse-1", True
    if allowed:
        return allowed[0], True
    raise RuntimeError("builder 白名单为空，无法决定返工负责人")


def build_ticket(
    *,
    pr: dict[str, Any],
    marker: dict[str, Any],
    comment_url: str,
    builders: list[str] | tuple[str, ...],
) -> tuple[dict[str, Any], str, bool]:
    """构造 Issue 创建载荷。返回 (payload, chosen_label, defaulted)。"""
    number = int(pr["number"])
    title = (pr.get("title") or f"PR #{number}").strip()
    sha = str(pr["head"]["sha"])
    branch = str(pr["head"].get("ref") or "")
    author = extract_author(pr)
    verdict = marker["verdict"]
    link = comment_url or f"PR #{number} 审核评论"
    if verdict == "changes-requested":
        label, defaulted = choose_assignee(author, builders)
        labels = ["state:todo", label]
        owner_line = f"{label}（原执行者标识：{author or '未声明'}"
        owner_line += "；默认回派，请协调者复核是否改派）" if defaulted else "）"
        body = "\n".join(
            [
                f"<!-- review-rework: pr-{number} sha-{sha} verdict-changes-requested -->",
                "",
                "## 任务说明",
                "",
                f"PR #{number} 的独立审核对当前 head `{sha}` 给出 `changes-requested`。",
                "请逐条修复审核评论里的阻塞项，把新提交推到**原 PR 分支**，等待 CI 全绿、本机冒烟通过并绑定新 head，再请审核者复审。",
                "",
                f"审核评论：{link}",
                "",
                "## 负责人",
                "",
                owner_line,
                "",
                "## 文件修改范围",
                "",
                "以审核评论逐条列出的阻塞项涉及的文件为准；在原 PR 分支修改，不做无关重构。",
                "",
                "## 验收标准",
                "",
                "- [ ] 审核评论列出的阻塞项逐条修复并在新 head 说明",
                "- [ ] `node ops/deploy/agent-done-check.mjs`（改前后端加 `--full`）通过",
                "- [ ] 新 head 的 CI 全绿 + 冒烟通过（smoke-passed 绑定新 head）",
                "- [ ] 审核者对新 head 重新贴 `passed` 的 review-result 标记",
                "",
                "## 所属分支",
                "",
                f"`{branch}`（原 PR 分支；新提交直接推该分支，不另建 PR）",
                "",
                "## 当前状态",
                "",
                "state:todo","",
            ]
        )
        return {"title": f"[审核返工] PR #{number}：{title[:120]}", "body": body, "labels": labels}, label, defaulted

    # blocked：仅建阻断事件单（无 agent 标签 → auto-dispatch 不会派单；更不会自动通过）。
    body = "\n".join(
        [
            f"<!-- review-rework: pr-{number} sha-{sha} verdict-blocked -->",
            "",
            "## 任务说明",
            "",
            f"PR #{number} 的独立审核对当前 head `{sha}` 给出 `blocked`。",
            "**不得自动通过、不得自动合入，也不自动派给编码 builder。** 需协调者/责任人按审核评论处理后重新审核。",
            "",
            f"审核评论：{link}",
            f"原执行者标识：{author or '未声明'}",
            "",
            "## 验收标准",
            "",
            "- [ ] 审核阻断原因被处理（若需用户/外部决定，保留证据）",
            "- [ ] 重新完成独立审核并对新 head 贴 `passed` 标记",
            "",
            "## 当前状态",
            "",
            "state:blocked",
            "",
        ]
    )
    return {"title": f"[审核阻断] PR #{number}：{title[:120]}", "body": body, "labels": ["state:blocked"]}, "", False


def _close_issue(client: Any, repo: str, issue_number: int, body: str) -> None:
    client.request("POST", f"/repos/{repo}/issues/{issue_number}/comments", {"body": body})
    client.request("PATCH", f"/repos/{repo}/issues/{issue_number}", {"state": "closed"})


def run_rework(
    client: Any,
    *,
    repo: str,
    pr_number: int,
    comment_body: str,
    comment_url: str,
    builders: list[str] | tuple[str, ...],
) -> dict[str, Any]:
    """处理一条 PR 评论；返回可断言的动作结果。"""
    pr = client.request("GET", f"/repos/{repo}/pulls/{pr_number}")
    if pr.get("state") != "open":
        return {"action": "skip", "reason": "PR 非 open"}
    markers = parse_review_markers([comment_body])
    if not markers:
        return {"action": "skip", "reason": "无合规 review-result 独占行标记"}
    marker = markers[-1]
    head_sha = str((pr.get("head") or {}).get("sha") or "")
    if marker["pr"] != pr_number or marker["sha"] != head_sha:
        return {"action": "skip", "reason": "审核标记属于旧 head 或别的 PR"}
    verdict = marker["verdict"]
    existing_comments = client.list_issue_comments(repo, pr_number)
    existing = parse_rework_markers([c.get("body") or "" for c in existing_comments])

    if verdict == "passed":
        closed: list[int] = []
        for item in existing:
            if item["pr"] != pr_number:
                continue
            issue = client.request("GET", f"/repos/{repo}/issues/{item['issue']}")
            if issue.get("state") == "open":
                _close_issue(
                    client,
                    repo,
                    item["issue"],
                    f"审核对 PR #{pr_number} 当前 head `{head_sha}` 给出 passed，自动关闭返工/阻断单。\n\n"
                    f"<!-- review-rework-closed: pr-{pr_number} sha-{head_sha} issue-{item['issue']} -->",
                )
                closed.append(item["issue"])
        return {"action": "closed" if closed else "noop-passed", "closed": closed}

    if verdict not in ("changes-requested", "blocked"):
        return {"action": "skip", "reason": f"verdict={verdict} 不处理"}
    if any(i["pr"] == pr_number and i["sha"] == head_sha and i["verdict"] == verdict for i in existing):
        return {"action": "skip", "reason": "该 pr/head/verdict 已建过事件单（幂等）"}

    payload, label, defaulted = build_ticket(
        pr=pr, marker=marker, comment_url=comment_url, builders=builders
    )
    issue = client.request("POST", f"/repos/{repo}/issues", payload)
    issue_number = int(issue["number"])
    # 新结论替代同一 PR 的旧 head 返工单：关闭旧单，避免两个 builder 同时改同一分支。
    superseded: list[int] = []
    for item in existing:
        if item["pr"] != pr_number:
            continue
        old = client.request("GET", f"/repos/{repo}/issues/{item['issue']}")
        if old.get("state") == "open":
            _close_issue(
                client,
                repo,
                item["issue"],
                f"PR #{pr_number} 已有新的审核结论（head `{head_sha}`，verdict={verdict}），旧返工单自动关闭以免重复改同一分支。",
            )
            superseded.append(item["issue"])
    if verdict == "changes-requested":
        note = f"已自动建立返工单 #{issue_number}，负责人 {label}"
        if defaulted:
            note += "（默认回派，请协调者复核）"
        note += "。请按审核意见修复后推送新 head，等待复审。"
        issue_title = payload["title"]
    else:
        note = f"已自动建立审核阻断事件单 #{issue_number}（state:blocked，不自动派单、不自动合入）。请协调者/责任人处理。"
        issue_title = payload["title"]
    pr_comment = (
        f"<!-- review-rework-opened: pr-{pr_number} sha-{head_sha} verdict-{verdict} issue-{issue_number} -->\n"
        f"审核跟进（review-rework 自动）：{note}\n\n- 事件单：{issue_title} #{issue_number}"
    )
    client.request("POST", f"/repos/{repo}/issues/{pr_number}/comments", {"body": pr_comment})
    return {
        "action": "created",
        "verdict": verdict,
        "issue": issue_number,
        "label": label,
        "defaulted": defaulted,
        "superseded": superseded,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="审核 verdict → 返工/阻断事件单")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--event", default=os.environ.get("GITHUB_EVENT_PATH", ""))
    parser.add_argument("--pr", type=int, default=0)
    parser.add_argument("--comment-file", default="")
    parser.add_argument("--comment-url", default="")
    args = parser.parse_args(argv)
    if args.repo.count("/") != 1:
        print("缺少合法 --repo owner/name", flush=True)
        return 1
    pr_number = args.pr
    body = ""
    url = args.comment_url
    if args.event and Path(args.event).is_file():
        event = json.loads(Path(args.event).read_text(encoding="utf-8"))
        comment = event.get("comment") or {}
        issue = event.get("issue") or {}
        if not issue.get("pull_request"):
            print("不是 PR 评论，跳过", flush=True)
            return 0
        pr_number = int(issue.get("number") or pr_number)
        body = str(comment.get("body") or "")
        url = url or str(comment.get("html_url") or "")
    if args.comment_file:
        body = Path(args.comment_file).read_text(encoding="utf-8")
    if not pr_number or not body:
        print("缺少 PR 编号或评论正文，跳过", flush=True)
        return 0
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        print("缺少 GH_TOKEN / GITHUB_TOKEN", flush=True)
        return 1
    builders = load_builders()
    result = run_rework(
        GitHubClient(token),
        repo=args.repo,
        pr_number=pr_number,
        comment_body=body,
        comment_url=url,
        builders=builders,
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
