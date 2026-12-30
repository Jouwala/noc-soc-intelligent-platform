# ---------------------------------------------------------------------------
# process-timeout.ps1 —— 带硬超时与进程树清理的外部命令执行器
# ---------------------------------------------------------------------------
# 供 smoke-watcher 加固使用（2026-12-28，无人值守交付）：
#   · git fetch 卡住会把整个冒烟队列阻塞在单个 PR 上（PR #520 实测）；
#   · smoke-local 自身卡住也需要总时限，不能永远等下去。
# 这里用 .NET Process + 异步读流实现：超时后 `taskkill /T /F` 杀整棵进程树，
# 再回收管道，避免只停等待而留下孤儿 git / postgres / uvicorn。
#
# 注意：PowerShell 5.1 兼容，不使用 ArgumentList（.NET Core 才有）。
# ---------------------------------------------------------------------------

function ConvertTo-ProcessArgument {
    param([AllowNull()][string]$Arg)
    if ($null -eq $Arg -or $Arg -eq '') { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    $escaped = [regex]::Replace($Arg, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Invoke-ProcessWithTimeout {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [string]$WorkingDirectory = '',
        [int]$TimeoutSec = 60,
        [hashtable]$Environment = @{}
    )
    $started = Get-Date
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $psi.Arguments = (($ArgumentList | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
    foreach ($key in @($Environment.Keys)) {
        $psi.EnvironmentVariables[[string]$key] = [string]$Environment[$key]
    }

    $result = @{
        ExitCode = -1
        TimedOut = $false
        StdOut = ''
        StdErr = ''
        DurationSec = 0.0
        Error = ''
    }
    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        $ms = [Math]::Max(1, $TimeoutSec) * 1000
        $exited = $proc.WaitForExit($ms)
        if (-not $exited) {
            $result.TimedOut = $true
            try {
                & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null
            } catch { }
            [void]$proc.WaitForExit(5000)
        }
        try { if ($outTask.Wait(5000)) { $result.StdOut = $outTask.Result } } catch { }
        try { if ($errTask.Wait(5000)) { $result.StdErr = $errTask.Result } } catch { }
        if (-not $result.TimedOut) {
            $result.ExitCode = $proc.ExitCode
        }
    } catch {
        $result.Error = $_.Exception.Message
    } finally {
        if ($proc) {
            try { if (-not $proc.HasExited) { & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null } } catch { }
            try { $proc.Dispose() } catch { }
        }
    }
    $result.DurationSec = [Math]::Round(((Get-Date) - $started).TotalSeconds, 1)
    return $result
}
