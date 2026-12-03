# ---------------------------------------------------------------------------
# QA 回写状态判定（smoke-watcher.ps1 共用，Issue #364）
# ---------------------------------------------------------------------------
# 为什么单独拆一份：
#   原实现把「去重标记 / 上一轮结论 / 评论分页」三件事都写在 watcher 主脚本里，
#   测试只能对源码做字符串断言 —— 把 `$type = $Matches[1]` 改成 `$type = ''`
#   （等于每次重跑都重复发评论）测试照样通过（2026-12-03 实测）。拆成纯函数后，
#   行为测试可以直接喂评论夹具，不需要 token、不需要真 GitHub。
#
# 三条约定（#364 审核发现）：
#   1. 「上一轮结论」只认**正文开头**的 agent-msg 头，不认引用/转述：
#      整段引用旧 QA 正文（含消息头与 marker）时不能污染本轮结论。
#   2. 去重标记只认**独占一行**的 `<!-- qa-result: ... -->`，不认正文里顺带提到。
#   3. 评论超过 100 条必须分页拉全，否则新评论不在第一页，同一 head 会重复补发。
# ---------------------------------------------------------------------------

function Get-AllIssueComments {
    <#
      分页拉全某 Issue/PR 的评论（GitHub 默认 30 条/页，这里固定 100）。
      达到 MaxPages 仍未取完时显式告警（返回已取部分），避免静默截断。
      .PARAMETER FetchPage
        脚本块，入参为页号，返回该页评论数组；便于测试注入假数据。
    #>
    param(
        [Parameter(Mandatory = $true)][int]$Issue,
        [Parameter(Mandatory = $true)][scriptblock]$FetchPage,
        [int]$PerPage = 100,
        [int]$MaxPages = 20
    )
    $all = @()
    for ($page = 1; $page -le $MaxPages; $page++) {
        $batch = @(& $FetchPage $page)
        if ($batch.Count -eq 0) { break }
        $all += $batch
        if ($batch.Count -lt $PerPage) { break }
        if ($page -eq $MaxPages) {
            Write-Warning ("Issue #{0} 评论超过 {1} 条（{2} 页）仍未取完，后续判定可能不完整" -f $Issue, ($MaxPages * $PerPage), $MaxPages)
        }
    }
    return $all
}

function Test-IssueMarkerInComments {
    <#
      去重标记判定：只认独占一行的 `<!-- qa-started: ... -->` / `<!-- qa-result: ... -->`。
      正文里顺带引用（例如「参考 <!-- qa-result: ... -->」）不算已发送。
    #>
    param(
        [AllowNull()][object[]]$Comments,
        [Parameter(Mandatory = $true)][string]$Marker
    )
    $pattern = '(?m)^\s*<!--\s*' + [regex]::Escape($Marker) + '\s*-->\s*$'
    foreach ($c in @($Comments)) {
        if ($null -eq $c -or $null -eq $c.body) { continue }
        $body = [string]$c.body
        if ([regex]::IsMatch($body, $pattern)) { return $true }
    }
    return $false
}

function Get-QaResultTypeFromComments {
    <#
      返回同一 (PR, SHA) 上一条 QA 结论的类型（QA_PASSED / QA_FAILED / ''）。

      只认正文**开头**的机器可读头：
        <!-- agent-msg: QA_PASSED, task: #<Issue>, from: smoke-watcher, at: ... -->
      引用块（`> <!-- ... -->`）或正文中间的转述都不算，避免整段引用旧 QA 正文
      被当成「上一轮结论」。#364 实测场景：Issue 里贴一条旧的 QA_FAILED 全文，
      修复后重跑通过，回写却写成「上一轮失败」并补发错误的覆盖说明。
    #>
    param(
        [AllowNull()][object[]]$Comments,
        [Parameter(Mandatory = $true)][string]$Marker,
        [Parameter(Mandatory = $true)][int]$Issue
    )
    $headerPattern = '^\s*<!--\s*agent-msg:\s*(QA_PASSED|QA_FAILED),\s*task:\s*#' + $Issue +
        ',\s*from:\s*smoke-watcher\b'
    $type = ''
    foreach ($c in @($Comments)) {
        if ($null -eq $c -or $null -eq $c.body) { continue }
        $body = [string]$c.body
        # 先按 marker 缩小范围（marker 是纯文本，用 Ordinal 查）；再只认开头的头。
        if ($body.IndexOf($Marker, [StringComparison]::Ordinal) -lt 0) { continue }
        $m = [regex]::Match($body, $headerPattern)
        if ($m.Success) { $type = $m.Groups[1].Value }
    }
    return $type
}
