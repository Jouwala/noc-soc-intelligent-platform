# install.ps1 —— 一键安装/修复/启动（Windows 副本）
# 双击根目录 install.bat 即可：装离线依赖 -> 生成自签证书 -> 启动 -> 打开浏览器。
# 幂等：重复运行只补缺失项（依赖按 requirements.lock.txt 哈希判重、证书已有不重生），
# 升级覆盖代码后重跑本脚本即可完成依赖更新与启动；数据（.env、runtime\pgdata、
# runtime\portal-auth-data）不在本脚本触碰范围内。
[CmdletBinding()]
param([switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $Root

function Write-Step($m) { Write-Host "[*] $m" }
function Write-Ok($m)   { Write-Host "[OK] $m" }

if (Test-Path -LiteralPath (Join-Path $Root 'PRODUCTION.flag')) {
    throw '检测到 PRODUCTION.flag：这是生产目录，一键安装只用于副本/全新安装，拒绝执行'
}

$PyExe = Join-Path $Root 'runtime\python312\python.exe'
$NodeExe = Join-Path $Root 'runtime\node\node.exe'
$PgCtl = Join-Path $Root 'runtime\postgresql16\bin\pg_ctl.exe'
$NginxExe = Join-Path $Root 'runtime\nginx-1.28.0\nginx.exe'
foreach ($p in @($PyExe, $NodeExe, $PgCtl, $NginxExe)) {
    if (-not (Test-Path -LiteralPath $p)) {
        throw "缺运行时文件 $p —— 请确认下载的是单包版（all-in-one），或已把运行时包解压到 runtime\ 下"
    }
}
Write-Ok '运行时齐全（python/node/postgresql/nginx）'

# 1) 离线依赖：lock 文件哈希变了才重装
$LockFile = Join-Path $Root 'apps\my_app\requirements.lock.txt'
$Marker = Join-Path $Root 'runtime\.deps-installed'
$LockHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $LockFile).Hash
$InstalledHash = if (Test-Path -LiteralPath $Marker) { (Get-Content -LiteralPath $Marker -Raw).Trim() } else { '' }
if ($InstalledHash -eq $LockHash) {
    Write-Ok 'Python 依赖已是最新，跳过安装'
} else {
    Write-Step '安装 Python 依赖（离线 wheels，首次约 1-3 分钟）...'
    & $PyExe -m pip install --no-index --find-links (Join-Path $Root 'wheels') -r $LockFile
    if ($LASTEXITCODE -ne 0) { throw "pip install 失败（exit=$LASTEXITCODE）" }
    Set-Content -LiteralPath $Marker -Value $LockHash -Encoding ascii
    Write-Ok 'Python 依赖安装完成'
}

# 2) 自签证书：已有不重生（重生会让浏览器重新警告）
$Cert = Join-Path $Root 'runtime\nginx-1.28.0\certs\portal.crt'
if (Test-Path -LiteralPath $Cert) {
    Write-Ok 'TLS 自签证书已存在，跳过生成'
} else {
    Write-Step '生成 TLS 自签证书...'
    & $PyExe (Join-Path $Root 'ops\deploy\make-selfsigned-cert.py')
    if ($LASTEXITCODE -ne 0) { throw "证书生成失败（exit=$LASTEXITCODE）" }
    Write-Ok 'TLS 自签证书生成完成'
}

# 3) 启动（start_all.ps1 幂等：已在跑的服务不重复拉起）
Write-Step '启动服务...'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'ops\deploy\start_all.ps1')
if ($LASTEXITCODE -ne 0) { throw "启动失败（exit=$LASTEXITCODE），见 TMP\portable-*.err" }

# 4) 等门户可达后打开浏览器
$Url = 'http://localhost:8080/uniplam/'
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch { Start-Sleep -Seconds 2 }
}
if ($ready) { Write-Ok "门户已就绪：$Url" }
else { Write-Host "[!] 门户暂未响应，请稍后手动打开 $Url（或查 TMP\portable-*.err）" }

Write-Host ''
Write-Host '============================================================'
Write-Host ' 安装完成。入口：'
Write-Host '   统一门户 http://localhost:8080/uniplam/'
Write-Host '   Data Insight http://localhost:8080/myapp/'
Write-Host '   团队门户 http://localhost:8080/v3/olbrportal/'
Write-Host ' 首次登录：admin / Admin@12345（首次登录强制改密）'
Write-Host ' 日常启停：start.bat / stop.bat；升级后重跑 install.bat 即可。'
Write-Host '============================================================'

if ($ready -and -not $NoBrowser) { Start-Process $Url }
