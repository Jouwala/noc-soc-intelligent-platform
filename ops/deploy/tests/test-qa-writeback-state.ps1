# ---------------------------------------------------------------------------
# qa-writeback-state.ps1 的行为测试（Issue #364）
# ---------------------------------------------------------------------------
# 喂评论夹具，直接验证三条行为（不连 GitHub、不需要 token）：
#   1. 「上一轮结论」只认正文开头的 agent-msg 头 —— 整段引用旧 QA 正文不算；
#   2. 同一 (PR, SHA) 取最后一条结论，不提前 break；
#   3. 去重标记只认独占一行，正文顺带提到不算；
#   4. 评论超过 100 条时分页拉全。
#
# 运行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy\tests\test-qa-writeback-state.ps1
# ---------------------------------------------------------------------------
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$lib = Join-Path $PSScriptRoot '..\lib\qa-writeback-state.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "找不到被测模块：$lib" }
. $lib

$failures = 0
function Assert-Equal {
    param($Expected, $Actual, [string]$Name)
    if ("$Expected" -eq "$Actual") {
        Write-Host ("  ✓ {0}" -f $Name)
    } else {
        $script:failures++
        Write-Host ("  ✗ {0}（期望 {1}，实际 {2}）" -f $Name, $Expected, $Actual)
    }
}

function New-Comment {
    param([string]$Body)
    return [pscustomobject]@{ body = $Body }
}

$issue = 364
$marker = 'qa-result: pr-700-sha-abc1234'
$headerPass = "<!-- agent-msg: QA_PASSED, task: #$issue, from: smoke-watcher, at: 2026-12-03T10:00:00Z -->`n<!-- $marker -->`n`n冒烟通过。"
$headerFail = "<!-- agent-msg: QA_FAILED, task: #$issue, from: smoke-watcher, at: 2026-12-03T11:00:00Z -->`n<!-- $marker -->`n`n冒烟失败。"

Write-Host '[1] 取最后一条结论，且不提前 break'
$lastWins = @(
    (New-Comment $headerPass),
    (New-Comment $headerFail)
)
Assert-Equal 'QA_FAILED' (Get-QaResultTypeFromComments -Comments $lastWins -Marker $marker -Issue $issue) '先 PASS 后 FAIL → FAIL'

Write-Host '[2] 整段引用旧 QA 正文（带 > 前缀）不污染上一轮结论'
$quoted = @(
    (New-Comment $headerPass),
    (New-Comment (($headerFail -split "`n" | ForEach-Object { "> $_" }) -join "`n"))
)
Assert-Equal 'QA_PASSED' (Get-QaResultTypeFromComments -Comments $quoted -Marker $marker -Issue $issue) '引用块里的 FAIL 被忽略'

Write-Host '[3] 正文前有说明文字、头不在开头时不算'
$prefixed = @(
    (New-Comment $headerPass),
    (New-Comment ("上一轮记录如下：`n`n" + $headerFail))
)
Assert-Equal 'QA_PASSED' (Get-QaResultTypeFromComments -Comments $prefixed -Marker $marker -Issue $issue) '正文中间的头被忽略'

Write-Host '[4] 只有 marker、没有 agent-msg 头时不算结论'
$markerOnly = @((New-Comment ("修复说明`n<!-- $marker -->")))
Assert-Equal '' (Get-QaResultTypeFromComments -Comments $markerOnly -Marker $marker -Issue $issue) 'marker-only 不算'

Write-Host '[5] 头里的 task 不是本 Issue 时不算'
$wrongTask = "<!-- agent-msg: QA_FAILED, task: #999, from: smoke-watcher, at: 2026-12-03T11:00:00Z -->`n<!-- $marker -->"
Assert-Equal '' (Get-QaResultTypeFromComments -Comments @((New-Comment $wrongTask)) -Marker $marker -Issue $issue) '别的 Issue 的头不算'

Write-Host '[6] 去重标记只认独占一行'
$dedupOwnLine = @((New-Comment ("正文`n<!-- $marker -->`n更多正文")))
Assert-Equal $true (Test-IssueMarkerInComments -Comments $dedupOwnLine -Marker $marker) '独占一行 → 已发送'
$dedupInline = @((New-Comment ("正文里顺带提到 <!-- $marker --> 但不在独立行")))
Assert-Equal $false (Test-IssueMarkerInComments -Comments $dedupInline -Marker $marker) '正文中间引用 → 不算'
$dedupQuoted = @((New-Comment ("`n> <!-- $marker -->")))
Assert-Equal $false (Test-IssueMarkerInComments -Comments $dedupQuoted -Marker $marker) '引用块 → 不算'

Write-Host '[7] 评论分页拉全（>100 条）'
$pageOne = @(1..100 | ForEach-Object { New-Comment "p1-$_" })
$pageTwo = @(1..2 | ForEach-Object { New-Comment "p2-$_" })
$script:calls = 0
$fetch = {
    param([int]$Page)
    $script:calls++
    if ($Page -eq 1) { return $pageOne }
    if ($Page -eq 2) { return $pageTwo }
    return @()
}
$all = @(Get-AllIssueComments -Issue $issue -FetchPage $fetch -PerPage 100)
Assert-Equal 102 $all.Count '两页合计 102 条'
Assert-Equal 2 $script:calls '只请求两页（第二页不足 100 即停）'

Write-Host '[8] 恰好整页 100 条时继续取下一页（不能停在第 1 页）'
$script:calls = 0
$fetchExact = {
    param([int]$Page)
    $script:calls++
    if ($Page -eq 1) { return @(1..100 | ForEach-Object { New-Comment "p1-$_" }) }
    return @()
}
$exact = @(Get-AllIssueComments -Issue $issue -FetchPage $fetchExact -PerPage 100)
Assert-Equal 100 $exact.Count '整页后空页终止'
Assert-Equal 2 $script:calls '整页时必须再请求一页确认结束'

Write-Host ''
if ($failures -gt 0) {
    Write-Host ("FAIL：{0} 条断言未通过" -f $failures) -ForegroundColor Red
    exit 1
}
Write-Host 'PASS：qa-writeback-state 行为测试全部通过' -ForegroundColor Green
exit 0
