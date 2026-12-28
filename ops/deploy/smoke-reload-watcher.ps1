<#
  smoke-reload-watcher.ps1 — 改完 smoke-watcher 后一条命令重载常驻进程
  用法：powershell -NoProfile -File ops\deploy\smoke-reload-watcher.ps1
#>
$ErrorActionPreference = 'Stop'
$install = Join-Path $PSScriptRoot 'install-smoke-watcher.ps1'
if (-not (Test-Path -LiteralPath $install)) { throw "找不到 $install" }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $install -Start
if ($LASTEXITCODE -ne 0) {
    throw "smoke-watcher 重载失败（install 退出码=$LASTEXITCODE）。重载必须从 .smoke 副本运行，生产根的旧 watcher 不会因此被替换。"
}
Write-Host ''
Write-Host '建议立刻看队列：'
Write-Host '  powershell -NoProfile -File ops\deploy\smoke-queue-status.ps1'
