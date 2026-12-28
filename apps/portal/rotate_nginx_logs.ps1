# rotate_nginx_logs.ps1 - bound the size of THIS host's nginx access log.
#
# nginx.conf writes logs/access.log. An older copy of this script looked only
# for logs/access-$hostname.log, so the live file grew for weeks while the
# scheduled task reported nothing to rotate. Rotate every access log this host
# may still be writing. Do not touch error.log.
#
# How it rotates without touching nginx (nginx holds the file open, so a plain
# Move-Item would fail with a sharing violation):
#   1. copy the live log to access-<stamp>.log
#   2. truncate the original in place through a FileStream opened with a ReadWrite
#      share. nginx opens log files with FILE_APPEND_DATA, so its next buffered
#      flush lands at the new end of file: no reload, no restart, no lost lines.
#   3. zip the copy, delete the plain copy, prune zips older than KeepDays.
#
# ASCII only on purpose: Windows PowerShell 5.1 reads a BOM-less .ps1 as ANSI.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File rotate_nginx_logs.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File rotate_nginx_logs.ps1 -DryRun
param(
    [string]$Prefix = '',
    [int]$MinSizeMB = 20,
    [int]$KeepDays = 14,
    [switch]$DryRun
)

if (-not $Prefix) {
    $RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
    $Prefix = (Join-Path $RepoRoot 'nginx-1.28.0') + '\'
}

$ErrorActionPreference = 'Continue'
$logDir = Join-Path $Prefix 'logs'
if (-not (Test-Path -LiteralPath $logDir)) {
    Write-Output "[skip] log dir missing: $logDir"
    exit 0
}

$names = @('access', ('access-' + $env:COMPUTERNAME))
$seen = @{}
$rotated = 0
$skipped = 0

foreach ($name in $names) {
    $current = Join-Path $logDir ($name + '.log')
    $key = $current.ToLowerInvariant()
    if ($seen.ContainsKey($key)) { continue }
    $seen[$key] = $true
    if (-not (Test-Path -LiteralPath $current)) {
        Write-Output "[skip] no access log yet: $current"
        $skipped++
        continue
    }
    $size = (Get-Item -LiteralPath $current).Length
    $sizeMB = [math]::Round($size / 1MB, 2)
    if ($size -lt ($MinSizeMB * 1MB)) {
        Write-Output "[skip] $current is $sizeMB MB (below the $MinSizeMB MB threshold)"
        $skipped++
        continue
    }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $archive = Join-Path $logDir ($name + '-' + $stamp + '.log')
    $zip = $archive + '.zip'
    if ($DryRun) {
        Write-Output "[dry-run] would rotate $current ($sizeMB MB) -> $zip"
        $rotated++
        continue
    }
    try {
        Copy-Item -LiteralPath $current -Destination $archive -Force -ErrorAction Stop
    } catch {
        Write-Output "[FAIL] copy failed, log left untouched: $current : $($_.Exception.Message)"
        exit 1
    }
    try {
        $fs = [System.IO.File]::Open($current,
            [System.IO.FileMode]::Truncate,
            [System.IO.FileAccess]::Write,
            [System.IO.FileShare]::ReadWrite)
        $fs.Flush()
        $fs.Close()
    } catch {
        Write-Output "[FAIL] truncate failed, archive kept at $archive : $($_.Exception.Message)"
        exit 1
    }
    Compress-Archive -Path $archive -DestinationPath $zip -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $zip) {
        Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
    } else {
        Write-Output "[warn] zip failed, keeping plain archive $archive"
    }
    Write-Output "[ok] rotated $current ($sizeMB MB) -> $zip"
    $rotated++
}

$cutoff = (Get-Date).AddDays(-$KeepDays)
$old = @(Get-ChildItem -LiteralPath $logDir -Filter 'access-*.log.zip' -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTime -lt $cutoff })
if (-not $DryRun) {
    foreach ($f in $old) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
}
Write-Output ("[done] rotated={0} skipped={1} pruned={2} dryrun={3}" -f $rotated, $skipped, $old.Count, [bool]$DryRun)
exit 0
