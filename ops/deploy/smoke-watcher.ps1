<#
  smoke-watcher.ps1 — 项目内冒烟副本（.smoke）的轮询器（替代 Grok Routine 的触发 + 回写）
  ============================================================================
  Grok 链路原来是：CI 变绿 → agent-orchestrator POST webhook → Grok Routine
  在 D:\02 上 detached checkout 到 PR head → 跑冒烟 → 贴评论、打
  smoke-passed → auto-merge 合入。这条脚本把中间两步搬到本机：每 60 秒
  轮询 GitHub，看到 CI 已绿、且没有 smoke-passed 的 open PR，**先切到该
  PR 的 head**，再跑 smoke-local.ps1，贴回评论、通过才打标签。0 token。

  ⛔ 生产边界（2026-11-14 用户明确要求）
  ----------------------------------------
  D:\01_olbr_portal 是生产，**不许动它里面任何东西**。本脚本只在项目内
  冒烟副本（默认 <项目>\.smoke，由 ops\deploy\provision-smoke-runner.ps1
  生成）里工作；开头有硬守卫，根目录落在 D:\01 下面、或缺 .smoke-runner
  标记都直接拒绝执行。冒烟链路对 01 只剩一处只读用途：开跑前后看 80/443
  的 nginx 归属是否逐字未变，从不写入。

  触发条件（与 agent-orchestrator 的去重逻辑一致）：
    · PR open、非草稿、base 是 main；
    · 同一 head SHA 的 quality 工作流有一次 completed + success；
    · 该 PR 还没有绑定当前 head 的 smoke-passed 标签（绑定旧 head 的会被摘除重跑），也没有 do-not-merge；
    · 同一 head SHA 没被本机冒烟过（状态文件 TMP\smoke-watcher-state.json）。

  为什么要 checkout（2026-11-14 实测补上）
  ----------------------------------------
  smoke-local.ps1 会校验「当前 HEAD == -HeadSha」，不等就 exit 2 并拒绝冒烟。
  Grok 当年是自己 checkout 的；watcher 若不 checkout，每个 PR 都只会拿到
  一条「HEAD 不匹配」的失败回帖，auto-merge 永远等不到门禁。所以这里做
  和 Grok 同样的事：
    1. 先记住当前分支与 HEAD；
    2. git fetch <remote> pull/<N>/head，校验取到的就是 PR head；
    3. git checkout --detach <sha>；
    4. 跑冒烟；
    5. **finally 里一定切回原分支/原提交**（冒烟失败、脚本异常都恢复）。
  安全阀：工作树有**未提交的已跟踪改动**时不动它，跳过该 PR 等下一轮，
  绝不把别人的在途改动 checkout 掉。未跟踪文件（TMP、构建产物）不影响。

  标签与 head SHA 的绑定：贴标签前重新读一次 PR，head 变了就放弃本次
  结果、不贴标签，等下一轮对新 head 重跑。绝不给旧 head 的结果贴到新
  head 上（phase-0 评估里的 P1 风险）。

  QA 结果回写 Issue（TASK-06-A #48，协议第 6/7/8 类消息）：
  冒烟开始前给关联 Issue 打 state:qa-ready 并发 QA_STARTED；通过发
  QA_PASSED + state:qa-passed，失败发 QA_FAILED（结构化：PR、HEAD SHA、
  失败项、错误信息、报告入口）+ state:qa-failed。评论带去重标记
  （qa-started: / qa-result: pr-<N>-sha-<短SHA>），同一 (PR, SHA) 同一结论
  不重复发；同一 head 先失败、重跑通过（或反之）时补发新结论，以最新
  一条为准（#351 实测：环境项失败后重跑通过，旧去重键不含结果，把
  QA_PASSED 挡成「已存在」，协作方一直以为还在等重跑）。发前先查 Issue
  评论里有没有同标记，不依赖本机状态文件。

  预检拒绝（smoke-local 退出码 2）：02 端口被别的栈占住、HEAD 不匹配、
  冒烟锁冲突时，smoke-local 什么都没验证就退出。这类结果**不算通过也
  不算失败**：不贴评论、不打 smoke-passed、不写 failed 状态、不回写
  state:qa-failed，下一轮自动重试同一个 head（2026-11-16 修：旧实现把它
  当失败写进 failed，该 head 就永不再跑，Issue 被误打 qa-failed 并触发
  auto-fix，实测见 #100/#104）。

  smoke-passed 的 SHA 绑定（TASK-06-A #48，堵过期结果触发合并）：
  贴到 PR 的冒烟报告评论首行带机器可读标记
  <!-- smoke-result: pr-<N> sha-<40位SHA> result=passed|failed -->，
  auto-merge.yml 合并前独立核对最后一条 passed 标记的 SHA 是否等于 PR
  当前 head，对不上就跳过（不依赖本机进程在场）。若 PR 已有 smoke-passed
  但绑定的是旧 head（或查不到绑定），watcher 摘除过期标签并对新 head
  重跑冒烟，不再像以前那样见标签就永久跳过。

  Token：优先环境变量 SMOKE_GITHUB_TOKEN，其次 GITHUB_TOKEN / GH_TOKEN；
  都没有时回落到本机已登录的 `gh auth token`（token 只在进程内存里，
  不写文件、不进日志）。全部拿不到时直接退出，不猜、不裸奔。

  日志：同时写 stdout 与 TMP\smoke-watcher.log（超过 5MB 轮转为 .1）。
  单实例：TMP\smoke-watcher.pid 守护，发现已有活的 watcher 就直接退出。

  用法（在冒烟副本根目录，如 <项目>\.smoke）：
    powershell -NoProfile -File ops\deploy\smoke-watcher.ps1 -Once -DryRun
    powershell -NoProfile -File ops\deploy\smoke-watcher.ps1 -Once
    powershell -NoProfile -File ops\deploy\smoke-watcher.ps1 -OnlyPr 45 -Once
    powershell -NoProfile -File ops\deploy\smoke-watcher.ps1
  常驻：用 ops\deploy\install-smoke-watcher.ps1 注册计划任务
  （登录时自启 + 崩溃自动重启 + 已在跑就不再起第二个）。
