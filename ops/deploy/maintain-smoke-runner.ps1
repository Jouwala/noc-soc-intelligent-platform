<#
  maintain-smoke-runner.ps1 —— 冒烟 runner（<项目>\.smoke）的例行维护
  ============================================================================
  为什么需要它（2026-11-20）：

    冒烟 runner 的数据是「铺装那一刻」从生产复制过来的，之后不再更新。生产
    在设置页新增一条凭据后，runner 的 credentials 仍停在旧行数，而
    ops\smoke\smoke.ps1 §8.2 要求「三张本地权威表行数与源一致」——于是所有
    PR 的冒烟都会因为**数据落后**而失败，看起来像代码坏了。

    2026-11-19/20 实测（PR #182）：代码 bug 修好以后，冒烟又卡在
    credentials source=21 target=20；手工 migrate 一次才通过。这不该靠人记得。

  维护内容（四项，可按需组合）：

    -SyncData     把生产 app.db 的三张本地权威表同步进 runner（只读生产、只写
                  runner；行数一致时不做任何事，避免每次备份）。
    -UpdateCode   让 runner 的代码跟进 platform/main（工作树干净且无冒烟锁时才动）。
    -CleanTmp     清理 runner TMP\ 下超过 N 天的冒烟日志/报告/迁移备份；
                  watcher 日志、状态、锁、pid 永不删。
    -Reprovision  调 provision-smoke-runner.ps1 -Apply 修补 junction/配置/构建产物；
                  加 -RebuildDb 时按生产 schema + 三表重建 runner 的 app.db。

  接线：
    · smoke-local.ps1 在真正冒烟前调用 -SyncData（失败不挡冒烟），保证 §8.2
      不会因为生产新增凭据而误报。
    · 计划任务 OLBR_SmokeMaintenance（每天 04:10）跑 -Daily；
      OLBR_SmokeReprovision（每周日 04:40）跑 -Reprovision -SyncData -CleanTmp。
    · -InstallTask 优先把任务指向项目根脚本；项目树还没跟上 main 时退回 runner 副本
      （与 runner 一起更新），并提示以后重跑。worktree 里拒绝注册（临时目录）。
    · 冒烟锁 TMP\smoke.lock 存在时，除 -Status 外一律跳过本轮（不和服务抢）；
      只有「自己就是持锁方」的调用（smoke-local 在冒烟前同步）才用 -IgnoreLock 放行。

  用法（在项目根，或任意目录；脚本按自身位置推导）：
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1                 # 干跑，只打印计划
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1 -Apply          # 同步数据 + 清理
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1 -Apply -Daily   # 数据 + 代码 + 清理
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1 -Apply -Reprovision [-RebuildDb]
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1 -Status
    powershell -NoProfile -File ops\deploy\maintain-smoke-runner.ps1 -InstallTask [-Start]

  安全：只动 <项目>\.smoke；生产 01 目录、非 runner 目录、runner == 项目根一律拒绝。
        不启动/停止任何服务，不打印任何口令。
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$RunnerPath = '',
    [switch]$Apply,
    [switch]$SyncData,
    [switch]$UpdateCode,
    [switch]$Reprovision,
    [switch]$RebuildDb,
    [switch]$CleanTmp,
    [int]$CleanTmpDays = 7,
    [switch]$Daily,
    [switch]$Status,
    [switch]$InstallTask,
    [switch]$Start,
    [switch]$IgnoreLock,
    [switch]$Quiet
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# ---------------------------------------------------------------- 路径推导
# 本脚本既可能在项目根（D:\02_olbr_portal\ops\deploy）被执行，也可能在 runner
# 自己（D:\02_olbr_portal\.smoke\ops\deploy）里被执行 —— 后者是 smoke-local 调用
# 的路径。两种位置都要能正确找到「项目根」与「runner」。
$TwoUp = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if ((Split-Path $TwoUp -Leaf) -eq '.smoke') {
    $Runner = $TwoUp
    $ProjectRoot = (Split-Path $Runner -Parent)
} else {
    $ProjectRoot = $TwoUp
    $Runner = $(if ($RunnerPath) { [IO.Path]::GetFullPath($RunnerPath) } else { Join-Path $ProjectRoot '.smoke' })
}
$Runner = [IO.Path]::GetFullPath($Runner).TrimEnd('\')
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')

if ($ProjectRoot -like 'D:\01_olbr_portal*' -or $Runner -like 'D:\01_olbr_portal*') {
    throw "拒绝执行：路径落在生产 01 目录（project=$ProjectRoot runner=$Runner）。本脚本只服务 02 的冒烟副本。"
}
if ($Runner -eq $ProjectRoot) {
    throw "冒烟 runner 不能就是项目根（会误改生产树）：$Runner"
}
if (-not $Runner.StartsWith($ProjectRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "冒烟 runner 必须落在项目内（$ProjectRoot 下面），收到：$Runner"
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot 'apps\my_app\backend\main.py'))) {
    throw "项目根不像本项目（缺 apps\my_app\backend\main.py）：$ProjectRoot"
}

