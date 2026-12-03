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
    param([string[]]$GitArgs, [string]$Repo = $script:repo)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $Repo @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($code -ne 0) { throw "git $($GitArgs -join ' ') 失败：$($out -join ' | ')" }
    return (@($out) | ForEach-Object { "$_" })
}

function Invoke-TestGitRaw {
    # 允许失败：用于断言「未修复前 checkout 必须被拒绝」。
    param([string[]]$GitArgs, [string]$Repo = $script:repo)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $Repo @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return @{ Exit = $code; Out = (@($out) | ForEach-Object { "$_" }) }
}

function Write-RepoFile {
    param([string]$Name, [string]$Text, [string]$Repo = $script:repo)
    [IO.File]::WriteAllText((Join-Path $Repo $Name), $Text, (New-Object System.Text.UTF8Encoding($false)))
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

    Write-Host '[7] Repair-EolOnlyWorktree 拒绝真实内容改动'
    Invoke-TestGit @('reset', '--hard', 'HEAD') | Out-Null
    Write-RepoFile 'a.md' "real change`n"
    $refused = $false
    try { $null = Repair-EolOnlyWorktree -Repo $repo } catch { $refused = $true }
    Assert-True $refused '真实改动时拒绝按行尾修复'
    Invoke-TestGit @('reset', '--hard', 'HEAD') | Out-Null

    Write-Host '[8] 端到端：CRLF 工作树 → 修复 → checkout 到目标提交'
    # #367 复审的阻塞场景：判定函数说「纯行尾、干净」，但紧接着的
    # `git checkout` 会被 git 拒绝。这里按脚本顺序完整复现。
    $repo2 = Join-Path $env:TEMP ("olbr-eol-e2e-{0}" -f ([Guid]::NewGuid().ToString('N')))
    New-Item -ItemType Directory -Force -Path $repo2 | Out-Null
    try {
        Invoke-TestGit @('init', '--quiet') -Repo $repo2 | Out-Null
        Invoke-TestGit @('config', 'user.email', 'test@example.invalid') -Repo $repo2 | Out-Null
        Invoke-TestGit @('config', 'user.name', 'eol-test') -Repo $repo2 | Out-Null
        Invoke-TestGit @('config', 'core.autocrlf', 'false') -Repo $repo2 | Out-Null
        Write-RepoFile 'f.txt' "one`n" -Repo $repo2
        Invoke-TestGit @('add', '.') -Repo $repo2 | Out-Null
        Invoke-TestGit @('commit', '--quiet', '-m', 'A') -Repo $repo2 | Out-Null
        $shaA = (@(Invoke-TestGit @('rev-parse', 'HEAD') -Repo $repo2))[0].Trim()
        Write-RepoFile 'f.txt' "two`n" -Repo $repo2
        Invoke-TestGit @('add', '.') -Repo $repo2 | Out-Null
        Invoke-TestGit @('commit', '--quiet', '-m', 'B') -Repo $repo2 | Out-Null
        $shaB = (@(Invoke-TestGit @('rev-parse', 'HEAD') -Repo $repo2))[0].Trim()

        Invoke-TestGit @('checkout', '--quiet', '--detach', $shaA) -Repo $repo2 | Out-Null
        Write-RepoFile 'f.txt' "one`r`n" -Repo $repo2   # 只改行尾
        $e2eTree = Get-TrackedChangePaths -Repo $repo2
        Assert-True (-not $e2eTree.Dirty) '判定：纯行尾差异不算脏'
        Assert-True ($e2eTree.Raw.Count -gt 0) '现场：git status 仍报已修改'

        $before = Invoke-TestGitRaw @('checkout', '--quiet', '--detach', $shaB) -Repo $repo2
        Assert-True ($before.Exit -ne 0) '未修复前 checkout 被 git 拒绝（复现阻塞）'

        $repair = Repair-EolOnlyWorktree -Repo $repo2
        Assert-True ($repair.Repaired) '修复函数从索引重写了工作树'
        $after = Invoke-TestGitRaw @('checkout', '--quiet', '--detach', $shaB) -Repo $repo2
        Assert-True ($after.Exit -eq 0) '修复后 checkout 成功' ($after.Out -join ' | ')

        $left = @(Invoke-TestGit @('status', '--porcelain', '--untracked-files=no') -Repo $repo2)
        Assert-True ($left.Count -eq 0) '更新后工作树干净' (($left | Select-Object -First 3) -join ' | ')
        $content = [IO.File]::ReadAllText((Join-Path $repo2 'f.txt'))
        Assert-True ($content -match 'two') '已到目标提交的内容'
    } finally {
        Remove-Item -LiteralPath $repo2 -Recurse -Force -ErrorAction SilentlyContinue
    }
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
