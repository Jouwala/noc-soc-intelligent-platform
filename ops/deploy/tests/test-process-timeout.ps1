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

# 子进程再拉起一个长期运行的孙进程，验证超时后 taskkill /T 把整棵树杀干净。
$childPidFile = Join-Path $env:TEMP ('dsh_timeout_child_' + [Guid]::NewGuid().ToString('N') + '.pid')
$spawnGrandchild = "`$c = Start-Process -FilePath '$ps' -ArgumentList '-NoProfile','-Command','Start-Sleep -Seconds 120' -PassThru -WindowStyle Hidden; Set-Content -LiteralPath '$childPidFile' -Value `$c.Id -Encoding ASCII; Start-Sleep -Seconds 120"
$started = Get-Date
$slow = Invoke-ProcessWithTimeout -FilePath $ps -ArgumentList @('-NoProfile', '-Command', $spawnGrandchild) -TimeoutSec 3
$elapsed = ((Get-Date) - $started).TotalSeconds
Assert-True ($slow.TimedOut) '慢命令被判定超时'
Assert-True ($elapsed -lt 12) '超时后及时返回' ("elapsed={0:N1}s" -f $elapsed)
$grandchildPid = 0
if (Test-Path -LiteralPath $childPidFile) { try { $grandchildPid = [int](Get-Content -LiteralPath $childPidFile -Raw).Trim() } catch { } }
Start-Sleep -Milliseconds 800
$grandchildAlive = ($grandchildPid -gt 0) -and [bool](Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue)
if ($grandchildAlive) { try { Stop-Process -Id $grandchildPid -Force -ErrorAction SilentlyContinue } catch { } }
Remove-Item -LiteralPath $childPidFile -Force -ErrorAction SilentlyContinue
Assert-True ($grandchildPid -gt 0) '已捕获孙进程 pid' "pid=$grandchildPid"
Assert-True (-not $grandchildAlive) '超时后孙进程也被杀掉' "pid=$grandchildPid 仍存活"

if ($failures -gt 0) {
    Write-Host ("`nFAILED: {0}" -f $failures)
    exit 1
}
Write-Host "`nALL PASS"
exit 0