$TmpDir = Join-Path $Runner 'TMP'
$LogFile = Join-Path $TmpDir 'smoke-maintenance.log'
$LockFile = Join-Path $TmpDir 'smoke.lock'

# 工作树状态判定（行尾噪声不算在途改动）与 core.autocrlf 收敛，见 Issue #365。
# lib 与两个冒烟脚本同目录分发；runner 在旧提交上时可能还没有它 —— 那种情况下
# 明确报错，而不是退回「git status 一眼脏」的旧判定。
$GitStateLib = Join-Path $PSScriptRoot 'lib\git-worktree-state.ps1'
if (-not (Test-Path -LiteralPath $GitStateLib)) {
    throw "缺少工作树判定模块：$GitStateLib（runner 代码可能过旧，先更新 runner）"
}
. $GitStateLib

function Write-MaintLog {
    param([string]$Message, [string]$Level = 'INFO')
    $line = "[{0}] [{1}] {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    if (-not $Quiet -or $Level -ne 'INFO') { Write-Host $line }
    try {
        if (-not (Test-Path -LiteralPath $TmpDir)) { New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null }
        if ((Test-Path -LiteralPath $LogFile) -and (Get-Item -LiteralPath $LogFile).Length -gt 5MB) {
            Move-Item -LiteralPath $LogFile -Destination ($LogFile + '.1') -Force -ErrorAction SilentlyContinue
        }
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 -ErrorAction SilentlyContinue
    } catch { }
}

function Write-Step { param([string]$Message) Write-MaintLog $Message }
function Write-Warn { param([string]$Message) Write-MaintLog $Message 'WARN' }
function Write-Bad { param([string]$Message) Write-MaintLog $Message 'FAIL' }

function Invoke-Git {
    param([string[]]$GitArgs)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $Runner @GitArgs 2>&1
        $code = $LASTEXITCODE
        return @{ Out = (($out | ForEach-Object { "$_" }) -join "`n").Trim(); Code = $code }
    } finally { $ErrorActionPreference = $prev }
}

# 幂等：先确认 runner 是 runner，再动手。
function Assert-Runner {
    if (-not (Test-Path -LiteralPath $Runner)) {
        throw "runner 不存在：$Runner（先跑 ops\deploy\provision-smoke-runner.ps1 -Apply）"
    }
    foreach ($marker in @('.smoke-runner', 'ISOLATED_COPY.flag')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Runner $marker))) {
            throw "runner 缺 $marker：$Runner（不是冒烟副本，拒绝维护）"
        }
    }
}

function Test-SmokeBusy {
    return (Test-Path -LiteralPath $LockFile)
}