#>
[CmdletBinding()]
param(
    [int]$PollSeconds = 60,
    [switch]$Once,
    [switch]$DryRun,
    [string]$Repo = 'Jouwala/noc-soc-intelligent-platform',
    [string]$Remote = 'platform',
    [int]$OnlyPr = 0,
    # 无人值守加固参数（2026-12-28）：fetch 硬超时/有限重试/退避、单次冒烟总时限、
    # 基础设施类失败的后台重试次数。默认值即生产策略，测试可用小值注入。
    [int]$FetchTimeoutSec = 60,
    [int]$FetchMaxAttempts = 3,
    [int]$SmokeTimeoutSec = 1800,
    [int]$InfraRetries = 2,
    [int]$RetryDelaySec = 20,
    [int]$InfraCooldownSec = 900
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$TmpDir = Join-Path $Root 'TMP'
$StateFile = Join-Path $TmpDir 'smoke-watcher-state.json'
$PidFile = Join-Path $TmpDir 'smoke-watcher.pid'
$LogFile = Join-Path $TmpDir 'smoke-watcher.log'
$SmokeScript = Join-Path $PSScriptRoot 'smoke-local.ps1'
$LockPath = Join-Path $TmpDir 'smoke.lock'
$script:WatcherLockOwned = $false
$script:WatcherLockStream = $null
$script:WatcherLastReportFile = ''

# 带硬超时/杀进程树的外部命令执行器（git fetch 与 smoke-local 共用）。
$ProcessTimeoutLib = Join-Path $PSScriptRoot 'lib\process-timeout.ps1'
if (-not (Test-Path -LiteralPath $ProcessTimeoutLib)) {
    throw "缺少硬超时执行模块：$ProcessTimeoutLib（runner 代码可能过旧，先更新 runner）"
}
. $ProcessTimeoutLib

$SmokeRetryLib = Join-Path $PSScriptRoot 'lib\smoke-retry.ps1'
if (-not (Test-Path -LiteralPath $SmokeRetryLib)) {
    throw "缺少冒烟失败分类模块：$SmokeRetryLib（runner 代码可能过旧，先更新 runner）"
}
. $SmokeRetryLib

# 工作树状态判定（行尾噪声不算在途改动）与 core.autocrlf 收敛，见 Issue #365。
$GitStateLib = Join-Path $PSScriptRoot 'lib\git-worktree-state.ps1'
if (-not (Test-Path -LiteralPath $GitStateLib)) {
    throw "缺少工作树判定模块：$GitStateLib（runner 代码可能过旧，先更新 runner）"
}
. $GitStateLib

# QA 回写状态判定（去重标记 / 上一轮结论 / 评论分页），见 Issue #364。
$QaStateLib = Join-Path $PSScriptRoot 'lib\qa-writeback-state.ps1'
if (-not (Test-Path -LiteralPath $QaStateLib)) {
    throw "缺少 QA 回写判定模块：$QaStateLib（runner 代码可能过旧，先更新 runner）"
}
. $QaStateLib

# ⛔ 生产边界硬守卫：宁可不动，也不许任何路径落到 D:\01 下面。
$ProductionRoot = 'D:\01_olbr_portal'
if ($Root.TrimEnd('\') -eq $ProductionRoot -or $Root -like ($ProductionRoot + '\*')) {
    throw "拒绝执行：推导出的根目录是 $Root，落在生产目录 $ProductionRoot 下面。本链路只在 D:\02_olbr_portal 隔离副本上跑。"
}
if (-not (Test-Path -LiteralPath (Join-Path $Root '.smoke-runner'))) {
    throw "拒绝执行：$Root 不是项目内冒烟副本（缺 .smoke-runner）。请先跑 ops\deploy\provision-smoke-runner.ps1 -Apply 生成 <项目>\.smoke。"
}
if (-not (Test-Path -LiteralPath (Join-Path $Root 'ISOLATED_COPY.flag'))) {
    throw '缺少 ISOLATED_COPY.flag，拒绝执行。'
}
if (-not (Test-Path -LiteralPath $SmokeScript)) { throw "找不到冒烟脚本：$SmokeScript" }

# ---------- token：环境变量优先，最后回落本机 gh 会话 ----------
$Token = $env:SMOKE_GITHUB_TOKEN
$TokenSource = 'SMOKE_GITHUB_TOKEN'
if (-not $Token) { $Token = $env:GITHUB_TOKEN; $TokenSource = 'GITHUB_TOKEN' }
if (-not $Token) { $Token = $env:GH_TOKEN; $TokenSource = 'GH_TOKEN' }
if (-not $Token) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $ghOut = (& gh auth token 2>$null | Select-Object -First 1)
        if ($ghOut -and ("$ghOut" -match '^gh[pousr]_')) {
            $Token = "$ghOut".Trim()
            $TokenSource = 'gh auth token'
        }
    } catch { } finally { $ErrorActionPreference = $prevEap }
}
if (-not $Token) { $TokenSource = 'none' }
if ((-not $Token) -and (-not $DryRun)) {
    throw '没有 GitHub token：请设置环境变量 SMOKE_GITHUB_TOKEN（细粒度 PAT，本仓库 Issues 读写即可），或先 gh auth login。'
}

function Write-WatchLog {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Write-Host $line
    try {
        if (Test-Path -LiteralPath $LogFile) {
            if ((Get-Item -LiteralPath $LogFile).Length -gt 5MB) {
                Move-Item -LiteralPath $LogFile -Destination ($LogFile + '.1') -Force -ErrorAction SilentlyContinue
            }
        }
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch { }
}

# 只记一次：避免常驻时每 60 秒重复写同一条「还没绿」
$script:SkipLogged = @{}
function Write-SkipOnce {
    param([string]$Key, [string]$Message)
    if ($script:SkipLogged.ContainsKey($Key)) { return }
    $script:SkipLogged[$Key] = $true
    Write-WatchLog $Message
}

function Invoke-GitHubApi {
    param([string]$Path, [string]$Method = 'GET', [object]$Body = $null)
    $headers = @{
        'Accept' = 'application/vnd.github+json'
        'User-Agent' = 'smoke-watcher'
    }
    if ($Token) { $headers['Authorization'] = "Bearer $Token" }
    $uri = "https://api.github.com$Path"
    if ($null -eq $Body) {
        return Invoke-RestMethod -Uri $uri -Method $Method -Headers $headers -TimeoutSec 60
    }

    # PS 5.1 的两个坑（2026-11-14 本机贴评论返回 400/422 实测）：
    # 1) 把 Get-Content -Raw 读出的字符串塞进 hashtable，ConvertTo-Json 会序列化成
    #    {"body":{"value":"..."}} —— body 变成对象，GitHub 判非法。必须显式 [string]。
    # 2) -Body 传字符串时 PS 5.1 按 ANSI 编码发，中文变 '?' —— 统一发 UTF-8 字节。
    $normalized = @{}
    if ($Body -is [hashtable]) {
        foreach ($k in $Body.Keys) {
            $v = $Body[$k]
            if ($v -is [string]) { $normalized[$k] = [string]$v } else { $normalized[$k] = $v }
        }
    } else {
        $normalized = $Body
    }
    $json = ($normalized | ConvertTo-Json -Depth 5 -Compress)
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    try {
        return Invoke-RestMethod -Uri $uri -Method $Method -Headers $headers -Body $bytes -ContentType 'application/json; charset=utf-8' -TimeoutSec 60
    } catch {
        # 把 GitHub 返回的错误体带出来：否则日志里只有 (400) Bad Request，没法查。
        $detail = $_.Exception.Message
        try {
            $resp = $_.Exception.Response
            if ($resp) {
                $sr = New-Object IO.StreamReader($resp.GetResponseStream())
                $detail = $detail + ' | ' + $sr.ReadToEnd()
            }
        } catch { }
        throw ("GitHub API $Method $Path 失败：" + $detail)
    }
}

function Invoke-Git {
    param([string[]]$GitArgs)
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $Root @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prevEap }
    $text = (@($out) | ForEach-Object { "$_" }) -join "`n"
    return @{ Exit = $code; Out = $text.Trim() }
}

