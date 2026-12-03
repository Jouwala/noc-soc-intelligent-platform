<#
  set-tasks-hidden.ps1 — 把「直接起控制台程序」的项目计划任务改成经 run-hidden.vbs 隐藏启动
  ============================================================================
  背景（2026-12-03 实测）
  ----------------------
  计划任务的 LogonType 是 Interactive（登录用户身份运行），只要 Action 直接是
  powershell.exe / cmd.exe / python.exe 这类控制台程序，Windows 就会在桌面上创建
  一个真实控制台窗口 —— 每次触发闪一次，常驻任务则一直挂着一个黑框。

  任务计划器自带勾选「隐藏」**没有用**：实测 Hidden=true 的任务仍然有可见窗口
  （MainWindowHandle != 0）。本仓库既有的 `*_hidden.vbs`（nginx_monitor_hidden.vbs、
  start_ensure_hidden.vbs 等）就是为此存在：用 wscript.exe（GUI 子系统）拉起，
  WScript.Shell.Run 的窗口样式给 0，子进程的控制台窗口不显示。

  本脚本把同一套做法推广到所有「历史遗留、直接起控制台程序」的项目任务。
  它只改 Action（换成 wscript.exe + ops\deploy\run-hidden.vbs + 原命令），
  触发方式、运行身份、设置项一律保留；用 Set-ScheduledTask 原地更新，
  不会打断正在运行的实例（2026-12-03 实测：swap 后原进程仍存活）。

  用法：
    powershell -NoProfile -File ops\deploy\set-tasks-hidden.ps1 -Status   # 只看，不改
    powershell -NoProfile -File ops\deploy\set-tasks-hidden.ps1           # 就地改成隐藏启动
    powershell -NoProfile -File ops\deploy\set-tasks-hidden.ps1 -TaskName OLBR_MuseJobRunner

  回滚：每个任务改之前会把原 XML 存到 TMP\task-xml-backup\<任务名>.xml，
  需要还原时：Register-ScheduledTask -TaskName <名> -Xml (Get-Content <备份>.xml -Raw)
  （先 Unregister-ScheduledTask -TaskName <名> -Confirm:$false）
#>
[CmdletBinding()]
param(
    [string[]]$TaskName,
    [switch]$Status
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$HiddenVbs = Join-Path $PSScriptRoot 'run-hidden.vbs'
$Wscript = Join-Path $env:SystemRoot 'System32\wscript.exe'
$BackupDir = Join-Path $Root 'TMP\task-xml-backup'

if (-not (Test-Path -LiteralPath $HiddenVbs)) { throw "找不到隐藏启动器：$HiddenVbs" }

# 默认清单：本项目 / 本项目任务所依赖的、当前确实会弹窗的那些交互式任务。
# 已用 *_hidden.vbs 包装过的不在清单里（它们本来就是隐藏的）。
if (-not $TaskName -or $TaskName.Count -eq 0) {
    $TaskName = @(
        'OLBR_SmokeWatcher',        # 常驻冒烟轮询器：原来一直挂着一个 powershell 黑框
        'OLBR_MuseJobRunner',       # 每 60 秒触发一次：原来每分钟闪一次
        'OLBR_PostCutoverCheck',    # 每天 07:30 的 cmd.exe /c
        'DailyAvailability_Charts', # 每天 07:00 的 python.exe（ORANGE 出图）
        'MyApp_AuthHealthCheck',    # 每天一次的 .bat
        'MyApp_AutoStart',          # 登录时的 .bat
        'Nginx_LogRotate',          # 每天一次的 powershell
        'OLBR_SmokeMaintenance',    # 每天 04:10 的 powershell -Daily（2026-12-03 复审 #369 补）
        'OLBR_SmokeReprovision'     # 每周日 04:40 的 powershell -Reprovision（2026-12-03 复审 #369 补）
    )
}

function Get-HiddenCommandLine {
    param($Action)
    $exe = $Action.Execute.Trim()
    if ($exe.StartsWith('"') -and $exe.EndsWith('"') -and $exe.Length -gt 1) { $exe = $exe.Substring(1, $exe.Length - 2) }
    $line = ('"{0}" "{1}"' -f $HiddenVbs, $exe)
    if ($Action.Arguments) { $line = $line + ' ' + $Action.Arguments }
    return $line
}

function Test-AlreadyHidden {
    param($Action)
    return ($Action.Execute -match 'wscript\.exe$' -and $Action.Arguments -match 'run-hidden\.vbs')
}

if (-not (Test-Path -LiteralPath $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null }

foreach ($name in $TaskName) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task) { Write-Host "[跳过] $name ：本机没有这个计划任务"; continue }

    $actions = @($task.Actions)
    $pending = @($actions | Where-Object { -not (Test-AlreadyHidden $_) })
    if ($pending.Count -eq 0) {
        Write-Host "[已隐藏] $name"
        continue
    }

    if ($Status) {
        foreach ($a in $pending) {
            Write-Host ("[待改] {0} ： {1} {2}" -f $name, $a.Execute, $a.Arguments)
        }
        continue
    }

    # 备份原 XML（回滚用）
    $backup = Join-Path $BackupDir ($name + '.xml')
    try { Export-ScheduledTask -TaskName $name | Set-Content -LiteralPath $backup -Encoding Unicode -Force } catch {
        Write-Host "[警告] $name 备份失败：$($_.Exception.Message)（继续改，但回滚要靠 git/手工）"
    }

    $newActions = @()
    foreach ($a in $actions) {
        if (Test-AlreadyHidden $a) { $newActions += $a; continue }
        $line = Get-HiddenCommandLine $a
        $new = New-ScheduledTaskAction -Execute $Wscript -Argument $line
        if ($a.WorkingDirectory) { $new.WorkingDirectory = $a.WorkingDirectory }
        $newActions += $new
    }

    try {
        Set-ScheduledTask -TaskName $name -Action $newActions | Out-Null
        Write-Host ("[已改] {0} -> wscript.exe + run-hidden.vbs（原进程不受影响）" -f $name)
    } catch {
        Write-Host ("[失败] {0} ： {1}" -f $name, $_.Exception.Message)
    }
}

if ($Status) {
    Write-Host ''
    Write-Host ("隐藏启动器：{0}" -f $HiddenVbs)
}
Write-Host '完成。'