# ---------------------------------------------------------------- 步骤 1：同步本地权威表
function Invoke-SyncData {
    Write-Step '--- 同步本地权威表（生产 app.db -> runner app.db）---'
    $tool = Join-Path $Runner 'ops\deploy\local_authority_tools.py'
    $src = Join-Path $ProjectRoot 'apps\my_app\db\app.db'
    $tgt = Join-Path $Runner 'apps\my_app\db\app.db'
    $py = Join-Path $Runner 'runtime\python312\python.exe'
    if (-not (Test-Path -LiteralPath $py)) { $py = Join-Path $ProjectRoot 'runtime\python312\python.exe' }

    if (-not (Test-Path -LiteralPath $tool)) { throw "runner 缺 local_authority_tools.py：$tool" }
    if (-not (Test-Path -LiteralPath $py)) { throw "找不到 Python：$py" }
    if (-not (Test-Path -LiteralPath $src)) { throw "找不到生产 app.db：$src" }
    if (-not (Test-Path -LiteralPath $tgt)) { throw "找不到 runner app.db：$tgt" }

    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & $py $tool check --json --source $src --target $tgt 2>&1
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prev }
    if ($code -ne 0 -and $code -ne 2) {
        throw "local_authority_tools check 失败（exit=$code）：$((@($raw) | Select-Object -Last 3) -join ' | ')"
    }

    $jsonLine = @($raw | ForEach-Object { "$_" } | Where-Object { $_.Trim().StartsWith('{') } | Select-Object -Last 1)
    if (-not $jsonLine) { throw "local_authority_tools check 没有输出 JSON，无法判断行数" }
    $info = $jsonLine | ConvertFrom-Json

    $drift = @()
    $bits = @()
    foreach ($p in @($info.info.tables.PSObject.Properties)) {
        $s = [int]$p.Value.source_rows
        $t = [int]$p.Value.target_rows
        $bits += ("{0} source={1} target={2}" -f $p.Name, $s, $t)
        if ($s -gt 0 -and $t -ne $s) { $drift += $p.Name }
    }
    Write-Step ("行数：" + ($bits -join '; '))

    if ($drift.Count -eq 0) {
        Write-Step '已是最新，无需迁移。'
        return $true
    }

    Write-Step ("落后：" + ($drift -join ', ') + "，执行 migrate（只写 runner，生产只读）")
    if (-not $Apply) { Write-Step '<干跑> 将执行 local_authority_tools.py migrate'; return $true }

    # 备份目录必须显式指定：local_authority_tools 的默认推导会落到 <target>\..\..\..\TMP
    # （= apps\TMP，通常不存在），再退回 Path.cwd()/TMP —— 计划任务的 cwd 是 System32，
    # 备份会写不进去或散落在奇怪的地方。这里固定在 runner TMP\maintenance-backup。
    $backupDir = Join-Path $TmpDir 'maintenance-backup'
    if (-not (Test-Path -LiteralPath $backupDir)) { New-Item -ItemType Directory -Force -Path $backupDir | Out-Null }

    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $py $tool migrate --source $src --target $tgt --backup-dir $backupDir 2>&1
        $mcode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prev }
    foreach ($ln in @($out)) { Write-Step "  $ln" }
    if ($mcode -ne 0) { throw "migrate 失败（exit=$mcode），见上方输出" }
    Write-Step '同步完成。'
    return $true
}

# ---------------------------------------------------------------- 步骤 2：跟进代码
function Assert-RunnerTreeClean {
    # -Daily 的「更新前」断言：只挡真实改动，纯 CRLF 噪声放行（Issue #365）。
    # 返回判定结果（调用方还要用它决定是否先修复行尾），不要丢弃。
    param([string]$When)
    $tree = Get-TrackedChangePaths -Repo $Runner
    if ($tree.Error) { throw "runner git status 失败（$When）：$($tree.Error)" }
    if ($tree.Dirty) {
        throw ("runner 工作树有真实改动（{0}），拒绝 -Daily：{1}" -f $When, ($tree.Paths -join ', '))
    }
    if ($tree.Raw.Count -gt 0) {
        Write-Step ("{0}：忽略 {1} 个纯行尾差异（CRLF 噪声）" -f $When, $tree.EolNoise)
    }
    return $tree
}

