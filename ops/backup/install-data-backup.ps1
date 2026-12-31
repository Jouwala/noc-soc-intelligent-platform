<#
  install-data-backup.ps1 —— 注册生产每日数据备份计划任务 OLBR_DataBackup

  仅在带 PRODUCTION.flag 的生产根运行。任务默认每天 01:30（本机时间）经
  ops\deploy\run-hidden.vbs 无窗口拉起 ops\backup\daily_backup.ps1；
  MultipleInstances=IgnoreNew，脚本内另有 OutDir\.backup.lock 第二道门。

  用法：
    powershell -NoProfile -File ops\backup\install-data-backup.ps1 -Status
    powershell -NoProfile -File ops\backup\install-data-backup.ps1 -DryRun
    powershell -NoProfile -File ops\backup\install-data-backup.ps1
    powershell -NoProfile -File ops\backup\install-data-backup.ps1 -Start
    powershell -NoProfile -File ops\backup\install-data-backup.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'OLBR_DataBackup',
    [string]$OutDir = '',
    [string]$At = '01:30',
    [ValidateRange(1, 3650)]
    [int]$RetentionDays = 14,
    [ValidateRange(1, 100)]
    [int]$MinCopies = 3,
    [switch]$Status,
    [switch]$DryRun,
    [switch]$Start,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$BackupScript = Join-Path $Root 'ops\backup\daily_backup.ps1'
$HiddenVbs = Join-Path $Root 'ops\deploy\run-hidden.vbs'
$PsExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$WscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'
if (-not $OutDir) { $OutDir = Join-Path (Split-Path -Parent $Root) '02_olbr_backups' }
$OutDir = [System.IO.Path]::GetFullPath($OutDir).TrimEnd('\')

if (-not (Test-Path -LiteralPath (Join-Path $Root 'PRODUCTION.flag'))) {
    throw "当前目录不是生产根（$Root 缺 PRODUCTION.flag），拒绝注册生产计划任务。"
}
if (-not (Test-Path -LiteralPath $BackupScript)) { throw "找不到备份脚本：$BackupScript" }
if (-not (Test-Path -LiteralPath $HiddenVbs)) { throw "找不到隐藏启动器：$HiddenVbs" }

if ($At -notmatch '^(?:[01]\d|2[0-3]):[0-5]\d$') { throw "-At 必须是 HH:mm（24 小时制），当前：$At" }
$atTime = [datetime]::ParseExact($At, 'HH:mm', [System.Globalization.CultureInfo]::InvariantCulture)
$nextRun = Get-Date -Hour $atTime.Hour -Minute $atTime.Minute -Second 0 -Millisecond 0
if ($nextRun -le (Get-Date)) { $nextRun = $nextRun.AddDays(1) }

$PgBin = Join-Path $Root 'runtime\postgresql16\bin'
if (-not (Test-Path -LiteralPath (Join-Path $PgBin 'pg_dump.exe'))) {
    $PgBin = 'C:\Program Files\PostgreSQL\16\bin'
}
if (-not (Test-Path -LiteralPath (Join-Path $PgBin 'pg_dump.exe'))) {
    throw '找不到 PostgreSQL 16 的 pg_dump.exe。'
}
$pythonCmd = Get-Command python.exe -ErrorAction SilentlyContinue
if (-not $pythonCmd) { throw '找不到 python.exe，无法注册备份任务。' }
$PythonExe = $pythonCmd.Source

$arguments = '"{0}" "{1}" -NoProfile -ExecutionPolicy Bypass -File "{2}" -OutDir "{3}" -PgBin "{4}" -PythonExe "{5}" -RetentionDays {6} -MinCopies {7}' -f `
    $HiddenVbs, $PsExe, $BackupScript, $OutDir, $PgBin, $PythonExe, $RetentionDays, $MinCopies

function Show-Status {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $t) {
        Write-Host "计划任务 '$TaskName' 不存在。"
        return $false
    }
    $i = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction SilentlyContinue
    Write-Host "任务:     $TaskName"
    Write-Host "状态:     $($t.State)"
    Write-Host "上次运行: $($i.LastRunTime)  结果: 0x$('{0:X}' -f $i.LastTaskResult)  下次: $($i.NextRunTime)"
    Write-Host "动作:     $($t.Actions[0].Execute) $($t.Actions[0].Arguments)"
    $stateFile = Join-Path $OutDir 'state\last-backup.json'
    if (Test-Path -LiteralPath $stateFile) {
        $s = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        Write-Host "最近备份: status=$($s.status) id=$($s.backup_id) finished=$($s.finished_utc) published=$($s.published)"
        if ($s.error) { Write-Host "最近错误: $($s.error)" }
    }
    $log = Join-Path $OutDir 'logs\backup.log'
    if (Test-Path -LiteralPath $log) {
        Write-Host '--- backup.log 末尾 12 行 ---'
        Get-Content -LiteralPath $log -Tail 12 -Encoding UTF8
    }
    return $true
}

if ($Status) { $null = Show-Status; exit 0 }
if ($Uninstall) {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) {
        if ($t.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "已删除计划任务 '$TaskName'（备份文件与保留策略不动）。"
    } else { Write-Host "计划任务 '$TaskName' 本来就不存在。" }
    exit 0
}

if ($DryRun) {
    Write-Host '=== 计划任务注册干跑（不写系统、不创建目录） ==='
    Write-Host "任务名：$TaskName"
    Write-Host "首次运行：$($nextRun.ToString('yyyy-MM-dd HH:mm:ss'))（之后每天同时刻，本机时间）"
    Write-Host "程序：$WscriptExe"
    Write-Host "参数：$arguments"
    Write-Host "保留策略：$RetentionDays 天，至少 $MinCopies 份完整备份"
    exit 0
}

$userId = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $WscriptExe -Argument $arguments -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Daily -At $nextRun
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 2 `
    -RestartInterval (New-TimeSpan -Minutes 10) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "旧的 '$TaskName' 已移除，准备重建。"
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description '生产数据每日备份：PostgreSQL 全量逻辑快照 + 本地权威 SQLite + 门户 auth；成功后按保留策略清理过期备份集' | Out-Null
Write-Host "已注册计划任务 '$TaskName'（用户 $userId，每天 $At 本机时间，IgnoreNew）。"
if ($Start) {
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 3
    Write-Host '已手动启动首轮（实际耗时取决于 pg_dump，请用 -Status 跟踪）。'
}
$null = Show-Status
