"""独立代码审核记录门禁（Phase 2 P2-1，Issue #131）。

协议见 `docs/workspace/review-record-protocol.md`。审核结论以 PR 评论里
的机器可读标记承载（惯例贴在评论首行），复用冒烟结果（smoke-result）
的 SHA 绑定模式：

    <!-- review-result: pr-<N> sha-<40 位 SHA> reviewer-<审核者> verdict=passed|changes-requested|blocked -->

判定规则（唯一真相源，本模块与 `auto-merge.yml` 的门禁共用）：
- 取 PR 评论里**最后一条** review-result 标记（按评论时间顺序；
  同一评论含多条标记时取最后一条）；
- 门禁通过当且仅当：标记的 pr 等于本 PR、verdict 是 passed、
  标记的 sha 等于当前 head SHA；
- 新提交（sha 变化）自动使旧审核失效；审核者事后改判（补一条
  changes-requested / blocked）同样使旧 passed 失效；
- **标记必须独占一行**（整行只有该 HTML 注释）：行内代码、代码块、
  引用块、句子中间的标记一律不解析。2026-12-22 PR #471 实测：作者
  请审评论里以行内代码写出的示例标记被误采信并触发 auto-merge
  （Issue #472）。所有 agent 共用同一 GitHub 账号，无法按评论作者
  做身份绑定，独占一行 + 剥离代码/引用是当前可落地的防误触发线；
  有意伪造仍靠流程纪律与事后审计（放行时输出被采信的评论 id）。
- **全部 PR 都必须有 passed 审核标记**：低风险免审通道已于
  2026-12-04 由 Issue #373 取消（#371 经免审合入后事后发现
  public/manual.html 未同步，见 #372）。没有 passed 标记的 PR，
  无论改动多小，门禁一律不通过。

本模块**零第三方依赖**（只用标准库），供 CI（auto-merge 工作流）与
单测共用；不要在这里引入 `dispatch.github_client` 等业务依赖——
门禁脚本必须在只有 `GH_TOKEN` 的 Actions 环境里直接跑。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

#: 审核记录标记。reviewer 只允许字母/数字/`_`/`-`/`.`（如 muse-1、muse-4）。
#: verdict 后须跟空白、`--`（标记结尾）或串尾——没有这个边界，
#: `verdict=passedXYZ` 也会被解析成 passed（放行方向，绝不允许）。
REVIEW_MARKER_RE = re.compile(
    r"review-result:\s*pr-(?P<pr>\d+)\s+"
    r"sha-(?P<sha>[0-9a-f]{40})\s+"
    r"reviewer-(?P<reviewer>[A-Za-z0-9_.\-]+)\s+"
    r"verdict=(?P<verdict>passed|changes-requested|blocked)(?=(?:\s|--|$))"
)

#: 合法 verdict 全集；只有 passed 能放行合并。
VERDICTS = ("passed", "changes-requested", "blocked")

def format_review_marker(
    pr_number: int, sha: str, reviewer: str, verdict: str
) -> str:
    """生成一条审核记录标记（贴评论首行用）。"""
    if not isinstance(pr_number, int) or pr_number < 1:
        raise ValueError(f"非法 PR 编号：{pr_number!r}")
    if verdict not in VERDICTS:
        raise ValueError(f"非法 verdict：{verdict!r}，只允许 {VERDICTS}")
    if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
        raise ValueError("sha 必须是 40 位小写十六进制")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", reviewer or ""):
        raise ValueError(f"非法 reviewer：{reviewer!r}")
    return (
        f"<!-- review-result: pr-{pr_number} sha-{sha} "
        f"reviewer-{reviewer} verdict={verdict} -->"
    )


def _strip_non_marker_text(body: str) -> str:
    """剥离不可能承载正式标记的文本：围栏代码块、引用块、行内代码。

    示例/引用写法（Issue #472 的误放行形态）都落在这三类里；
    正式标记按协议独占一行、裸写 HTML 注释，不受影响。
    """
    lines = []
    in_fence = False
    for line in (body or "").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or line.lstrip().startswith(">"):
            continue
        lines.append(re.sub(r"`[^`]*`", "", line))
    return "\n".join(lines)


def parse_review_markers(bodies: list[str]) -> list[dict]:
    """按评论顺序抽取全部 review-result 标记（同一评论含多条时取最后一条）。

    每条返回 {"pr": int, "sha": str, "reviewer": str, "verdict": str}。
    只认**独占一行**的标记（整行除空白外只有该 HTML 注释）；
    行内代码/代码块/引用块/句中出现的标记不解析（Issue #472）。
    格式不对的行直接跳过，不抛错——评论正文是人写的，门禁只认合规标记。
    取最后一条是安全方向：同一评论先贴 passed、后贴 blocked 时，
    blocked 说了算，不会把已改判的结论当成通过。
    """
    markers: list[dict] = []
    for body in bodies or []:
        found = None
        for line in _strip_non_marker_text(body).splitlines():
            stripped = line.strip()
            if not (stripped.startswith("<!--") and stripped.endswith("-->")):
                continue
            match = REVIEW_MARKER_RE.search(stripped)
            if match:
                found = match
        if found is None:
            continue
        markers.append(
            {
                "pr": int(found.group("pr")),
                "sha": found.group("sha"),
                "reviewer": found.group("reviewer"),
                "verdict": found.group("verdict"),
            }
        )
    return markers


def latest_review(bodies: list[str]) -> dict | None:
    """最后一条审核记录；没有则返回 None。"""
    markers = parse_review_markers(bodies)
    return markers[-1] if markers else None


def review_gate_passes(
    bodies: list[str], pr_number: int, head_sha: str
) -> tuple[bool, str]:
    """判定审核门禁是否通过，返回 (通过与否, 原因说明）。

    只看最后一条标记：passed + pr 一致 + sha 等于当前 head 才放行。
    其余情况（无记录、改判、旧 head、pr 不符）一律不通过。
    """
    marker = latest_review(bodies)
    if marker is None:
        return False, "无审核记录标记（未审）"
    if marker["pr"] != pr_number:
        return False, f"最后一条审核记录属于 PR #{marker['pr']}，不是本 PR"
    if marker["verdict"] != "passed":
        return (
            False,
            f"最后一条审核结论是 {marker['verdict']}（审核者 "
            f"{marker['reviewer']}），未通过",
        )
    if marker["sha"] != head_sha:
        return (
            False,
            f"审核绑定的是旧 head {marker['sha'][:12]}，当前 head "
            f"{head_sha[:12]}，审核已失效",
        )
    return True, f"审核通过（{marker['reviewer']}，sha {head_sha[:12]}）"


def fetch_comments(repo: str, pr_number: int, token: str) -> list[dict]:
    """读 PR 的全部 Issue 评论正文（分页拉满，顺序即时间顺序）。

    最多拉 100 页（10000 条评论）：服务端若永远返回满页就不再是
    “分页”，而是异常——此时抛错，门禁 fail-closed（main 捕获后
    exit 1），不让门禁脚本无限循环。
    """
    comments_all: list[dict] = []
    page = 1
    while True:
        if page > 100:
            raise RuntimeError(f"评论分页超过 100 页，疑似服务端异常")
        url = (
            f"https://api.github.com/repos/{repo}/issues/{pr_number}"
            f"/comments?per_page=100&page={page}"
        )
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            comments = json.loads(response.read().decode("utf-8"))
        if not comments:
            break
        comments_all.extend(comments)
        if len(comments) < 100:
            break
        page += 1
    return comments_all


def fetch_comment_bodies(repo: str, pr_number: int, token: str) -> list[str]:
    """兼容入口：只取评论正文列表。"""
    return [c.get("body") or "" for c in fetch_comments(repo, pr_number, token)]


def main(argv: list[str] | None = None) -> int:
    """CLI（供 auto-merge 工作流调用）：通过返回 0，不通过返回 1。

    输出约定（auto-merge 解析）：放行时额外打印一行
    `REVIEW_TIER=reviewed sha=<40位>`。只有 reviewed 一种放行档位，
    不存在免审档位。
    """
    parser = argparse.ArgumentParser(description="审核记录门禁判定")
    parser.add_argument("--repo", required=True, help="owner/repo")
    parser.add_argument("--pr", required=True, type=int, help="PR 编号")
    parser.add_argument("--head-sha", required=True, help="当前 head SHA")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        print("缺少 GH_TOKEN / GITHUB_TOKEN，无法读评论", flush=True)
        return 1

    try:
        comments = fetch_comments(args.repo, args.pr, token)
        bodies = [c.get("body") or "" for c in comments]
    except Exception as exc:  # noqa: BLE001 - 门禁读不到证据时宁可不放行
        print(f"读 PR 评论失败：{exc}，门禁不通过", flush=True)
        return 1

    passed, reason = review_gate_passes(bodies, args.pr, args.head_sha)
    if passed:
        # 可观测（Issue #472）：报出被采信标记所在评论 id 与作者，便于审计。
        for comment in reversed(comments):
            if parse_review_markers([comment.get("body") or ""]):
                author = (comment.get("user") or {}).get("login", "?")
                reason += f"（评论 id={comment.get('id')} 作者={author}）"
                break
    print(f"审核门禁：{'通过' if passed else '不通过'}——{reason}", flush=True)
    if passed:
        print(f"REVIEW_TIER=reviewed sha={args.head_sha}", flush=True)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