function Assert-RunnerSynced {
    # -Daily 的「更新后」断言：HEAD 必须等于 platform/main，且工作树无真实改动。
    param([string]$When)
    $null = Assert-RunnerTreeClean -When $When
    $head = (Invoke-Git @('rev-parse', 'HEAD'))
    $target = (Invoke-Git @('rev-parse', 'platform/main'))
    if ($head.Code -ne 0 -or $target.Code -ne 0) {
        throw "读 HEAD/platform/main 失败（$When）：$($head.Out) / $($target.Out)"
    }
    if ($head.Out -ne $target.Out) {
        throw ("runner HEAD {0} != platform/main {1}（{2}）" -f $head.Out, $target.Out, $When)
    }
    $short = $head.Out.Substring(0, [Math]::Min(7, $head.Out.Length))
    Write-Step ("回归断言通过（{0}）：HEAD=platform/main={1}" -f $When, $short)
}

function Invoke-UpdateCode {
    Write-Step '--- runner 代码跟进 platform/main ---'
    $head = (Invoke-Git @('rev-parse', '--short', 'HEAD'))
    if ($head.Code -ne 0) { throw "读 runner HEAD 失败：$($head.Out)" }

    # 2026-12-03（Issue #365）：系统 git 的 core.autocrlf=true 会在 checkout 时把
    # 文本写成 CRLF，另一套 git 读成「已修改」，维护脚本于是静默跳过更新。
    # 把 runner 的本地配置固定为 false，从源头消除噪声；行尾交给 .gitattributes。
    # 只在 -Apply 时写配置，干跑保持只读。
    if ($Apply) {
        try {
            if (Set-GitCoreAutocrlfFalse -Repo $Runner) {
                Write-Step 'runner core.autocrlf 已固定为 false（消除 CRLF 噪声）'
            }
        } catch {
            Write-Warn "固定 core.autocrlf=false 失败（继续）：$($_.Exception.Message)"
        }
    }

    if ($Daily -and $Apply) {
        $tree = Assert-RunnerTreeClean -When '更新前'
    } else {
        $tree = Get-TrackedChangePaths -Repo $Runner
    }
    if ($tree.Error) { throw "runner git status 失败：$($tree.Error)" }
    if ($tree.Dirty) {
        $preview = ($tree.Paths -join ', ')
        if ($preview.Length -gt 240) { $preview = $preview.Substring(0, 240) + '…' }
        if ($Daily -and $Apply) {
            throw "runner 工作树有真实改动（非行尾），拒绝 -Daily 静默跳过：$preview"
        }
        Write-Warn "runner 工作树有已跟踪改动用，跳过代码更新：$preview"
        return $false
    }
    if ($tree.Raw.Count -gt 0) {
        Write-Step ("忽略 {0} 个纯行尾差异（CRLF 噪声）" -f $tree.EolNoise)
        if (-not $Apply) {
            Write-Step ("<干跑> 将先按索引重写 {0} 个工作树文件，再 checkout" -f $tree.Raw.Count)
        } else {
            # 关键一步（#365 复审）：判定为纯行尾后，git checkout 仍会拒绝切换，
            # 必须先把工作树按索引重写干净。
            $repair = Repair-EolOnlyWorktree -Repo $Runner
            if ($repair.Repaired) {
                Write-Step ("已按索引重写 {0} 个纯行尾差异文件，工作树恢复干净" -f $repair.Count)
            }
        }
    }

    $fetch = (Invoke-Git @('fetch', 'platform', 'main'))
    if ($fetch.Code -ne 0) {
        Write-Warn "fetch platform main 失败，跳过代码更新：$($fetch.Out)"
        return $true
    }
    $target = (Invoke-Git @('rev-parse', '--short', 'platform/main'))
    if ($target.Code -ne 0) { throw "读 platform/main 失败：$($target.Out)" }

    if ($head.Out -eq $target.Out) {
        Write-Step "已是 platform/main（$($head.Out)）。"
        if ($Daily -and $Apply) { Assert-RunnerSynced -When '更新前' }
        return $true
    }
    if (-not $Apply) {
        Write-Step ("<干跑> 将 checkout --detach platform/main：{0} -> {1}" -f $head.Out, $target.Out)
        return $true
    }
    $co = (Invoke-Git @('checkout', '-q', '--detach', 'platform/main'))
    if ($co.Code -ne 0) { throw "checkout platform/main 失败：$($co.Out)" }
    Write-Step ("代码已更新：{0} -> {1}" -f $head.Out, $target.Out)
    if ($Daily) { Assert-RunnerSynced -When '更新后' }
    return $true
}