function Invoke-GitTimed {
    # 无人值守：git fetch 走带硬超时的子进程，超时杀整棵进程树；有限重试后返回失败，
    # 由调用方按 (PR, head) 记退避封禁，不能把后面排队的 PR 一起卡死。
    param(
        [string[]]$GitArgs,
        [int]$Attempts = 3,
        [int]$TimeoutSec = 60
    )
    $last = ''
    for ($i = 1; $i -le $Attempts; $i++) {
        $r = Invoke-ProcessWithTimeout -FilePath 'git' -ArgumentList (@('-C', $Root) + $GitArgs) -TimeoutSec $TimeoutSec -Environment @{
            GIT_TERMINAL_PROMPT = '0'
            GCM_INTERACTIVE = 'never'
        }
        if (-not $r.TimedOut -and $r.ExitCode -eq 0) {
            return @{ Ok = $true; Out = (($r.StdOut + "`n" + $r.StdErr).Trim()); Attempts = $i; Why = '' }
        }
        $detail = ''
        if ($r.Error) { $detail = $r.Error } else { $detail = (($r.StdErr + "`n" + $r.StdOut).Trim()) }
        $detail = ($detail -replace "`r?`n", ' | ')
        if ($detail.Length -gt 260) { $detail = $detail.Substring(0, 260) + '…' }
        if ($r.TimedOut) { $last = "硬超时 ${TimeoutSec}s（第 $i/$Attempts 次）" }
        else { $last = "exit=$($r.ExitCode) $detail" }
        if ($i -lt $Attempts) {
            $delay = 5 * $i
            Write-WatchLog ("git {0} 失败（第 {1}/{2} 次）：{3}；{4}s 后重试" -f ($GitArgs -join ' '), $i, $Attempts, $last, $delay)
            Start-Sleep -Seconds $delay
        }
    }
    return @{ Ok = $false; Out = $last; Attempts = $Attempts; Why = $last }
}

function Read-WatcherLockInfo {
    $info = @{ Text = ''; OwnerPid = 0; Owner = '' }
    if (-not (Test-Path -LiteralPath $LockPath)) { return $info }
    try { $info.Text = [IO.File]::ReadAllText($LockPath).Trim() } catch { $info.Text = '' }
    if ($info.Text -match 'pid=(\d+)') { $info.OwnerPid = [int]$Matches[1] }
    if ($info.Text -match 'owner=(\S+)') { $info.Owner = $Matches[1] }
    return $info
}

function Test-WatcherLockHolderAlive {
    param([int]$OwnerPid)
    if ($OwnerPid -le 0) { return $false }
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$OwnerPid" -ErrorAction SilentlyContinue
    if (-not $p) { return $false }
    return [bool]("$($p.CommandLine)" -match 'smoke-watcher\.ps1|smoke-local\.ps1|ops\\smoke\\smoke\.ps1|ops\\deploy\\smoke-local\.ps1')
}

function Enter-WatcherRunLock {
    # 运行锁覆盖「checkout → 冒烟 → 回写」整段（之前锁在 smoke-local 里，watcher 已先切过 HEAD，
    # 2026-12-28 演练实测手工 -OnlyPr 与常驻 watcher 并发把共享 .smoke 工作树切到两个 PR）。
    param([int]$PrNumber, [string]$Sha)
    if ($script:WatcherLockOwned) { return $true }
    for ($i = 0; $i -lt 2; $i++) {
        if (Test-Path -LiteralPath $LockPath) {
            $info = Read-WatcherLockInfo
            if ($info.OwnerPid -gt 0 -and (Test-WatcherLockHolderAlive -OwnerPid $info.OwnerPid)) { return $false }
            $stale = Join-Path $TmpDir ("smoke.lock.stale.{0}" -f (Get-Date -Format 'yyyyMMddHHmmssfff'))
            try {
                Move-Item -LiteralPath $LockPath -Destination $stale -Force -ErrorAction Stop
                Write-WatchLog "清理残留运行锁（owner pid=$($info.OwnerPid) 已不在）→ $stale"
            } catch {
                Write-WatchLog "清理残留运行锁失败：$($_.Exception.Message)"
                return $false
            }
        }
        try {
            $fs = [IO.File]::Open($LockPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::Read)
            $msg = "PR=$PrNumber sha=$Sha owner=smoke-watcher pid=$PID created=$(Get-Date -Format 'yyyy-MM-ddTHH:mm:ss') purpose=watcher-run"
            $bytes = [Text.Encoding]::UTF8.GetBytes($msg)
            $fs.Write($bytes, 0, $bytes.Length)
            $fs.Flush()
            # 写完立刻关闭句柄：锁语义由「文件存在 + pid 存活」承担。若保持写句柄打开，
            # smoke-local 的 File.ReadAllText（默认 FileShare.Read）会被 Windows 共享模式
            # 拒绝，父锁无法交接——2026-12-28 PR #529 首次实跑就因此自锁 1800s。
            $fs.Close()
            $fs.Dispose()
            $script:WatcherLockStream = $null
            $script:WatcherLockOwned = $true
            Write-WatchLog "已获取运行锁：$msg"
            return $true
        } catch [System.IO.IOException] {
            Start-Sleep -Milliseconds 300
        }
    }
    return $false
}

function Exit-WatcherRunLock {
    if (-not $script:WatcherLockOwned) { return }
    try { if ($script:WatcherLockStream) { $script:WatcherLockStream.Close(); $script:WatcherLockStream.Dispose() } } catch { }
    $script:WatcherLockStream = $null
    if (Test-Path -LiteralPath $LockPath) {
        $info = Read-WatcherLockInfo
        if ($info.OwnerPid -eq $PID -and $info.Owner -eq 'smoke-watcher') {
            try { Remove-Item -LiteralPath $LockPath -Force -ErrorAction Stop } catch {
                Write-WatchLog "删除 watcher 运行锁失败：$($_.Exception.Message)"
            }
        }
    }
    $script:WatcherLockOwned = $false
}

function Stop-SmokeStack {
    # 只停 .smoke 副本自己的进程（stop_all 按 pid 文件，不按端口盲杀）。
    $stopScript = Join-Path $PSScriptRoot 'stop_all.ps1'
    if (-not (Test-Path -LiteralPath $stopScript)) { return }
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $r = Invoke-ProcessWithTimeout -FilePath $psExe -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $stopScript) -TimeoutSec 180
    Write-WatchLog ("超时/预检拒绝后的 stop_all 清理：exit={0} timedOut={1} ({2}s)" -f $r.ExitCode, $r.TimedOut, $r.DurationSec)
}

