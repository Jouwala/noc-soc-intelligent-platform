<#
  install-deploy-watcher.ps1 —— 注册生产自动发布 Worker 计划任务 OLBR_DeployWatcher

  形态：每分钟触发一次 `deploy-watcher.ps1 -Once`，经 run-hidden.vbs 无窗口拉起；
        MultipleInstances=IgnoreNew 防止重叠（脚本内另有 TMP\deploy.lock 第二道门）。
  仅在生产根运行；脚本自身带 PRODUCTION.flag 保护。
  用法：
    powershell -NoProfile -File ops\deploy\install-deploy-watcher.ps1 -Status
    powershell -NoProfile -File ops\deploy\install-deploy-watcher.ps1 -Start
    powershell -NoProfile -File ops\deploy\install-deploy-watcher.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'OLBR_DeployWatcher',
    [switch]$Uninstall,
    [switch]$Status,
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$Watcher = Join-Path $Root 'ops\deploy\deploy-watcher.ps1'
$HiddenVbs = Join-Path $Root 'ops\deploy\run-hidden.vbs'
$PsExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$WscriptExe = Join-Path $env:SystemRoot 'System32\wscript.exe'

if (-not (Test-Path -LiteralPath (Join-Path $Root 'PRODUCTION.flag'))) { throw "当前目录不是生产根（$Root 缺 PRODUCTION.flag）。" }
if (-not (Test-Path -LiteralPath $Watcher)) { throw "找不到发布 Worker：$Watcher" }
if (-not (Test-Path -LiteralPath $HiddenVbs)) { throw "找不到隐藏启动器：$HiddenVbs" }

function Show-Status {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $t) { Write-Host "计划任务 '$TaskName' 不存在。"; return $false }
    $i = Get-ScheduledTaskInfo -TaskName $TaskName
    Write-Host "任务:     $TaskName"
    Write-Host "状态:     $($t.State)"
    Write-Host "上次运行: $($i.LastRunTime)  结果: 0x$('{0:X}' -f $i.LastTaskResult)  下次: $($i.NextRunTime)"
    Write-Host "动作:     $($t.Actions[0].Execute) $($t.Actions[0].Arguments)"
    $log = Join-Path $Root 'TMP\deploy-watcher.log'
    if (Test-Path -LiteralPath $log) {
        Write-Host '--- TMP\deploy-watcher.log 末尾 10 行 ---'
        Get-Content -LiteralPath $log -Tail 10
    }
    return $true
}

if ($Status) { $null = Show-Status; exit 0 }
if ($Uninstall) {
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) {
        if ($t.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "已删除计划任务 '$TaskName'。"
    } else { Write-Host "计划任务 '$TaskName' 本来就不存在。" }
    exit 0
}

$userId = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $WscriptExe `
    -Argument ('"{0}" "{1}" -NoProfile -ExecutionPolicy Bypass -File "{2}" -Once' -f $HiddenVbs, $PsExe, $Watcher) `
    -WorkingDirectory $Root
# 每分钟重复；RepetitionDuration 省略 = 无限期重复（任务计划器语义）。
$trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.State -eq 'Running') { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "旧的 '$TaskName' 已移除，准备重建。"
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description '无人值守自动发布：轮询 main，ff-only 更新生产、构建/迁移/重启/自检，失败自动回滚（0 token）' | Out-Null
Write-Host "已注册计划任务 '$TaskName'（用户 $userId，每分钟一次，IgnoreNew）。"
if ($Start) {
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 3
    Write-Host '已启动首轮。'
}
$null = Show-Status