# ---------------------------------------------------------------- 步骤 3：清理 TMP
function Invoke-CleanTmp {
    Write-Step ("--- 清理 runner TMP（>{0} 天）---" -f $CleanTmpDays)
    if (-not (Test-Path -LiteralPath $TmpDir)) { Write-Step 'TMP 不存在，跳过。'; return $true }
    $cutoff = (Get-Date).AddDays(-$CleanTmpDays)
    # 只清「冒烟一次性产物」；watcher 日志/状态/pid、smoke.lock 与维护日志永不匹配。
    $patterns = @(
        'smoke_pytest_*', 'smoke_headless_*', 'smoke_result_*', 'smoke-pr-*',
        'smoke_*_start_all.*', 'smoke_*_stop_all.*',
        'smoke_*_portal_build.*', 'smoke_*_fe_build.*',
        'portable-*.out', 'portable-*.err', 'portable-*.log',
        '_bak_local_authority_*.json'
    )
    $victims = @()
    $dirs = @($TmpDir, (Join-Path $TmpDir 'maintenance-backup')) | Where-Object { Test-Path -LiteralPath $_ }
    foreach ($dir in $dirs) {
        foreach ($f in @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue)) {
            if ($f.LastWriteTime -ge $cutoff) { continue }
            foreach ($pat in $patterns) {
                if ($f.Name -like $pat) { $victims += $f; break }
            }
        }
    }
    if ($victims.Count -eq 0) { Write-Step '没有需要清理的文件。'; return $true }
    if (-not $Apply) {
        Write-Step ("<干跑> 将删除 {0} 个文件，最早 {1:yyyy-MM-dd HH:mm}" -f $victims.Count, ($victims | Sort-Object LastWriteTime | Select-Object -First 1).LastWriteTime)
        return $true
    }
    $freed = 0
    foreach ($f in $victims) {
        $freed += $f.Length
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
    }
    Write-Step ("已删除 {0} 个文件，释放 {1:N1} MB" -f $victims.Count, ($freed / 1MB))
    return $true
}

# ---------------------------------------------------------------- 步骤 4：重新铺装
function Invoke-Reprovision {
    Write-Step '--- 重新铺装 runner（provision-smoke-runner.ps1 -Apply）---'
    $prov = Join-Path $ProjectRoot 'ops\deploy\provision-smoke-runner.ps1'
    if (-not (Test-Path -LiteralPath $prov)) { throw "找不到铺装脚本：$prov" }
    if (-not $Apply) {
        $extra = $(if ($RebuildDb) { ' -RebuildDb' } else { '' })
        Write-Step ("<干跑> 将执行 provision-smoke-runner.ps1 -Apply -SkipHeadUpdate{0}" -f $extra)
        return $true
    }
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $prov, '-Apply', '-SkipHeadUpdate', '-RunnerPath', $Runner)
    if ($RebuildDb) { $argList += '-RebuildDb' }
    & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" @argList
    if ($LASTEXITCODE -ne 0) { throw "重新铺装失败（exit=$LASTEXITCODE）" }
    Write-Step '重新铺装完成。'
    return $true
}

