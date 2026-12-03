# ---------------------------------------------------------------------------
# git-worktree-state.ps1 的行为测试（Issue #365）
# ---------------------------------------------------------------------------
# 覆盖三个必须成立的行为：
#   1. 纯 CRLF / LF 行尾差异不算「已跟踪改动」；
#   2. 真实内容改动（含「真实改动 + CRLF」）仍被判脏；
#   3. Set-GitCoreAutocrlfFalse 把仓库本地配置固定为 false 且幂等。
#
# 运行（任意目录）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy\tests\test-git-worktree-state.ps1
# ---------------------------------------------------------------------------
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$lib = Join-Path $PSScriptRoot '..\lib\git-worktree-state.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "找不到被测模块：$lib" }
. $lib

$failures = 0
function Assert-True {
    param([bool]$Condition, [string]$Name, [string]$Detail = '')
    if ($Condition) {
        Write-Host ("  ✓ {0}" -f $Name)
    } else {
        $script:failures++
        Write-Host ("  ✗ {0} {1}" -f $Name, $Detail)
    }
}

function Invoke-TestGit {
    param([string[]]$GitArgs)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $script:repo @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($code -ne 0) { throw "git $($GitArgs -join ' ') 失败：$($out -join ' | ')" }
    return (@($out) | ForEach-Object { "$_" })
}

function Write-RepoFile {
    param([string]$Name, [string]$Text)
    [IO.File]::WriteAllText((Join-Path $script:repo $Name), $Text, (New-Object System.Text.UTF8Encoding($false)))
}

$repo = Join-Path $env:TEMP ("olbr-eol-test-{0}" -f ([Guid]::NewGuid().ToString('N')))
New-Item -ItemType Directory -Force -Path $repo | Out-Null
try {
    Invoke-TestGit @('init', '--quiet') | Out-Null
    Invoke-TestGit @('config', 'user.email', 'test@example.invalid') | Out-Null
    Invoke-TestGit @('config', 'user.name', 'eol-test') | Out-Null
    Invoke-TestGit @('config', 'core.autocrlf', 'false') | Out-Null
    Write-RepoFile 'a.md' "line1`nline2`n"
    Write-RepoFile 'b.md' "b1`n"
    Invoke-TestGit @('add', '.') | Out-Null
    Invoke-TestGit @('commit', '--quiet', '-m', 'init') | Out-Null

    Write-Host '[1] 干净工作树'
    $clean = Get-TrackedChangePaths -Repo $repo
    Assert-True (-not $clean.Dirty) '干净树不判脏' ("Paths=" + ($clean.Paths -join ','))

    Write-Host '[2] 仅把换行改成 CRLF（autocrlf=false 视角）'
    Write-RepoFile 'a.md' "line1`r`nline2`r`n"
    $rawStatus = Invoke-TestGit @('status', '--porcelain', '--untracked-files=no')
    Assert-True ($rawStatus.Count -gt 0) '前提：git status 确实看到差异（否则用例无意义）' ("status=" + ($rawStatus -join ' | '))
    $eol = Get-TrackedChangePaths -Repo $repo
    Assert-True (-not $eol.Dirty) '纯 CRLF 差异不判脏' ("Paths=" + ($eol.Paths -join ','))
    Assert-True ($eol.EolNoise -ge 1) '记录到被忽略的行尾噪声数' ("EolNoise=" + $eol.EolNoise)

    Write-Host '[3] 真实内容改动'
    Write-RepoFile 'a.md' "line1`r`nline2`r`nline3`r`n"
    $real = Get-TrackedChangePaths -Repo $repo
    Assert-True ($real.Dirty) '真实改动判脏'
    Assert-True ($real.Paths -contains 'a.md') '路径包含 a.md' ("Paths=" + ($real.Paths -join ','))

    Write-Host '[4] 暂存区的真实改动'
    Invoke-TestGit @('checkout', '--', 'a.md') | Out-Null
    Write-RepoFile 'b.md' "b1`nb2`n"
    Invoke-TestGit @('add', 'b.md') | Out-Null
    $staged = Get-TrackedChangePaths -Repo $repo
    Assert-True ($staged.Dirty) '暂存区改动判脏'
    Assert-True ($staged.Paths -contains 'b.md') '路径包含 b.md' ("Paths=" + ($staged.Paths -join ','))
    Invoke-TestGit @('reset', '--hard', 'HEAD') | Out-Null

    Write-Host '[5] 系统 git（core.autocrlf=true）checkout 出的 CRLF，换另一套 git 判脏'
    Invoke-TestGit @('config', 'core.autocrlf', 'true') | Out-Null
    # 用 autocrlf=true 重新检出，模拟计划任务里的系统 git。
    Invoke-TestGit @('checkout', '--force', '--', '.') | Out-Null
    Invoke-TestGit @('config', 'core.autocrlf', 'false') | Out-Null
    $foreign = Get-TrackedChangePaths -Repo $repo
    Assert-True (-not $foreign.Dirty) '另一套 git 看到 CRLF 时也不判脏' ("Paths=" + ($foreign.Paths -join ','))

    Write-Host '[6] Set-GitCoreAutocrlfFalse 幂等'
    Invoke-TestGit @('config', 'core.autocrlf', 'true') | Out-Null
    $changed = Set-GitCoreAutocrlfFalse -Repo $repo
    Assert-True $changed '首次调用报告已修改'
    $valueLines = @(Invoke-TestGit @('config', '--local', '--get', 'core.autocrlf'))
    $value = $valueLines[0].Trim()
    Assert-True ($value -eq 'false') '配置已变为 false' ("value=$value")
    $again = Set-GitCoreAutocrlfFalse -Repo $repo
    Assert-True (-not $again) '再次调用不再修改（幂等）'
} finally {
    Remove-Item -LiteralPath $repo -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
if ($failures -gt 0) {
    Write-Host ("FAIL：{0} 条断言未通过" -f $failures) -ForegroundColor Red
    exit 1
}
Write-Host 'PASS：git-worktree-state 行为测试全部通过' -ForegroundColor Green
exit 0