function Enter-PrCheckout {
    param([int]$PrNumber, [string]$Sha)
    $plan = @{ Ok = $false; Why = ''; OrigBranch = ''; OrigHead = '' }

    # 安全阀：只挡「已跟踪文件的未提交改动」。未跟踪/被忽略的文件（TMP、构建产物）
    # 不影响 checkout，也不该让 watcher 永远跳过。纯 CRLF/LF 行尾差异同样放行
    # （2026-12-03，#365：系统 git 的 core.autocrlf=true 会造成这种假脏树）。
    $tree = Get-TrackedChangePaths -Repo $Root
    if ($tree.Error) { $plan.Why = "git status 失败：$($tree.Error)"; return $plan }
    if ($tree.Dirty) {
        $preview = ($tree.Paths -join ', ')
        if ($preview.Length -gt 240) { $preview = $preview.Substring(0, 240) + '…' }
        $plan.Why = '工作树有未提交的已跟踪改动，不动它（避免覆盖他人在途工作）；等下一轮。改动：' + $preview
        return $plan
    }
    if ($tree.Raw.Count -gt 0) {
        # 纯行尾差异也必须先按索引重写：否则 checkout 会以
        # "local changes would be overwritten" 拒绝切换（#365 复审实测）。
        try {
            $repair = Repair-EolOnlyWorktree -Repo $Root
            if ($repair.Repaired) {
                Write-WatchLog ("PR #{0}：已按索引重写 {1} 个纯行尾差异文件（CRLF 噪声），继续 checkout" -f $PrNumber, $repair.Count)
            }
        } catch {
            $plan.Why = "修复纯行尾工作树失败（避免 checkout 被拒）：$($_.Exception.Message)"
            return $plan
        }
    }

    $br = Invoke-Git @('rev-parse', '--abbrev-ref', 'HEAD')
    $hd = Invoke-Git @('rev-parse', 'HEAD')
    if ($br.Exit -ne 0 -or $hd.Exit -ne 0) { $plan.Why = '读不到当前 HEAD / 分支'; return $plan }
    $plan.OrigBranch = $br.Out
    $plan.OrigHead = $hd.Out

    $f = Invoke-GitTimed -GitArgs @('fetch', '--no-tags', $Remote, ("pull/{0}/head" -f $PrNumber)) -Attempts $FetchMaxAttempts -TimeoutSec $FetchTimeoutSec
    if (-not $f.Ok) { $plan.Why = "git fetch $Remote pull/$PrNumber/head 失败：$($f.Out)"; return $plan }
    $fetched = (Invoke-Git @('rev-parse', 'FETCH_HEAD')).Out
    if ($fetched -ne $Sha) {
        $plan.Why = "fetch 拿到 $fetched，与 PR head $Sha 不一致（可能刚推了新提交）；本轮放弃，下一轮重试"
        return $plan
    }

    $co = Invoke-Git @('checkout', '--detach', '--quiet', $Sha)
    if ($co.Exit -ne 0) { $plan.Why = "git checkout --detach 失败：$($co.Out)"; return $plan }
    $now = (Invoke-Git @('rev-parse', 'HEAD')).Out
    if ($now -ne $Sha) { $plan.Why = "checkout 之后 HEAD 是 $now，不是 $Sha"; return $plan }

    $plan.Ok = $true
    return $plan
}

function Exit-PrCheckout {
    param([hashtable]$Plan)
    if (-not $Plan -or -not $Plan.Ok) { return }
    $short = $Plan.OrigHead.Substring(0, 7)

    if ($Plan.OrigBranch -and $Plan.OrigBranch -ne 'HEAD') {
        $r = Invoke-Git @('checkout', '--quiet', $Plan.OrigBranch)
        if ($r.Exit -ne 0) { Write-WatchLog "恢复分支 $($Plan.OrigBranch) 失败：$($r.Out)，改按原提交恢复" }
    }
    $now = (Invoke-Git @('rev-parse', 'HEAD')).Out
    if ($now -eq $Plan.OrigHead) {
        Write-WatchLog "已恢复原分支 $($Plan.OrigBranch)（HEAD $short）"
        return
    }
    $null = Invoke-Git @('checkout', '--quiet', '--detach', $Plan.OrigHead)
    $now2 = (Invoke-Git @('rev-parse', 'HEAD')).Out
    if ($now2 -eq $Plan.OrigHead) {
        Write-WatchLog "已按原提交恢复（detached HEAD $short）"
    } else {
        Write-WatchLog "警告：恢复原 HEAD 失败，现在 $now2，应为 $($Plan.OrigHead)"
    }
}

function Enter-WatcherPidGuard {
    if (Test-Path -LiteralPath $PidFile) {
        $old = 0
        try { $old = [int]((Get-Content -LiteralPath $PidFile -Raw).Trim()) } catch { $old = 0 }
        if ($old -gt 0 -and $old -ne $PID) {
            $p = Get-CimInstance Win32_Process -Filter "ProcessId=$old" -ErrorAction SilentlyContinue
            if ($p -and ("$($p.CommandLine)" -match '(^|[\s\\/])smoke-watcher\.ps1')) {
                throw "已有 smoke-watcher 在跑（pid=$old），本实例退出，避免两个轮询器同时冒烟。"
            }
        }
    }
    Set-Content -LiteralPath $PidFile -Value "$PID" -Encoding ASCII
}

function Exit-WatcherPidGuard {
    try {
        if (Test-Path -LiteralPath $PidFile) {
            $cur = (Get-Content -LiteralPath $PidFile -Raw).Trim()
            if ($cur -eq "$PID") { Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue }
        }
    } catch { }
}

function Get-State {
    # 状态一律用 hashtable（PS 5.1 可用），不用 PSCustomObject 的动态属性：
    # PR 号是纯数字键，"44" 这种属性名在 $obj.$key 写法下不可靠。
    $state = @{ smoked = @{}; failed = @{}; fetchBlocked = @{}; infraRetry = @{} }
    if (Test-Path -LiteralPath $StateFile) {
        try {
            $raw = (Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json)
            foreach ($prop in @('smoked', 'failed', 'fetchBlocked', 'infraRetry')) {
                if ($null -ne $raw.$prop) {
                    foreach ($p in $raw.$prop.PSObject.Properties) { $state[$prop][$p.Name] = $p.Value }
                }
            }
        } catch { }
    }
    return $state
}

function Save-State {
    param([object]$State)
    New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null
    ($State | ConvertTo-Json -Depth 5) | Out-File -LiteralPath $StateFile -Encoding UTF8
}

function Normalize-GitHubList {
    param([AllowNull()][object]$Value)
    if ($null -eq $Value) { return @() }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        if ($Value.PSObject.Properties.Name -contains 'number') { return @($Value) }
    }
    if ($Value -is [System.Array]) { return [object[]]$Value }
    $asList = @($Value)
    if ($asList.Count -eq 1 -and $asList[0] -is [System.Array]) { return [object[]]$asList[0] }
    return $asList
}

function Test-QualityGreen {
    param([string]$Sha)
    $runs = Invoke-GitHubApi "/repos/$Repo/actions/workflows/quality.yml/runs?head_sha=$Sha&per_page=5"
    foreach ($run in (Normalize-GitHubList $runs.workflow_runs)) {
        if ($run.status -eq 'completed' -and $run.conclusion -eq 'success') { return $true }
    }
    return $false
}