# ---------------------------------------------------------------- 计划任务
function Install-MaintTask {
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    # 计划任务固定用「项目根」那份，而不是 runner 里随 PR 检出的副本：
    # runner 可能正被 watcher 切到某个 PR head，那份脚本不一定存在/稳定。
    # 但项目工作树也可能停在旧分支（脚本还没合并进来），此时退回 runner 副本：
    # runner 平时跟 platform/main，脚本就在里面；等项目树更新后重跑 -InstallTask 指回项目根。
    $scriptPath = Join-Path $ProjectRoot 'ops\deploy\maintain-smoke-runner.ps1'
    if (-not (Test-Path -LiteralPath $scriptPath)) {
        $fallback = Join-Path $Runner 'ops\deploy\maintain-smoke-runner.ps1'
        if (Test-Path -LiteralPath $fallback) {
            Write-Warn "项目根缺维护脚本，计划任务改指向 runner 副本：$fallback（项目树更新后请重跑 -InstallTask）"
            $scriptPath = $fallback
        } else {
            throw "找不到维护脚本：$ProjectRoot 与 $Runner 都没有 ops\deploy\maintain-smoke-runner.ps1"
        }
    }
    # 为什么 Action 不是 powershell.exe 本身（2026-12-03 复审 #369 补）：
    # 这两个任务的 LogonType 是 InteractiveToken，直接起控制台程序会让 Windows
    # 在桌面创建真实窗口；它们都在凌晨触发，等于每天 / 每周闪一次黑框。任务计划器
    # 自带的「隐藏」勾选只隐藏任务本身，不隐藏那个窗口（实测 Hidden=true 仍有
    # 非零 MainWindowHandle）。所以与 install-smoke-watcher.ps1 同款：经
    # ops\deploy\run-hidden.vbs（wscript.exe + 窗口样式 0）拉起；缺 VBS 直接
    # 拒绝注册，避免悄悄退回旧形态。
    $hiddenVbs = Join-Path $ProjectRoot 'ops\deploy\run-hidden.vbs'
    if (-not (Test-Path -LiteralPath $hiddenVbs)) {
        throw "找不到隐藏启动器：$hiddenVbs。它随仓库分发（ops\deploy\run-hidden.vbs）；缺了它注册出来就是「每天凌晨闪一次黑框」的旧形态，故拒绝注册。"
    }
    $wscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'
    $userId = "$env:USERDOMAIN\$env:USERNAME"
    $principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)

    $specs = @(
        @{
            Name = 'OLBR_SmokeMaintenance'
            Desc = 'D:\02 冒烟 runner 例行维护：同步本地权威表 + 跟进 main + 清理 TMP（零 token）'
            Args = ('-NoProfile -ExecutionPolicy Bypass -File "{0}" -Daily -Apply -Quiet' -f $scriptPath)
            Trigger = (New-ScheduledTaskTrigger -Daily -At '04:10')
        },
        @{
            Name = 'OLBR_SmokeReprovision'
            Desc = 'D:\02 冒烟 runner 每周重新铺装：修补 junction/配置/构建产物 + 同步数据 + 清理'
            Args = ('-NoProfile -ExecutionPolicy Bypass -File "{0}" -Reprovision -SyncData -CleanTmp -Apply -Quiet' -f $scriptPath)
            Trigger = (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At '04:40')
        }
    )
    foreach ($s in $specs) {
        $action = New-ScheduledTaskAction -Execute $wscriptExe `
            -Argument ('"{0}" "{1}" {2}' -f $hiddenVbs, $psExe, $s.Args) `
            -WorkingDirectory $ProjectRoot
        if ($WhatIfPreference) {
            Write-Step ('（WhatIf）将注册 {0}：wscript.exe "{1}" "{2}" {3}' -f $s.Name, $hiddenVbs, $psExe, $s.Args)
            continue
        }
        Register-ScheduledTask -TaskName $s.Name -Action $action -Trigger $s.Trigger `
            -Settings $settings -Principal $principal -Description $s.Desc -Force | Out-Null
        Write-Step ("已注册计划任务 {0}（{1}）" -f $s.Name, $(if ($s.Name -like '*Reprovision') { '每周日 04:40' } else { '每天 04:10' }))
        if ($Start) { Start-ScheduledTask -TaskName $s.Name; Write-Step "已启动 $($s.Name)" }
    }
}

function Show-Status {
    $head = (Invoke-Git @('rev-parse', '--short', 'HEAD'))
    $branch = (Invoke-Git @('rev-parse', '--abbrev-ref', 'HEAD'))
    Write-Host ''
    Write-Host '===== 冒烟 runner 维护状态 =====' -ForegroundColor Cyan
    Write-Host ("  项目根     {0}" -f $ProjectRoot)
    Write-Host ("  runner     {0}" -f $Runner)
    Write-Host ("  代码 HEAD  {0} ({1})" -f $head.Out, $branch.Out)
    Write-Host ("  冒烟锁     {0}" -f $(if (Test-SmokeBusy) { '存在（正在冒烟，维护会跳过）' } else { '无' }))
    $watcherPidFile = Join-Path $TmpDir 'smoke-watcher.pid'
    if (Test-Path -LiteralPath $watcherPidFile) {
        $wpid = ([IO.File]::ReadAllText($watcherPidFile)).Trim()
        $alive = $false
        if ($wpid -match '^\d+$') { $alive = [bool](Get-Process -Id ([int]$wpid) -ErrorAction SilentlyContinue) }
        Write-Host ("  watcher    pid {0} ({1})" -f $wpid, $(if ($alive) { 'alive' } else { 'dead' }))
    }
    foreach ($name in @('OLBR_SmokeWatcher', 'OLBR_SmokeMaintenance', 'OLBR_SmokeReprovision')) {
        $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Write-Host ("  任务 {0,-22} {1}" -f $name, $(if ($t) { $t.State } else { '未注册' }))
    }
    if (Test-Path -LiteralPath $LogFile) {
        Write-Host '  --- 最近维护日志 ---'
        Get-Content -LiteralPath $LogFile -Tail 6 | ForEach-Object { Write-Host ("    {0}" -f $_) }
    }
    Write-Host ''
}

# ---------------------------------------------------------------- 主流程
$explicit = $SyncData -or $UpdateCode -or $Reprovision -or $CleanTmp
if ($Daily) { $SyncData = $true; $UpdateCode = $true; $CleanTmp = $true; $explicit = $true }
if ($Apply -and -not $explicit -and -not $Status -and -not $InstallTask) {
    $SyncData = $true; $CleanTmp = $true
}

if ($Status) { Assert-Runner; Show-Status; exit 0 }
if ($InstallTask) {
    # worktree 是临时检出，注册进去的计划任务在 worktree 删除后就失效 —— 直接拒绝。
    if ($ProjectRoot -match '\\\.(agents|agent-worktrees)\\') {
        throw "不要从 worktree 注册计划任务：$ProjectRoot。请在项目根（或 runner 副本）执行 -InstallTask。"
    }
    Install-MaintTask; exit 0
}

Assert-Runner

if ((Test-SmokeBusy) -and -not $IgnoreLock) {
    Write-Step '检测到 TMP\smoke.lock：冒烟进行中，本轮维护跳过。'
    exit 0
}

$planned = @()
if ($Reprovision) { $planned += ('Reprovision{0}' -f $(if ($RebuildDb) { '+RebuildDb' } else { '' })) }
if ($UpdateCode) { $planned += 'UpdateCode' }
if ($SyncData) { $planned += 'SyncData' }
if ($CleanTmp) { $planned += ('CleanTmp>{0}d' -f $CleanTmpDays) }
if ($planned.Count -eq 0) {
    Write-Step '没有指定任何维护项；用 -Daily 或 -SyncData/-UpdateCode/-CleanTmp/-Reprovision 指定。'
    exit 0
}
if (-not $Apply) {
    Write-Step ("干跑：将执行 {0}（加 -Apply 才落盘/执行）" -f ($planned -join ' + '))
}

$failed = $false
foreach ($step in @(
        @{ On = $Reprovision; Run = { Invoke-Reprovision } }
        @{ On = $UpdateCode; Run = { Invoke-UpdateCode } }
        @{ On = $SyncData; Run = { Invoke-SyncData } }
        @{ On = $CleanTmp; Run = { Invoke-CleanTmp } }
    )) {
    if (-not $step.On) { continue }
    try { & $step.Run | Out-Null }
    catch { $failed = $true; Write-Bad $_.Exception.Message }
}

if ($failed) { exit 1 }
Write-Step '维护完成。'
exit 0
