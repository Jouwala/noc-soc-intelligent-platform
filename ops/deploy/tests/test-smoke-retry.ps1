# ---------------------------------------------------------------------------
# smoke-retry.ps1 的行为测试（2026-12-28 Muse 2 复审回归）
# 关键回归：首次基础设施失败（start-all-error）→ 重试成功 exit=0，
#   即使 $finalClass 残留为 start-all-error，也绝不能把成功判成 infra 失败。
# 运行：powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy\tests\test-smoke-retry.ps1
# ---------------------------------------------------------------------------
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$lib = Join-Path $PSScriptRoot '..\lib\smoke-retry.ps1'
if (-not (Test-Path -LiteralPath $lib)) { throw "找不到被测模块：$lib" }
. $lib
$failures = 0
function Assert-True {
    param([bool]$Condition, [string]$Name)
    if ($Condition) { Write-Host ("  OK  {0}" -f $Name) } else { $script:failures++; Write-Host ("  FAIL {0}" -f $Name) }
}

# 回归：重试成功但旧分类残留 → 必须是成功，不是 infra 失败。
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 0 -TimedOut $false -FailureClass 'start-all-error')) '首次 start-all-error、重试 exit=0（残留分类）→ 不算 infra 失败'
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 0 -TimedOut $false -FailureClass 'smoke-timeout')) '成功时不因残留 smoke-timeout 判定失败'
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 0 -TimedOut $true -FailureClass 'smoke-timeout')) '退出码 0 优先于任何超时残留标记'

# 真正的 infra 失败。
foreach ($c in @('start-all-error', 'start-all-timeout', 'startup-timeout', 'smoke-timeout')) {
    Assert-True (Test-SmokeInfraFailure -ExitCode 1 -TimedOut $false -FailureClass $c) "失败分类 $c 属基础设施失败"
    Assert-True (Test-RetryableSmokeClass -FailureClass $c) "失败分类 $c 可自动重试"
}
Assert-True (Test-SmokeInfraFailure -ExitCode 124 -TimedOut $true -FailureClass '') 'watcher 总超时属基础设施失败'

# 真正的代码/迁移失败不自动重试。
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 1 -TimedOut $false -FailureClass 'alembic-diverged')) 'alembic-diverged 不按 infra 重试'
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 1 -TimedOut $false -FailureClass '')) '无失败分类按代码失败'
Assert-True (-not (Test-SmokeInfraFailure -ExitCode 2 -TimedOut $false -FailureClass '')) '预检拒绝不是代码失败'

# 模拟一次 while 循环：finalClass 逐轮重置。
$attemptClasses = @('start-all-error', '')
$exits = @(1, 0)
$finalClass = ''
$passed = $false
for ($i = 0; $i -lt 2; $i++) {
    $finalClass = ''
    $klass = $attemptClasses[$i]
    $exit = $exits[$i]
    if ($exit -eq 0) { $passed = $true; break }
    $finalClass = $klass
}
$infra = Test-SmokeInfraFailure -ExitCode $(if ($passed) { 0 } else { 1 }) -TimedOut $false -FailureClass $finalClass
Assert-True ($passed -and -not $infra) '循环模拟：首次 infra 失败→重试成功，结果 passed 且 infra=false'

if ($failures -gt 0) { Write-Host ("`nFAILED: {0}" -f $failures); exit 1 }
Write-Host "`nALL PASS"
exit 0
