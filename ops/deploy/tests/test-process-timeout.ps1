# ---------------------------------------------------------------------------
# process-timeout.ps1 的行为测试（无人值守加固，2026-12-28）
#   1. 正常退出保留 exit code / stdout / stderr；
#   2. 超时能杀掉子进程并返回 TimedOut，而不是永久等待；
#   3. 环境变量能传给子进程（GIT_TERMINAL_PROMPT=0 / SMOKE_* 依赖它）。
# 运行：powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy\tests\test-process-timeout.ps1
# ---------------------------------------------------------------------------
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$lib = Join-Path $PSScriptRoot '..\lib\process-timeout.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "找不到被测模块：$lib" }
. $lib

$failures = 0
function Assert-True {
    param([bool]$Condition, [string]$Name, [string]$Detail = '')
    if ($Condition) { Write-Host ("  OK  {0}" -f $Name) }
    else { $script:failures++; Write-Host ("  FAIL {0} {1}" -f $Name, $Detail) }
}

$ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

$ok = Invoke-ProcessWithTimeout -FilePath $ps -ArgumentList @('-NoProfile', '-Command', "Write-Output 'hello-out'; [Console]::Error.WriteLine('hello-err'); exit 7") -TimeoutSec 15
Assert-True (-not $ok.TimedOut) '正常命令不超时'
Assert-True ($ok.ExitCode -eq 7) '非零退出码保留' "exit=$($ok.ExitCode)"
Assert-True ($ok.StdOut -match 'hello-out') 'stdout 被捕获' $ok.StdOut
Assert-True ($ok.StdErr -match 'hello-err') 'stderr 被捕获' $ok.StdErr

$envTest = Invoke-ProcessWithTimeout -FilePath $ps -ArgumentList @('-NoProfile', '-Command', 'Write-Output $env:SMOKE_TEST_FLAG') -TimeoutSec 15 -Environment @{ SMOKE_TEST_FLAG = 'flag-123' }
Assert-True ($envTest.StdOut -match 'flag-123') '环境变量传给子进程' $envTest.StdOut

# 子进程自己再拉一个孙进程，验证超时后 taskkill /T 把树杀干净（约 1s，不能等 30s）。
$marker = 'dsh_timeout_' + [Guid]::NewGuid().ToString('N')
$started = Get-Date
$slow = Invoke-ProcessWithTimeout -FilePath $ps -ArgumentList @('-NoProfile', '-Command', "cmd /c ping -n 30 127.0.0.1 > `$null") -TimeoutSec 2
$elapsed = ((Get-Date) - $started).TotalSeconds
Assert-True ($slow.TimedOut) '慢命令被判定超时'
Assert-True ($elapsed -lt 12) '超时后及时返回' ("elapsed={0:N1}s" -f $elapsed)

if ($failures -gt 0) {
    Write-Host ("`nFAILED: {0}" -f $failures)
    exit 1
}
Write-Host "`nALL PASS"
exit 0
