# test-prod-untouched.ps1 —— ops/smoke/smoke.ps1 中 Test-ProdUntouched 的场景自测（#361）。
#
# 用途：验证 §8.4「80/443 未被冒烟触碰」的新判定规则：
#   1) #354 第二轮冒烟场景（开跑前快照为空、跑后出现路径为空的短命进程）不再误判；
#   2) 冒烟真正占用生产 80/443（副本进程监听）或生产监听被杀/被换时仍能检出；
#   3) 生产进程只换 pid（正常重启）、或生产侧在冒烟期间自行新增监听，不误判。
#
# 做法：用 PowerShell AST 从 smoke.ps1 里只提取 Test-ProdUntouched 的函数定义再执行，
# 不跑 smoke.ps1 本体（本机不需要装任何依赖，Windows PowerShell 5.1 / pwsh 7 均可）。
# 运行：powershell -NoProfile -File ops\smoke\tests\test-prod-untouched.ps1
# 退出码：全部通过 0；任一失败 1。

$ErrorActionPreference = 'Stop'
$smokePath = Join-Path (Split-Path $PSScriptRoot -Parent) 'smoke.ps1'
if (-not (Test-Path -LiteralPath $smokePath)) { throw "找不到 smoke.ps1：$smokePath" }

$tokens = $null; $parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($smokePath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors -and $parseErrors.Count -gt 0) { throw ("smoke.ps1 语法解析失败: " + $parseErrors[0].Message) }
$fn = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-ProdUntouched' }, $true)
if (-not $fn) { throw '未在 smoke.ps1 中找到 Test-ProdUntouched 函数' }
. ([scriptblock]::Create($fn.Extent.Text))

$script:failures = 0
function Assert-Case {
    param([string]$Name, [bool]$Cond)
    if ($Cond) { Write-Host "PASS $Name" }
    else { Write-Host "FAIL $Name" -ForegroundColor Red; $script:failures++ }
}

$root = 'D:\02_olbr_portal\.smoke'
$prodNginx = 'D:\02_olbr_portal\nginx-1.28.0\nginx.exe'

# 1) #354 第二轮冒烟实景：before 为空，after 出现路径为空的短命进程 9356 -> 通过，记为噪音
$c = Test-ProdUntouched -Before @() -After @('9356->') -SmokeRoot $root
Assert-Case 't354-scene-ok'    ($c.Ok -eq $true)
Assert-Case 't354-scene-noise' (@($c.Noise).Count -eq 1 -and $c.Noise[0] -eq '9356->')

# 2) 归属完全一致 -> 通过
$c = Test-ProdUntouched -Before @("19748->$prodNginx") -After @("19748->$prodNginx") -SmokeRoot $root
Assert-Case 'identical-ok' ($c.Ok -eq $true)

# 3) 生产进程正常重启只换 pid（exe 不变）-> 通过
$c = Test-ProdUntouched -Before @("100->$prodNginx") -After @("555->$prodNginx") -SmokeRoot $root
Assert-Case 'pid-churn-ok' ($c.Ok -eq $true)

# 4) 冒烟副本进程占上生产端口 -> 失败（SmokeOwn 命中）
$c = Test-ProdUntouched -Before @("19748->$prodNginx") -After @("19748->$prodNginx", "200->$root\nginx-1.28.0\nginx.exe") -SmokeRoot $root
Assert-Case 'smoke-occupy-fails' ($c.Ok -eq $false)
Assert-Case 'smoke-occupy-hit'   (@($c.SmokeOwn).Count -eq 1)

# 5) 生产监听被杀（after 为空）-> 失败（Gone 命中）
$c = Test-ProdUntouched -Before @("19748->$prodNginx") -After @() -SmokeRoot $root
Assert-Case 'prod-killed-fails' ($c.Ok -eq $false)
Assert-Case 'prod-killed-gone'  (@($c.Gone).Count -eq 1)

# 6) 生产监听被换成别的 exe -> 失败（Gone 命中）
$c = Test-ProdUntouched -Before @("1->$prodNginx") -After @('2->D:\other\app.exe') -SmokeRoot $root
Assert-Case 'prod-replaced-fails' ($c.Ok -eq $false)

# 7) 生产侧在冒烟期间自行启动（before 为空、after 出现生产 nginx）-> 通过，记为 Added
$c = Test-ProdUntouched -Before @() -After @("300->$prodNginx") -SmokeRoot $root
Assert-Case 'prod-started-ok'    ($c.Ok -eq $true)
Assert-Case 'prod-started-added' (@($c.Added).Count -eq 1)

# 8) 同一 exe 的监听数量变少（多 worker 少了一个）-> 失败
$c = Test-ProdUntouched -Before @("1->$prodNginx", "2->$prodNginx") -After @("1->$prodNginx") -SmokeRoot $root
Assert-Case 'count-drop-fails' ($c.Ok -eq $false)

if ($script:failures -gt 0) { Write-Host ("{0} 个用例失败" -f $script:failures) -ForegroundColor Red; exit 1 }
Write-Host '全部用例通过'
exit 0