function Resolve-IssueNumber {
    param([object]$Pr)
    if ($Pr.body -match '(closes|fixes|resolves)\s+#(\d+)') { return [int]$Matches[2] }
    if ($Pr.body -match 'task:\s*#(\d+)') { return [int]$Matches[1] }
    if ($Pr.head.ref -match '^agent/(?:muse-[1-5]-|msnoc1-claude-)?task-(\d+)') { return [int]$Matches[1] }
    return 0
}

function Get-UtcNowIso {
    return (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
}

function Get-IssueLabelNames {
    param([int]$Number)
    # 必须过 Normalize-GitHubList：恰好 1 个标签时 API 返回单对象而非数组。
    return @((Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/issues/$Number/labels")) | ForEach-Object { $_.name })
}

function Set-IssueLabels {
    param([int]$Number, [string[]]$Labels)
    Invoke-GitHubApi "/repos/$Repo/issues/$Number/labels" 'PUT' @{ labels = $Labels } | Out-Null
}

function Remove-IssueLabel {
    param([int]$Number, [string]$Label)
    Invoke-GitHubApi "/repos/$Repo/issues/$Number/labels/$Label" 'DELETE' | Out-Null
}

function Set-IssueQaState {
    # Issue 的 QA 状态标签单值化：摘掉 in-review 与三个 qa 状态，只留目标状态。
    param([int]$Issue, [string]$NewState)
    $qaStates = @('state:in-review', 'state:qa-ready', 'state:qa-passed', 'state:qa-failed')
    $current = Get-IssueLabelNames -Number $Issue
    $next = @($current | Where-Object { $qaStates -notcontains $_ })
    if ($next -notcontains $NewState) { $next += $NewState }
    if (($next -join ',') -ne ($current -join ',')) { Set-IssueLabels -Number $Issue -Labels $next }
}

function Get-IssueComments {
    # 分页拉全某 Issue/PR 的评论。>100 条时旧实现只看第一页，
    # 新补发的评论不在第一页，同一 head 会每次重跑都重复补一条（#364）。
    param([int]$Number)
    $fetch = {
        param([int]$Page)
        Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/issues/$Number/comments?per_page=100&page=$Page")
    }
    return Get-AllIssueComments -Issue $Number -PerPage 100 -FetchPage $fetch
}

function Test-IssueMarker {
    # 去重：Issue 评论里已有同标记就不再发（不依赖本机状态文件）。
    # 只认独占一行的 marker，正文里顺带引用不算（#364）。
    param([int]$Issue, [string]$Marker)
    $comments = Get-IssueComments -Number $Issue
    return (Test-IssueMarkerInComments -Comments $comments -Marker $Marker)
}

function Get-QaResultTypeForMarker {
    # 同一 (PR, SHA) 上一条 QA 结论的类型（QA_PASSED / QA_FAILED / ''）。
    # 去重键不含结果，所以「同标记已存在」不等于「结论已发过」：同一 head
    # 先失败、重跑通过（或反之）时必须补发，否则 Issue 记录停在旧结论上
    # （#351 实测：环境项失败后重跑通过，QA_PASSED 被当成重复挡掉）。
    # 只认正文开头的 agent-msg 头，整段引用旧 QA 正文不会污染本轮（#364）。
    param([int]$Issue, [string]$Marker)
    $comments = Get-IssueComments -Number $Issue
    return (Get-QaResultTypeFromComments -Comments $comments -Marker $Marker -Issue $Issue)
}

function Send-IssueComment {
    param([int]$Issue, [string]$Body)
    Invoke-GitHubApi "/repos/$Repo/issues/$Issue/comments" 'POST' @{ body = $Body } | Out-Null
}

function Get-SmokeResultBoundSha {
    # 读 PR 评论里最后一条 result=passed 的 smoke-result 标记，返回其绑定的 SHA；没有返回 ''。
    param([int]$PrNumber)
    $comments = Get-IssueComments -Number $PrNumber
    $bound = ''
    foreach ($c in $comments) {
        if ($c.body -and $c.body -match 'smoke-result:\s*pr-\d+\s+sha-([0-9a-f]{40})\s+result=passed') {
            $bound = $Matches[1]
        }
    }
    return $bound
}

function Send-QaStarted {
    param([int]$Issue, [int]$PrNumber, [string]$Sha, [string]$Short)
    Set-IssueQaState -Issue $Issue -NewState 'state:qa-ready'
    $marker = "qa-started: pr-$PrNumber-sha-$Short"
    if (Test-IssueMarker -Issue $Issue -Marker $marker) {
        Write-WatchLog "PR #$PrNumber QA_STARTED 已存在（$marker），不重复发。"
        return
    }
    $body = @(
        "<!-- agent-msg: QA_STARTED, task: #$Issue, from: smoke-watcher, at: $(Get-UtcNowIso) -->",
        "<!-- $marker -->",
        '',
        '冒烟已开始（D:\02 本机 smoke-watcher）。',
        '',
        "- PR：#$PrNumber",
        "- HEAD SHA：``$Sha``",
        '- 预计时长：约 3–5 分钟'
    ) -join "`n"
    Send-IssueComment -Issue $Issue -Body $body
    Write-WatchLog "PR #$PrNumber QA_STARTED 已回写 Issue #$Issue（head $Short）。"
}

function Send-QaResult {
    param([int]$Issue, [int]$PrNumber, [string]$Sha, [string]$Short, [bool]$Passed, [string]$Report)
    $marker = "qa-result: pr-$PrNumber-sha-$Short"
    if ($Passed) {
        Set-IssueQaState -Issue $Issue -NewState 'state:qa-passed'
        $type = 'QA_PASSED'
    } else {
        Set-IssueQaState -Issue $Issue -NewState 'state:qa-failed'
        $type = 'QA_FAILED'
    }
    $existingType = ''
    if (Test-IssueMarker -Issue $Issue -Marker $marker) {
        $existingType = Get-QaResultTypeForMarker -Issue $Issue -Marker $marker
        if ($existingType -eq $type) {
            Write-WatchLog "PR #$PrNumber $type 已存在（$marker），不重复发。"
            return
        }
        Write-WatchLog "PR #$PrNumber 同一 head 的 QA 结论由 $existingType 变为 $type（$marker），补发新结论。"
    }
    $lines = @(
        "<!-- agent-msg: $type, task: #$Issue, from: smoke-watcher, at: $(Get-UtcNowIso) -->",
        "<!-- $marker -->",
        ''
    )
    if ($Passed) {
        $lines += '冒烟通过（D:\02 本机 smoke-watcher）。'
        $lines += ''
        $lines += "- PR：#$PrNumber"
        $lines += "- HEAD SHA：``$Sha``"
        $lines += "- 通过项：冒烟全流程通过，完整报告见 PR #$PrNumber 的冒烟评论（报告首行 smoke-result 标记绑定本 SHA）。"
        $lines += '- 标签：PR 已打 smoke-passed；本 Issue 已打 state:qa-passed。'
    } else {
        $lines += '冒烟失败（D:\02 本机 smoke-watcher）。'
        $lines += ''
        $lines += "- PR：#$PrNumber"
        $lines += "- HEAD SHA：``$Sha``"
        $lines += '- 失败项：'
        $failLines = @()
        foreach ($ln in ($Report -split "`n")) {
            $t = $ln.Trim()
            if ($t.StartsWith('<!--')) { continue }
            if ($t -match '失败|✗|FAIL|未通过|结论') { $failLines += "  - $t" }
            if ($failLines.Count -ge 12) { break }
        }
        if ($failLines.Count -eq 0) { $failLines += '  - 见完整报告。' }
        $lines += $failLines
        $lines += "- 错误信息：见完整报告 https://github.com/$Repo/pull/$PrNumber 的冒烟评论；本机日志：TMP\smoke-pr-$PrNumber-$Short.log"
        $lines += '- 标签：本 Issue 已打 state:qa-failed；PR 未打 smoke-passed，等新 head 重跑。'
    }
    if ($existingType -and $existingType -ne $type) {
        $lines += ''
        $lines += "- 说明：同一 head 上一轮结论为 $existingType（多为环境项/预检中断后重跑），本条 $type 为最新结论。"
    }
    Send-IssueComment -Issue $Issue -Body ($lines -join "`n")
    Write-WatchLog "PR #$PrNumber $type 已回写 Issue #$Issue（head $Short）。"
}

function Test-DirtyTrackedTree {
    # 2026-12-03（#365）：纯行尾差异不算脏。系统 git 的 core.autocrlf=true 会把
    # checkout 的文本写成 CRLF，另一套 git 读成「78 个文件已修改」，watcher 会
    # 因此跳过所有 PR 的冒烟；这里与 maintain 共用同一份判定。
    $tree = Get-TrackedChangePaths -Repo $Root
    if ($tree.Error) { return @{ Dirty = $true; Why = "git status 失败：$($tree.Error)" } }
    if ($tree.Dirty) {
        $preview = ($tree.Paths -join ', ')
        if ($preview.Length -gt 240) { $preview = $preview.Substring(0, 240) + '…' }
        return @{ Dirty = $true; Why = $preview }
    }
    if ($tree.Raw.Count -gt 0) {
        Write-WatchLog ("忽略 {0} 个纯行尾差异（CRLF 噪声，core.autocrlf 已固定 false）" -f $tree.EolNoise)
    }
    return @{ Dirty = $false; Why = '' }
}

function Invoke-OneCycle {
    $state = Get-State
    $tree = Test-DirtyTrackedTree
    if ($tree.Dirty) {
        Write-SkipOnce 'dirty-tree' "工作树有已跟踪未提交改动，本轮跳过所有 PR 的 checkout/冒烟（避免覆盖在途工作）：$($tree.Why)"
        return
    }

    if ($OnlyPr -gt 0) {
        $prs = Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/pulls/$OnlyPr")
        Write-WatchLog "只处理 PR #$OnlyPr（-OnlyPr，忽略本机已冒烟记录）"
    } else {
        $prs = Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/pulls?state=open&per_page=100")
    }

    foreach ($pr in $prs) {
        $n = $pr.number
        $sha = $pr.head.sha
        $short = $sha.Substring(0, 7)
        $labels = @($pr.labels | ForEach-Object { $_.name })

        if ($pr.draft) { continue }
        if ($pr.base.ref -ne 'main') { continue }
        if ($labels -contains 'do-not-merge') { Write-SkipOnce "dnm-$n-$sha" "PR #$n 有 do-not-merge，跳过。"; continue }

        $key = "$n"
        $fetchBlocked = $state['fetchBlocked'][$key]
        if ($fetchBlocked -and ("$fetchBlocked" -eq $sha) -and $OnlyPr -le 0) {
            Write-SkipOnce "fetchblocked-$n-$sha" "PR #$n head $short 上次 git fetch 连续失败已隔离，等新 head 或手工 -OnlyPr 重试。"
            continue
        }
        $infraRetry = $state['infraRetry'][$key]
        if ($infraRetry -and $OnlyPr -le 0) {
            $irParts = "$infraRetry".Split('|')
            if ($irParts.Count -ge 2 -and $irParts[0] -eq $sha) {
                $retryAt = 0L
                [void][long]::TryParse($irParts[1], [ref]$retryAt)
                if ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() -lt $retryAt) {
                    Write-SkipOnce "infracooldown-$n-$sha" "PR #$n head $short 基础设施失败退避冷却中，到点自动重试（不记代码失败）。"
                    continue
                }
            }
        }
        if ($labels -contains 'smoke-passed') {
            # 已有 smoke-passed：只认绑定到当前 head 的结果（TASK-06-A #48）。
            # 本机记录对得上、或 PR 评论里的 smoke-result 标记对得上，才算本 head 已过；
            # 都对不上 = 标签已过期（旧 head 的结果），摘除后对新 head 重跑冒烟。
            if ($state['smoked'][$key] -eq $sha) { continue }
            $boundSha = ''
            try { $boundSha = Get-SmokeResultBoundSha -PrNumber $n } catch {
                Write-WatchLog "PR #$n 读 smoke-result 绑定失败：$($_.Exception.Message)，本轮跳过。"
                continue
            }
            if ($boundSha -eq $sha) {
                $state['smoked'][$key] = $sha
                Save-State $state
                continue
            }
            Write-WatchLog "PR #$n 的 smoke-passed 绑定的是旧 head（绑定=$boundSha），当前 head $short 已过期：摘除标签，对新 head 重跑冒烟。"
            try { Remove-IssueLabel -Number $n -Label 'smoke-passed' } catch {
                Write-WatchLog "PR #$n 摘除过期 smoke-passed 失败：$($_.Exception.Message)，本轮跳过。"
                continue
            }
            $labels = @($labels | Where-Object { $_ -ne 'smoke-passed' })
        }
        if ($OnlyPr -le 0) {
            if ($state['smoked'][$key] -eq $sha) { continue }
            if ($state['failed'][$key] -eq $sha) {
                Write-SkipOnce "failed-$n-$sha" "PR #$n head $short 本机已冒烟失败过，等新 head 再跑。"
                continue
            }
        }

        Write-WatchLog "PR #$n head $short：查 CI…"
        try { $green = Test-QualityGreen $sha } catch {
            Write-WatchLog "PR #$n 查 CI 失败：$($_.Exception.Message)，下一轮重试。"
            continue
        }
        if (-not $green) {
            Write-SkipOnce "ci-$n-$sha" "PR #$n head $short CI 还没绿，等它绿。"
            continue
        }

        Write-WatchLog "PR #$n CI 已绿，开始冒烟（head $short）。"
        if ($DryRun) {
            Write-WatchLog "干跑：PR #$n 会 checkout $short 并跑冒烟，不实际执行、不贴评论、不打标签。"
            continue
        }

        $issue = Resolve-IssueNumber $pr

        # 运行锁必须覆盖 checkout→冒烟→回写整段：smoke-local 自己的锁拿得太晚，
        # watcher 先切 HEAD 时另一个实例仍可能切走共享工作树（2026-12-28 演练实测）。
        if (-not (Enter-WatcherRunLock -PrNumber $n -Sha $sha)) {
            Write-SkipOnce "busy-$n-$sha" "PR #$n head $short 有另一个冒烟正在运行（运行锁被占用），本轮跳过，下一轮再试。"
            continue
        }
        $plan = $null
        $dbName = "smoke_pr_{0}_{1}_{2}" -f $n, $sha.Substring(0, 8).ToLowerInvariant(), (Get-Date -Format 'HHmmss')
        try {
            if ($issue -gt 0) {
                try { Send-QaStarted -Issue $issue -PrNumber $n -Sha $sha -Short $short }
                catch { Write-WatchLog "PR #$n QA_STARTED 回写 Issue #$issue 失败：$($_.Exception.Message)（不挡冒烟主流程）" }
            }

            # ---- 切到 PR head，跑冒烟；finally 里一定切回并释放运行锁 ----
            $plan = Enter-PrCheckout -PrNumber $n -Sha $sha
            if (-not $plan.Ok) {
                if ($plan.Why -like 'git fetch *') {
                    # 连续 fetch 失败：按 (PR, head) 隔离，记状态 + 评论 + 标签，后续 PR 不排队等它。
                    $state['fetchBlocked'][$key] = $sha
                    Save-State $state
                    Write-WatchLog "PR #$n head $short git fetch 连续失败，已隔离该 head 并跳过后续重试：$($plan.Why)"
                    $body = "## 冒烟基础设施告警`n`nPR #$n head ``$short`` 的 ``git fetch`` 连续失败，已隔离该 head 并跳过，**不阻塞后续 PR**。`n`n- 失败：$($plan.Why)`n- 解除：推送新 head，或运行 ``smoke-watcher.ps1 -OnlyPr $n -Once`` 手工重排。`n`n<!-- smoke-fetch-blocked: pr-$n sha-$sha -->"
                    try { Invoke-GitHubApi "/repos/$Repo/issues/$n/comments" 'POST' @{ body = $body } | Out-Null } catch { Write-WatchLog "PR #$n fetch 失败告警评论失败：$($_.Exception.Message)" }
                    try {
                        $cur = @((Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/issues/$n/labels")) | ForEach-Object { $_.name })
                        if ($cur -notcontains 'smoke-fetch-blocked') {
                            $cur += 'smoke-fetch-blocked'
                            try { Invoke-GitHubApi "/repos/$Repo/labels" 'POST' @{ name = 'smoke-fetch-blocked'; color = 'd93f0b'; description = 'smoke-watcher: git fetch 连续失败，已隔离该 head' } | Out-Null } catch { }
                            Invoke-GitHubApi "/repos/$Repo/issues/$n/labels" 'PUT' @{ labels = $cur } | Out-Null
                        }
                    } catch { Write-WatchLog "PR #$n fetch 失败打标签失败：$($_.Exception.Message)" }
                } else {
                    Write-SkipOnce "co-$n-$sha" "PR #$n 暂不冒烟：$($plan.Why)"
                }
                continue
            }
            Write-WatchLog "已切到 PR #$n head $short（原分支 $($plan.OrigBranch) / $($plan.OrigHead.Substring(0,7))）"
            if ($state['fetchBlocked'].ContainsKey($key)) { $state['fetchBlocked'].Remove($key); Save-State $state }
            try { if ($labels -contains 'smoke-fetch-blocked') { Remove-IssueLabel -Number $n -Label 'smoke-fetch-blocked' } } catch { Write-WatchLog "PR #$n 摘除 smoke-fetch-blocked 失败：$($_.Exception.Message)" }

            $maxAttempts = 1 + [Math]::Max(0, $InfraRetries)
            $attempt = 0
            $smokeExit = 1
            $runTimedOut = $false
            $finalClass = ''
            $reportFile = Join-Path $TmpDir ("smoke-pr-{0}-{1}.md" -f $n, $short)
            $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            while ($attempt -lt $maxAttempts) {
                $attempt++
                $finalClass = ''
                $attemptDb = "{0}{1}" -f $dbName, $attempt
                $smokeArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $SmokeScript, '-PrNumber', "$n", '-HeadSha', $sha)
                if ($issue -gt 0) { $smokeArgs += @('-IssueNumber', "$issue") }
                Write-WatchLog ("执行（第 {0}/{1} 次，db={2}）：powershell {3}" -f $attempt, $maxAttempts, $attemptDb, ($smokeArgs -join ' '))
                Remove-Item -LiteralPath $reportFile -Force -ErrorAction SilentlyContinue
                $runTimedOut = $false
                $procResult = Invoke-ProcessWithTimeout -FilePath $psExe -ArgumentList $smokeArgs -TimeoutSec $SmokeTimeoutSec -Environment @{
                    SMOKE_LOCK_OWNER_PID = "$PID"
                    SMOKE_PR_DB_NAME = $attemptDb
                }
                if ($procResult.TimedOut) {
                    $runTimedOut = $true
                    $smokeExit = 124
                    Write-WatchLog ("PR #$n 冒烟超过总时限 {0}s（第 {1}/{2} 次），已杀进程树，执行 stop_all 清理。" -f $SmokeTimeoutSec, $attempt, $maxAttempts)
                    Stop-SmokeStack
                } else {
                    $smokeExit = $procResult.ExitCode
                }
                Write-WatchLog ("smoke-local 退出码={0}（{1}s）" -f $smokeExit, $procResult.DurationSec)
                if ($smokeExit -eq 0 -or $smokeExit -eq 2) { break }

                $klass = ''
                if ($runTimedOut) { $klass = 'smoke-timeout' }
                elseif (Test-Path -LiteralPath $reportFile) {
                    try {
                        $rtxt = [IO.File]::ReadAllText($reportFile)
                        if ($rtxt -match '失败分类：([A-Za-z0-9_-]+)') { $klass = $Matches[1] }
                    } catch { }
                }
                if ($klass -and (Test-RetryableSmokeClass -FailureClass $klass) -and $attempt -lt $maxAttempts) {
                    Write-WatchLog ("PR #$n 第 {0}/{1} 次属基础设施类失败（{2}），{3}s 后自动重试，不记代码失败。" -f $attempt, $maxAttempts, $klass, $RetryDelaySec)
                    $finalClass = $klass
                    Start-Sleep -Seconds $RetryDelaySec
                    continue
                }
                $finalClass = $klass
                Write-WatchLog ("PR #$n 冒烟失败结束：exit={0} class={1} attempt={2}/{3}" -f $smokeExit, $klass, $attempt, $maxAttempts)
                break
            }

            if ($smokeExit -eq 2) {
                # 预检拒绝：脚本没验证任何东西。先尝试清掉可能残留的副本栈，不计失败，下一轮重试同一 head。
                Stop-SmokeStack
                Write-SkipOnce "refused-$n-$sha" "PR #$n head $short 冒烟预检拒绝（02 端口被占/环境未就绪），本轮不计失败；下一轮重试同一 head。"
                continue
            }

            $passed = ($smokeExit -eq 0)
            $report = ''
            if ($runTimedOut) {
                $report = "## D:\02 冒烟结果：失败`n`n冒烟执行超过总时限 ${SmokeTimeoutSec}s，已杀进程树并清理副本栈；未形成有效代码结论，不计入代码失败。"
            } elseif (Test-Path -LiteralPath $reportFile) {
                $report = [string](Get-Content -LiteralPath $reportFile -Raw)
            } else {
                $report = "## D:\02 冒烟结果：失败`n`n冒烟脚本未生成报告（exit=$smokeExit），请看 TMP\smoke-pr-$n-$short.log。"
            }

            # 贴标签前重读 PR：head 变了就放弃本次结果，不贴标签。
            $fresh = Invoke-GitHubApi "/repos/$Repo/pulls/$n"
            if ($fresh.head.sha -ne $sha) {
                Write-WatchLog "PR #$n 冒烟期间 head 变了（$short -> $($fresh.head.sha.Substring(0,7))），本次结果作废、不贴标签，下一轮重跑。"
                continue
            }
            $infraFailure = Test-SmokeInfraFailure -ExitCode $smokeExit -TimedOut $runTimedOut -FailureClass $finalClass
            if ($infraFailure) {
                # 基础设施失败（超时/启动失败）不是代码结论：不写 failed、不贴 result=failed 标记、
                # 不驱动 QA 失败/auto-fix；按 head 冷却后由 watcher 自动重试同一 head。
                $nowEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
                $retryAt = $nowEpoch + [Math]::Max(60, $InfraCooldownSec)
                $notified = '0'
                $prevInfo = $state['infraRetry'][$key]
                if ($prevInfo) {
                    $pp = "$prevInfo".Split('|')
                    if ($pp.Count -ge 3 -and $pp[0] -eq $sha -and $pp[2] -eq '1') { $notified = '1' }
                }
                if ($notified -ne '1') {
                    $alert = "## 冒烟基础设施异常（未计入代码失败）`n`nPR #$n head ``$short`` 本轮因基础设施类失败（分类：$finalClass）未完成冒烟；已自动重试 $InfraRetries 次仍未恢复。watcher 将在约 $([Math]::Ceiling($InfraCooldownSec / 60)) 分钟后自动重试同一 head，不要求作者改代码。`n`n<!-- smoke-infra-failed: pr-$n sha-$sha class-$finalClass -->"
                    try { Invoke-GitHubApi "/repos/$Repo/issues/$n/comments" 'POST' @{ body = $alert } | Out-Null } catch { Write-WatchLog "PR #$n 基础设施告警评论失败：$($_.Exception.Message)" }
                    $notified = '1'
                }
                $state['infraRetry'][$key] = "$sha|$retryAt|$notified"
                Save-State $state
                Write-WatchLog "PR #$n 基础设施失败（class=$finalClass，attempt=$attempt/$maxAttempts），不记代码失败；约 $([Math]::Ceiling($InfraCooldownSec / 60)) 分钟后自动重试同一 head。"
                continue
            }
            if ($report.Length -gt 60000) {
                $report = $report.Substring(0, 60000) + "`n`n（报告过长已截断，完整版在 D:\02 的 TMP\smoke-pr-$n-$short.md）"
            }
            $resultWord = 'failed'
            if ($passed) { $resultWord = 'passed' }
            $report = ("<!-- smoke-result: pr-{0} sha-{1} result={2} -->" -f $n, $sha, $resultWord) + "`n`n" + $report
            Invoke-GitHubApi "/repos/$Repo/issues/$n/comments" 'POST' @{ body = $report } | Out-Null
            Write-WatchLog "PR #$n 冒烟评论已贴（通过=$passed）。"
            if ($passed) {
                $current = @((Normalize-GitHubList (Invoke-GitHubApi "/repos/$Repo/issues/$n/labels")) | ForEach-Object { $_.name })
                if ($current -notcontains 'smoke-passed') { $current += 'smoke-passed' }
                Invoke-GitHubApi "/repos/$Repo/issues/$n/labels" 'PUT' @{ labels = $current } | Out-Null
                $state['smoked'][$key] = $sha
                if ($state['infraRetry'].ContainsKey($key)) { $state['infraRetry'].Remove($key) }
                Write-WatchLog "PR #$n 已打 smoke-passed（head $short）。"
            } else {
                $state['failed'][$key] = $sha
                if ($state['infraRetry'].ContainsKey($key)) { $state['infraRetry'].Remove($key) }
                Write-WatchLog "PR #$n 冒烟未通过，未打标签；等新 head 再跑。"
            }
            if ($issue -gt 0) {
                try { Send-QaResult -Issue $issue -PrNumber $n -Sha $sha -Short $short -Passed $passed -Report $report }
                catch { Write-WatchLog "PR #$n QA 结果回写 Issue #$issue 失败：$($_.Exception.Message)" }
            }
            Save-State $state
        } finally {
            Exit-PrCheckout -Plan $plan
            Exit-WatcherRunLock
        }
    }
}

Write-WatchLog "smoke-watcher 启动：repo=$Repo remote=$Remote 根=$Root 轮询=${PollSeconds}s Once=$Once DryRun=$DryRun OnlyPr=$OnlyPr token来源=$TokenSource"
# 2026-12-03（#365）：把 runner 的本地 core.autocrlf 固定为 false，checkout PR head
# 时不再写出 CRLF，从源头避免「假脏树」。详细原因见 lib\git-worktree-state.ps1。
try {
    if (-not $DryRun -and (Set-GitCoreAutocrlfFalse -Repo $Root)) {
        Write-WatchLog 'runner core.autocrlf 已固定为 false（消除 CRLF 噪声）。'
    }
} catch {
    Write-WatchLog "固定 core.autocrlf=false 失败（继续）：$($_.Exception.Message)"
}
# 干跑只读轮询，不与常驻实例抢 pid 文件（否则排障时 -Once -DryRun 永远起不来）。
# -OnlyPr 为手工补跑单条 PR，允许与常驻实例并存（靠 smoke.lock 防并发冒烟）。
if ((-not $DryRun) -and ($OnlyPr -le 0)) { Enter-WatcherPidGuard }
try {
    if ($Once) {
        Invoke-OneCycle
        Write-WatchLog '单轮完成。'
    } else {
        while ($true) {
            try { Invoke-OneCycle } catch {
                Write-WatchLog "本轮出错：$($_.Exception.Message)，下一轮重试。"
            }
            Start-Sleep -Seconds $PollSeconds
        }
    }
} finally {
    Exit-WatcherRunLock
    if ((-not $DryRun) -and ($OnlyPr -le 0)) { Exit-WatcherPidGuard }
}
