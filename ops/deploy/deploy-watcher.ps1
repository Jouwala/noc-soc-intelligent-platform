<#
  deploy-watcher.ps1 —— 生产自动发布 Worker（无人值守，2026-12-28）
  ============================================================================
  触发：本机计划任务 OLBR_DeployWatcher 每分钟跑一次 -Once（忽略重叠）；
        也可手工执行 -Once -DryRun 查看将要发布什么。
  做什么：轮询 platform/main；发现已合入的新 commit 后，按序执行
        预检（分支 / 祖先 / 不覆盖脏文件）→ ff-only 合入 → 构建受影响前端
        → 迁移（仅改动 alembic 时）→ 同步根导航页 → 重启生产栈 → 健康检查。
        任一环节失败或健康检查不过：自动回滚到上一个成功 commit（git reset --keep
        保留无关脏文件）、重建旧前端、再次重启并自检；写入状态与日志。
  安全：只用生产根 D:\02_olbr_portal（PRODUCTION.flag 且无 ISOLATED_COPY.flag）；
        不 reset --hard、不丢弃工作树里的未提交改动；发布锁防重入。
  统计/状态：TMP\deploy-watcher-state.json、deploy-watcher.log、deploy-history.jsonl。
#>
[CmdletBinding()]
param(
    [switch]$Once,
    [switch]$DryRun,
    [string]$Remote = 'platform',
    [string]$Branch = 'main',
    [int]$FetchTimeoutSec = 60,
    [int]$FetchAttempts = 2,
    [int]$BuildTimeoutSec = 420,
    [int]$RestartTimeoutSec = 900,
    [int]$VerifyTimeoutSec = 240,
    [int]$PollSeconds = 60,
    [int]$RunnerSyncAlertAfter = 3,
    # 人工确认问题已处理后，显式重试同一个失败过的 target（计划任务默认不带此开关）。
    [switch]$RetryFailed
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (-not (Test-Path -LiteralPath (Join-Path $Root 'PRODUCTION.flag'))) { throw "拒绝执行：$Root 缺 PRODUCTION.flag，不是生产根。" }
if (Test-Path -LiteralPath (Join-Path $Root 'ISOLATED_COPY.flag')) { throw "拒绝执行：$Root 是隔离副本（有 ISOLATED_COPY.flag）。" }
$TmpDir = Join-Path $Root 'TMP'
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null
$StateFile = Join-Path $TmpDir 'deploy-watcher-state.json'
$LockPath = Join-Path $TmpDir 'deploy.lock'
$LogFile = Join-Path $TmpDir 'deploy-watcher.log'
$HistoryFile = Join-Path $TmpDir 'deploy-history.jsonl'
$PsExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

$ProcessTimeoutLib = Join-Path $PSScriptRoot 'lib\process-timeout.ps1'
if (-not (Test-Path -LiteralPath $ProcessTimeoutLib)) { throw "缺少硬超时执行模块：$ProcessTimeoutLib" }
. $ProcessTimeoutLib
function Write-DeployLog {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    try {
        if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt 5MB)) {
            Move-Item -LiteralPath $LogFile -Destination ($LogFile + '.1') -Force -ErrorAction SilentlyContinue
        }
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch { }
    Write-Host $line
}
function Get-DeployState {
    $s = @{
        deployedSha = ''; lastAttemptSha = ''; status = 'idle'; reason = ''; updatedAt = ''
        pendingRunnerSync = '0'; failedSha = ''; inflightChanged = ''; inflightPrev = ''
        runnerSyncFailures = '0'
    }
    if (Test-Path -LiteralPath $StateFile) {
        try {
            $raw = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
            foreach ($k in @('deployedSha', 'lastAttemptSha', 'status', 'reason', 'updatedAt', 'pendingRunnerSync', 'failedSha', 'inflightChanged', 'inflightPrev', 'runnerSyncFailures')) {
                if ($null -ne $raw.$k) { $s[$k] = [string]$raw.$k }
            }
        } catch { }
    }
    return $s
}
function Save-DeployState {
    param([hashtable]$State)
    $State['updatedAt'] = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    ($State | ConvertTo-Json -Depth 4) | Out-File -LiteralPath $StateFile -Encoding UTF8
}
function Add-DeployHistory {
    param([hashtable]$Entry)
    try { (($Entry | ConvertTo-Json -Compress -Depth 4) + "`n") | Add-Content -LiteralPath $HistoryFile -Encoding UTF8 } catch { }
}
function Invoke-GitLocal {
    param([string[]]$GitArgs, [int]$TimeoutSec = 30)
    return Invoke-ProcessWithTimeout -FilePath 'git' -ArgumentList (@('-C', $Root) + $GitArgs) -TimeoutSec $TimeoutSec -Environment @{ GIT_TERMINAL_PROMPT = '0'; GCM_INTERACTIVE = 'never' }
}
function Enter-DeployLock {
    if (Test-Path -LiteralPath $LockPath) {
        $infoText = ''
        try { $infoText = [IO.File]::ReadAllText($LockPath).Trim() } catch { }
        $ownerPid = 0
        if ($infoText -match 'pid=(\d+)') { $ownerPid = [int]$Matches[1] }
        if ($ownerPid -gt 0) {
            $p = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
            if ($p -and ("$($p.CommandLine)" -match 'deploy-watcher\.ps1')) { return $false }
        }
        $stale = Join-Path $TmpDir ("deploy.lock.stale.{0}" -f (Get-Date -Format 'yyyyMMddHHmmssfff'))
        try { Move-Item -LiteralPath $LockPath -Destination $stale -Force -ErrorAction Stop } catch { return $false }
        Write-DeployLog "清理残留发布锁（owner pid=$ownerPid 已不在）→ $stale"
    }
    try {
        $fs = [IO.File]::Open($LockPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
        $msg = "pid=$PID created=$(Get-Date -Format 'yyyy-MM-ddTHH:mm:ss')"
        $bytes = [Text.Encoding]::UTF8.GetBytes($msg)
        $fs.Write($bytes, 0, $bytes.Length); $fs.Flush()
        $script:DeployLockStream = $fs
        return $true
    } catch [System.IO.IOException] { return $false }
}
function Exit-DeployLock {
    try { if ($script:DeployLockStream) { $script:DeployLockStream.Close(); $script:DeployLockStream.Dispose() } } catch { }
    $script:DeployLockStream = $null
    if (Test-Path -LiteralPath $LockPath) {
        try {
            $t = [IO.File]::ReadAllText($LockPath)
            if ($t -match "pid=$PID\b") { Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue }
        } catch { }
    }
}
function Get-RemoteHead {
    for ($i = 1; $i -le $FetchAttempts; $i++) {
        $r = Invoke-GitLocal -GitArgs @('ls-remote', $Remote, ("refs/heads/{0}" -f $Branch)) -TimeoutSec $FetchTimeoutSec
        if (-not $r.TimedOut -and $r.ExitCode -eq 0) {
            $m = [regex]::Match($r.StdOut, '(?m)^([0-9a-f]{40})\s')
            if ($m.Success) { return $m.Groups[1].Value }
        }
        Write-DeployLog "git ls-remote $Remote $Branch 失败（第 $i/$FetchAttempts 次，exit=$($r.ExitCode) timedOut=$($r.TimedOut)）"
        if ($i -lt $FetchAttempts) { Start-Sleep -Seconds (5 * $i) }
    }
    return ''
}
function Test-ProductionHealthy {
    # 用本机回环地址实测；只用默认凭据/无凭据可访问的端点，不读任何密码。
    $checks = @(
        @{ Url = 'http://127.0.0.1:7038/api/health'; MustMatch = '"status":"ok"' },
        @{ Url = 'http://127.0.0.1:7090/myapp/'; MustMatch = '' },
        @{ Url = 'http://127.0.0.1:9267/uniplam/'; MustMatch = '' },
        @{ Url = 'http://127.0.0.1:9269/health'; MustMatch = '"ok":true' },
        @{ Url = 'http://127.0.0.1/'; MustMatch = '' }
    )
    foreach ($c in $checks) {
        try {
            $resp = Invoke-WebRequest -Uri $c.Url -UseBasicParsing -TimeoutSec 10
            if ($resp.StatusCode -lt 200 -or $resp.StatusCode -ge 500) { return $false }
            if ($c.MustMatch -and ($resp.Content -notmatch [regex]::Escape($c.MustMatch))) { return $false }
        } catch { return $false }
    }
    return $true
}
function Wait-ProductionHealthy {
    param([int]$TimeoutSec)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-ProductionHealthy) { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}
function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory, [int]$TimeoutSec, [string]$Label)
    Write-DeployLog "执行 $Label：$FilePath $($Arguments -join ' ')"
    $r = Invoke-ProcessWithTimeout -FilePath $FilePath -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory -TimeoutSec $TimeoutSec
    if ($r.TimedOut -or $r.ExitCode -ne 0) {
        $tail = (($r.StdOut + "`n" + $r.StdErr).Trim())
        if ($tail.Length -gt 1200) { $tail = $tail.Substring($tail.Length - 1200) }
        throw "$Label 失败（exit=$($r.ExitCode) timedOut=$($r.TimedOut) duration=$($r.DurationSec)s）：$tail"
    }
    return $r
}
function Sync-RootNav {
    $src = Join-Path $Root 'ops\deploy\root-nav\index.html'
    $dst = Join-Path $Root 'nginx-1.28.0\html\index.html'
    if (-not (Test-Path -LiteralPath $src)) { return }
    if (-not (Test-Path -LiteralPath $dst)) { Copy-Item -LiteralPath $src -Destination $dst -Force; Write-DeployLog '根导航页首次写入 nginx/html/index.html'; return }
    $h1 = (Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash
    $h2 = (Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash
    if ($h1 -eq $h2) { return }
    $bak = $dst + '.bak_auto_' + (Get-Date -Format 'yyyyMMdd_HHmmss')
    Copy-Item -LiteralPath $dst -Destination $bak -Force
    Copy-Item -LiteralPath $src -Destination $dst -Force
    Write-DeployLog "根导航页已同步（备份 $bak）"
}
function Invoke-HealthOrThrow {
    param([string]$Stage)
    if (-not (Wait-ProductionHealthy -TimeoutSec $VerifyTimeoutSec)) {
        throw "$Stage 后生产健康检查 ${VerifyTimeoutSec}s 内未通过"
    }
}
function Invoke-RunnerSync {
    # 生产 ops/deploy/smoke*/ops/smoke 变更合入后，同步 .smoke 检出并重启 smoke-watcher；
    # .smoke 正忙（有活动 pid 的 smoke.lock）时不抢占；残留锁（pid 已死）自动改名清理，
    # 避免一次崩溃留下的锁永久挡住 runner 同步。
    $smokeLock = Join-Path $Root '.smoke\TMP\smoke.lock'
    if (Test-Path -LiteralPath $smokeLock) {
        $lockText = ''
        try { $lockText = [IO.File]::ReadAllText($smokeLock).Trim() } catch { }
        $ownerPid = 0
        if ($lockText -match 'pid=(\d+)') { $ownerPid = [int]$Matches[1] }
        $ownerAlive = $false
        if ($ownerPid -gt 0) {
            $op = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
            if ($op -and ("$($op.CommandLine)" -match 'smoke-watcher\.ps1|smoke-local\.ps1|ops\\smoke\\smoke\.ps1')) { $ownerAlive = $true }
        }
        if ($ownerAlive) { Write-DeployLog "runner 同步待命：.smoke 正在冒烟（smoke.lock pid=$ownerPid 存活）"; return @{ Ok = $false; Busy = $true } }
        $staleLock = $smokeLock + '.stale.' + (Get-Date -Format 'yyyyMMddHHmmssfff')
        try { Move-Item -LiteralPath $smokeLock -Destination $staleLock -Force -ErrorAction Stop; Write-DeployLog "清理 .smoke 残留锁（owner pid=$ownerPid 已不在）→ $staleLock" }
        catch { Write-DeployLog "清理 .smoke 残留锁失败：$($_.Exception.Message)"; return @{ Ok = $false; Busy = $false } }
    }
    try {
        [void](Invoke-Checked -FilePath $PsExe -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root 'ops\deploy\maintain-smoke-runner.ps1'), '-Apply', '-Daily', '-Quiet') -WorkingDirectory $Root -TimeoutSec 300 -Label '同步 .smoke runner 到 main')
        # 重载必须在 .smoke 副本里运行（install 会校验 .smoke-runner；根的旧脚本退出码曾吞错导致未替换旧 watcher）
        [void](Invoke-Checked -FilePath $PsExe -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Root '.smoke\ops\deploy\smoke-reload-watcher.ps1')) -WorkingDirectory (Join-Path $Root '.smoke') -TimeoutSec 180 -Label '重载 smoke-watcher')
        return @{ Ok = $true; Busy = $false }
    } catch {
        Write-DeployLog "runner 同步/重载失败（下轮重试）：$($_.Exception.Message)"
        return @{ Ok = $false; Busy = $false }
    }
}
function Set-DeployAlert {
    param([string]$Message)
    try { Set-Content -LiteralPath (Join-Path $TmpDir 'deploy-watcher-ALERT.txt') -Value ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message) -Encoding UTF8 } catch { }
    Write-DeployLog "ALERT: $Message"
}
function Clear-DeployAlert {
    try { Remove-Item -LiteralPath (Join-Path $TmpDir 'deploy-watcher-ALERT.txt') -Force -ErrorAction SilentlyContinue } catch { }
}
function Clear-RunnerSyncAlert {
    # 只清属于 runner 同步的告警，不误清发布失败/依赖阻断等其他告警。
    $f = Join-Path $TmpDir 'deploy-watcher-ALERT.txt'
    if (-not (Test-Path -LiteralPath $f)) { return }
    try { if ((Get-Content -LiteralPath $f -Raw) -match 'runner 同步') { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } } catch { }
}
function Update-RunnerSyncAfterDeploy {
    param([hashtable]$State, [string[]]$Changed)
    $needed = @($Changed | Where-Object { $_ -like 'ops/deploy/smoke-*.ps1' -or $_ -eq 'ops/deploy/start_all.ps1' -or $_ -like 'ops/deploy/lib/*' -or $_ -like 'ops/smoke/*' -or $_ -eq 'ops/deploy/maintain-smoke-runner.ps1' }).Count -gt 0
    if (-not $needed) { $State.pendingRunnerSync = '0'; $State.runnerSyncFailures = '0'; return }
    $sync = Invoke-RunnerSync
    if ($sync.Ok) { $State.pendingRunnerSync = '0'; $State.runnerSyncFailures = '0'; Clear-RunnerSyncAlert; return }
    $State.pendingRunnerSync = '1'
    if ($sync.Busy) { return }
    $fc = 0; [void][int]::TryParse("$($State.runnerSyncFailures)", [ref]$fc); $fc++
    $State.runnerSyncFailures = "$fc"
    if ($fc -ge $RunnerSyncAlertAfter) {
        Set-DeployAlert "runner 同步连续失败 $fc 次（.smoke 仍可能是旧版本）；不阻塞生产发布。请检查 TMP\deploy-watcher.log 与 .smoke\TMP\smoke-maintenance.log。"
    } else { Write-DeployLog "runner 同步暂未完成（第 $fc 次；不阻塞生产发布），下轮重试" }
}
function Get-BlockedDependencyChanges {
    param([string[]]$Changed)
    return @($Changed | Where-Object {
        $_ -match '(^|/)(package\.json|package-lock\.json|pnpm-lock\.yaml|yarn\.lock)$' -or $_ -match '(^|/)requirements[^/]*\.txt$'
    })
}
function Invoke-PostMergeDeploy {
    # 合入/恢复共用：构建受影响前端 → 迁移 → 根导航 → 重启 → 四项健康实测。
    # 先置位 touched 标志：即使构建中途失败，回滚也要重建旧前端。
    param([string[]]$Changed)
    $changedArr = @($Changed | Where-Object { $_ })
    $feChanged = @($changedArr | Where-Object { $_ -like 'apps/my_app/frontend/*' }).Count -gt 0
    $portalChanged = @($changedArr | Where-Object { $_ -like 'apps/portal/*' -and $_ -notlike 'apps/portal/docs/*' -and $_ -notlike 'apps/portal/TMP/*' }).Count -gt 0
    $botChanged = @($changedArr | Where-Object { $_ -like 'apps/whatsapp-kb-bot/*' }).Count -gt 0
    $hasMigration = @($changedArr | Where-Object { $_ -like 'apps/my_app/alembic/versions/*' }).Count -gt 0
    $script:DeployDidFe = $feChanged
    $script:DeployDidPortal = $portalChanged
    if ($feChanged) {
        [void](Invoke-Checked -FilePath $env:ComSpec -Arguments @('/c', 'npm run build') -WorkingDirectory (Join-Path $Root 'apps\my_app\frontend') -TimeoutSec $BuildTimeoutSec -Label '重建 my_app 前端')
    }
    if ($portalChanged) {
        [void](Invoke-Checked -FilePath $env:ComSpec -Arguments @('/c', 'npm run build') -WorkingDirectory (Join-Path $Root 'apps\portal') -TimeoutSec $BuildTimeoutSec -Label '重建门户前端')
    }
    if ($hasMigration) {
        [void](Invoke-Checked -FilePath 'python.exe' -Arguments @('-m', 'alembic', 'upgrade', 'head') -WorkingDirectory (Join-Path $Root 'apps\my_app') -TimeoutSec 600 -Label '生产库 alembic upgrade head')
    }
    Sync-RootNav
    # 生产栈重启取宽口径：apps/ 下任一运行时（my_app/portal/eflow/agent-worker/control-plane/bot 等）
    # 或 nginx 配置/portal-ctl 变更都重启；宁可贵几十秒，也不留下“合并了但旧进程还在跑”。
    $needsRestart = @($changedArr | Where-Object { $_ -like 'apps/*' -or $_ -like 'nginx-1.28.0/conf/*' -or $_ -eq 'ops/deploy/portal-ctl.ps1' }).Count -gt 0
    if ($needsRestart -or $hasMigration) {
        $ctl = Join-Path $Root 'ops\deploy\portal-ctl.ps1'
        [void](Invoke-Checked -FilePath $PsExe -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ctl, '-Action', 'restart') -WorkingDirectory $Root -TimeoutSec $RestartTimeoutSec -Label '重启生产栈')
        $script:DeployRestarted = $true
    } else { $script:DeployRestarted = $false }
    Invoke-HealthOrThrow -Stage '发布'
    return @{ FeChanged = $feChanged; PortalChanged = $portalChanged; BotChanged = $botChanged; HasMigration = $hasMigration; Restarted = $script:DeployRestarted }
}
function Restore-Previous {
    # 回滚：绝不 reset --hard；--keep 会保留无关的本地脏文件，若会覆盖则自身拒绝。
    param([string]$PrevSha, [bool]$RebuildFe, [bool]$RebuildPortal)
    Write-DeployLog "开始回滚到 $PrevSha"
    $rb = Invoke-GitLocal -GitArgs @('reset', '--keep', $PrevSha) -TimeoutSec 60
    if ($rb.ExitCode -ne 0) {
        Write-DeployLog "回滚 git reset --keep 失败（exit=$($rb.ExitCode)）：$($rb.StdErr.Trim())"
        return $false
    }
    try {
        if ($RebuildFe) { [void](Invoke-Checked -FilePath $env:ComSpec -Arguments @('/c', 'npm run build') -WorkingDirectory (Join-Path $Root 'apps\my_app\frontend') -TimeoutSec $BuildTimeoutSec -Label '回滚后重建 my_app 前端') }
        if ($RebuildPortal) { [void](Invoke-Checked -FilePath $env:ComSpec -Arguments @('/c', 'npm run build') -WorkingDirectory (Join-Path $Root 'apps\portal') -TimeoutSec $BuildTimeoutSec -Label '回滚后重建门户前端') }
        Sync-RootNav
        $ctl = Join-Path $Root 'ops\deploy\portal-ctl.ps1'
        [void](Invoke-Checked -FilePath $PsExe -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ctl, '-Action', 'restart') -WorkingDirectory $Root -TimeoutSec $RestartTimeoutSec -Label '回滚后重启生产栈')
        if (Wait-ProductionHealthy -TimeoutSec $VerifyTimeoutSec) { Write-DeployLog "回滚完成，生产恢复健康（$PrevSha）"; return $true }
        Write-DeployLog '回滚后健康检查仍未通过——需要人工介入（TMP\deploy-watcher.log）'
        return $false
    } catch {
        Write-DeployLog "回滚过程失败：$($_.Exception.Message)"
        return $false
    }
}
function Invoke-DeployCycle {
    $state = Get-DeployState
    $headR = Invoke-GitLocal -GitArgs @('rev-parse', 'HEAD') -TimeoutSec 20
    if ($headR.ExitCode -ne 0) { Write-DeployLog '无法读生产 HEAD，跳过本轮'; return }
    $head = $headR.StdOut.Trim()
    $branchR = Invoke-GitLocal -GitArgs @('rev-parse', '--abbrev-ref', 'HEAD') -TimeoutSec 20
    $curBranch = $branchR.StdOut.Trim()

    # 首次运行：把当前生产 HEAD 记为已部署基线，不重放历史。
    if (-not $state.deployedSha) {
        $state.deployedSha = $head; $state.status = 'baseline'; $state.reason = '首次运行：以当前生产 HEAD 为基线'
        Save-DeployState $state
        Write-DeployLog "首次运行：基线 deployedSha=$($head.Substring(0,8))"
        return
    }
    # 回滚失败是最高级阻断：绝不能走“按现场 HEAD 校准”把坏版本当基线。持续报警直到人工处理。
    if ($state.status -eq 'rollback-failed') {
        Set-DeployAlert "CRITICAL 回滚失败状态保持阻断：deployed=$($state.deployedSha.Substring(0,8))，现场 HEAD=$($head.Substring(0,8))；不会自动校准或重试。请检查 TMP\deploy-watcher.log 并人工修复。"
        return
    }
    if ($state.pendingRunnerSync -eq '1') {
        # runner 同步是旁路维护：.smoke 正忙不计数（冒烟本就超过 3 分钟），真失败才计数并报警；
        # 两者都不阻塞生产发布。成功时只清 runner 自己的告警。
        $sync = Invoke-RunnerSync
        if ($sync.Ok) {
            $state.pendingRunnerSync = '0'; $state.runnerSyncFailures = '0'; Clear-RunnerSyncAlert; Save-DeployState $state
            Write-DeployLog '待办的 .smoke runner 同步完成'
        } elseif ($sync.Busy) {
            Write-DeployLog 'runner 同步暂待 .smoke 冒烟结束（忙碌不计数、不阻塞生产发布）'
        } else {
            $fc = 0; [void][int]::TryParse("$($state.runnerSyncFailures)", [ref]$fc); $fc++
            $state.runnerSyncFailures = "$fc"; Save-DeployState $state
            if ($fc -ge $RunnerSyncAlertAfter) {
                Set-DeployAlert "runner 同步连续失败 $fc 次（.smoke 仍可能是旧版本）；不阻塞生产发布。请检查 TMP\deploy-watcher.log 与 .smoke\TMP\smoke-maintenance.log。"
            } else {
                Write-DeployLog "runner 同步暂未完成（第 $fc 次；不阻塞生产发布），下轮重试"
            }
        }
    }
    # 外部手工部署 / 中断发布恢复。
    if ($head -ne $state.deployedSha) {
        if ($state.status -eq 'deploying' -and $state.lastAttemptSha -eq $head) {
            $prev = $state.deployedSha
            if ($state.inflightPrev) { $prev = $state.inflightPrev }
            $changedRec = @("$($state.inflightChanged)" -split "`n" | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
            Write-DeployLog "发现中断的发布 $($head.Substring(0,8))（prev=$($prev.Substring(0,8))，$($changedRec.Count) 个改动）：重跑构建/迁移/重启/实测，不直接记成功"
            $script:DeployDidFe = $false; $script:DeployDidPortal = $false
            try {
                if ($curBranch -ne 'main') { throw "中断恢复时生产根不在 main（$curBranch）" }
                $recInfo = Invoke-PostMergeDeploy -Changed $changedRec
                $state.deployedSha = $head; $state.lastAttemptSha = $head; $state.failedSha = ''
                $state.status = 'recovered'; $state.reason = '中断发布已重跑构建/重启并实测通过'
                $state.inflightChanged = ''; $state.inflightPrev = ''
                Clear-DeployAlert
                Update-RunnerSyncAfterDeploy -State $state -Changed $changedRec
                Save-DeployState $state
                Add-DeployHistory @{ at = $state.updatedAt; sha = $head; prev = $prev; status = 'recovered'; changed = $changedRec.Count }
                Write-DeployLog "崩溃恢复完成：$($head.Substring(0,8)) 已重建/重启并健康"
            } catch {
                $err = $_.Exception.Message
                Write-DeployLog "中断恢复失败：$err"
                $rbOk = Restore-Previous -PrevSha $prev -RebuildFe $script:DeployDidFe -RebuildPortal $script:DeployDidPortal
                $state.deployedSha = $prev; $state.failedSha = $head
                $state.inflightChanged = ''; $state.inflightPrev = ''; $state.reason = $err
                if ($rbOk) {
                    $state.status = 'rolled-back'
                    Save-DeployState $state
                    Set-DeployAlert "中断恢复失败，已回滚到 $($prev.Substring(0,8))；失败 target $($head.Substring(0,8)) 不再自动重试，需新 commit 或人工确认后 -RetryFailed。"
                } else {
                    $state.status = 'rollback-failed'
                    Save-DeployState $state
                    Set-DeployAlert "CRITICAL 中断恢复与回滚均失败：现场 HEAD=$($head.Substring(0,8))，上个成功=$($prev.Substring(0,8))。保持阻断并持续报警，需人工修复。"
                }
                Add-DeployHistory @{ at = $state.updatedAt; sha = $head; prev = $prev; status = $state.status; error = $err }
            }
        } else {
            Write-DeployLog "当前 HEAD $($head.Substring(0,8)) 与状态记录 $($state.deployedSha.Substring(0,8)) 不同，按现场 HEAD 校准基线（可能为人工变更）。"
            $state.deployedSha = $head; $state.failedSha = ''; $state.status = 'reconciled'; $state.reason = '按现场 HEAD 校准'
            Save-DeployState $state
        }
        return
    }
    if ($curBranch -ne 'main') { $state.status = 'blocked'; $state.reason = "生产根不在 main（$curBranch）"; Save-DeployState $state; Write-DeployLog $state.reason; return }

    $remoteHead = Get-RemoteHead
    if (-not $remoteHead) { return }
    if ($remoteHead -eq $state.deployedSha) { return }
    # 同一 target 失败抑制：停在该 sha，不每分钟重试；等新 commit 或人工 -RetryFailed。
    if ($state.failedSha -and ($state.failedSha -eq $remoteHead) -and (-not $RetryFailed)) { return }
    if ($RetryFailed -and $state.failedSha -and ($state.failedSha -eq $remoteHead)) {
        Write-DeployLog "人工 -RetryFailed：重试此前失败的 target $($remoteHead.Substring(0,8))"
        $state.failedSha = ''; Save-DeployState $state; Clear-DeployAlert
    }

    Write-DeployLog "检测到 main 更新：$($state.deployedSha.Substring(0,8)) → $($remoteHead.Substring(0,8))"
    $refspec = ("refs/heads/{0}:refs/remotes/{1}/{0}" -f $Branch, $Remote)
    $fetchOk = $false
    for ($i = 1; $i -le $FetchAttempts; $i++) {
        $fr = Invoke-GitLocal -GitArgs @('fetch', '--no-tags', $Remote, $refspec) -TimeoutSec $FetchTimeoutSec
        if (-not $fr.TimedOut -and $fr.ExitCode -eq 0) { $fetchOk = $true; break }
        Write-DeployLog "git fetch 失败（第 $i/$FetchAttempts 次，exit=$($fr.ExitCode) timedOut=$($fr.TimedOut)）"
        if ($i -lt $FetchAttempts) { Start-Sleep -Seconds (5 * $i) }
    }
    if (-not $fetchOk) { Write-DeployLog 'fetch 失败，本轮跳过（不影响生产）'; return }
    $targetR = Invoke-GitLocal -GitArgs @('rev-parse', ("refs/remotes/{0}/{1}" -f $Remote, $Branch)) -TimeoutSec 20
    $target = $targetR.StdOut.Trim()
    if ($target -ne $remoteHead) { Write-DeployLog "fetch 后远端 ref（$($target.Substring(0,8))）与 ls-remote（$($remoteHead.Substring(0,8))）不一致，下轮再试"; return }
    if ($state.failedSha -and ($state.failedSha -eq $target) -and (-not $RetryFailed)) { return }

    $anc = Invoke-GitLocal -GitArgs @('merge-base', '--is-ancestor', $state.deployedSha, $target) -TimeoutSec 30
    if ($anc.ExitCode -ne 0) { $state.status = 'blocked'; $state.reason = "main 非快进（$($state.deployedSha.Substring(0,8)) 不是 $($target.Substring(0,8)) 的祖先），拒绝强推"; Save-DeployState $state; Write-DeployLog $state.reason; return }
    $changedR = Invoke-GitLocal -GitArgs @('diff', '--name-only', ("{0}..{1}" -f $state.deployedSha, $target)) -TimeoutSec 30
    $changed = @($changedR.StdOut -split "`r?`n" | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
    $deps = @(Get-BlockedDependencyChanges -Changed $changed)
    if ($deps.Count -gt 0) {
        $msg = "本次目标改动含依赖清单（$($deps -join ', ')），自动安装依赖未纳入 v1 安全回滚；按策略阻断整次发布（不 merge、不重启）。请人工更新依赖后同步并清理状态。"
        $state.status = 'blocked'; $state.reason = $msg; Save-DeployState $state; Set-DeployAlert $msg; return
    }
    # 脏文件（含未跟踪）与本次目标改动有交集就拒绝，绝不覆盖在途工作。
    $dirtyR = Invoke-GitLocal -GitArgs @('status', '--porcelain', '--untracked-files=all') -TimeoutSec 30
    $dirty = @()
    foreach ($ln in @($dirtyR.StdOut -split "`r?`n")) {
        if ($ln.Length -gt 3) { $dirty += $ln.Substring(3).Trim().Trim('"') }
    }
    $overlap = @($changed | Where-Object { $dirty -contains $_ })
    if ($overlap.Count -gt 0) {
        $msg = "目标改动与生产树未提交/未跟踪文件重叠：$($overlap -join ', ')；拒绝自动部署"
        $state.status = 'blocked'; $state.reason = $msg; Save-DeployState $state; Set-DeployAlert $msg; return
    }
    if (-not (Test-ProductionHealthy)) {
        $msg = '发布前生产健康检查本就不通过；拒绝把新提交混入故障，先修好当前生产'
        $state.status = 'blocked'; $state.reason = $msg; Save-DeployState $state; Set-DeployAlert $msg; return
    }
    if ($DryRun) {
        Write-DeployLog ("[dry-run] 将发布 {0}，改动 {1} 个文件，脏文件不重叠：{2}" -f $target, $changed.Count, (($dirty | Select-Object -First 6) -join ', '))
        return
    }
    if (-not (Enter-DeployLock)) { Write-DeployLog '发布锁被占用，本轮跳过'; return }
    $started = Get-Date
    $prev = $state.deployedSha
    $state.status = 'deploying'; $state.lastAttemptSha = $target; $state.reason = ''
    $state.inflightChanged = ($changed -join "`n"); $state.inflightPrev = $prev
    Save-DeployState $state
    $script:DeployDidFe = $false; $script:DeployDidPortal = $false
    $merged = $false
    try {
        $mg = Invoke-GitLocal -GitArgs @('merge', '--ff-only', $target) -TimeoutSec 60
        if ($mg.ExitCode -ne 0) { throw "ff-only 合入失败：$($mg.StdErr.Trim()) $($mg.StdOut.Trim())" }
        $merged = $true
        $after = (Invoke-GitLocal -GitArgs @('rev-parse', 'HEAD') -TimeoutSec 20).StdOut.Trim()
        if ($after -ne $target) { throw "合入后 HEAD=$after 不是目标 $target" }

        $info = Invoke-PostMergeDeploy -Changed $changed
        $state.deployedSha = $target; $state.status = 'success'; $state.reason = ''; $state.failedSha = ''
        $state.inflightChanged = ''; $state.inflightPrev = ''
        Clear-DeployAlert
        Update-RunnerSyncAfterDeploy -State $state -Changed $changed
        Save-DeployState $state
        Add-DeployHistory @{ at = $state.updatedAt; sha = $target; prev = $prev; status = 'success'; changed = $changed.Count; seconds = [Math]::Round(((Get-Date) - $started).TotalSeconds, 1) }
        Write-DeployLog ("发布成功：{0}（{1} 个文件，{2}s；fe={3} portal={4} bot={5} migrate={6} restart={7}）" -f $target, $changed.Count, [Math]::Round(((Get-Date) - $started).TotalSeconds, 1), $info.FeChanged, $info.PortalChanged, $info.BotChanged, $info.HasMigration, $info.Restarted)
    } catch {
        $err = $_.Exception.Message
        Write-DeployLog "发布失败：$err"
        $rbOk = $false
        if ($merged) { $rbOk = Restore-Previous -PrevSha $prev -RebuildFe $script:DeployDidFe -RebuildPortal $script:DeployDidPortal }
        $state.deployedSha = $prev; $state.failedSha = $target
        $state.inflightChanged = ''; $state.inflightPrev = ''; $state.reason = $err
        if ($rbOk -or -not $merged) {
            $state.status = 'rolled-back'
            Save-DeployState $state
            Add-DeployHistory @{ at = $state.updatedAt; sha = $target; prev = $prev; status = $state.status; error = $err; seconds = [Math]::Round(((Get-Date) - $started).TotalSeconds, 1) }
            if ($merged) { Set-DeployAlert "发布 $target 失败并已回滚到 $prev；同一 sha 已停止自动重试，需新 commit 或人工修复后 -RetryFailed。" }
            else { Set-DeployAlert "ff-only 合入 $target 失败（未改生产）；同一 sha 已停止自动重试，需新 commit 或人工处理后 -RetryFailed。" }
        } else {
            $state.status = 'rollback-failed'
            Save-DeployState $state
            Add-DeployHistory @{ at = $state.updatedAt; sha = $target; prev = $prev; status = $state.status; error = $err; seconds = [Math]::Round(((Get-Date) - $started).TotalSeconds, 1) }
            Set-DeployAlert "CRITICAL 发布失败且回滚未恢复健康：target=$target prev=$prev。保持阻断并持续报警，不会自动校准；请检查 TMP\deploy-watcher.log 人工修复。"
        }
    } finally {
        Exit-DeployLock
    }
}

if ($Once) {
    Invoke-DeployCycle
} else {
    while ($true) {
        try { Invoke-DeployCycle } catch { Write-DeployLog "本轮异常：$($_.Exception.Message)" }
        Start-Sleep -Seconds $PollSeconds
    }
}
