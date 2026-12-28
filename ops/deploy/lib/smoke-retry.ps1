# ---------------------------------------------------------------------------
# smoke-retry.ps1 —— 冒烟失败分类判定（纯函数，供 smoke-watcher 与测试共用）
# ---------------------------------------------------------------------------
# 2026-12-28 复审阻断：首次基础设施失败后重试成功，旧的 $finalClass 仍残留，
# 会导致「真正通过」被误判为 infra 失败。这里用 ExitCode 优先的纯函数把判定
# 固定下来：只有非零退出（或超时）才可能是基础设施失败，成功永远不是。

function Get-RetryableSmokeClasses {
    return @('start-all-error', 'start-all-timeout', 'startup-timeout', 'smoke-timeout')
}

function Test-RetryableSmokeClass {
    param([string]$FailureClass)
    return ((Get-RetryableSmokeClasses) -contains $FailureClass)
}

function Test-SmokeInfraFailure {
    param(
        [int]$ExitCode,
        [bool]$TimedOut = $false,
        [string]$FailureClass = ''
    )
    # 成功（exit=0）在任何残留分类下都不是基础设施失败。
    if ($ExitCode -eq 0) { return $false }
    if ($TimedOut) { return $true }
    if (-not $FailureClass) { return $false }
    return (Test-RetryableSmokeClass -FailureClass $FailureClass)
}
