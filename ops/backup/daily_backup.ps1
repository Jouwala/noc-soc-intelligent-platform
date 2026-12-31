<#
  daily_backup.ps1 —— 生产数据每日备份（PostgreSQL + 本地权威 SQLite + 门户 auth）
  =============================================================================
  一个备份集 = 一个时间戳目录（OutDir\sets\yyyyMMdd-HHmmss）：
    myapp.dump                PostgreSQL 自定义格式逻辑快照（pg_dump -Fc）
    myapp.dump.searchpath     源库 role 级 search_path，恢复时补回
    local-authority.db        my_app 三张本地权威表（凭据/任务排程/收件人）
    portal-auth.db            门户 auth 库（整库在线一致快照，含 WAL 已提交事务）
    sqlite-meta.json          SQLite 快照的表数/行数/完整性结果（不含行内容）
    SHA256SUMS                数据文件校验值
    manifest.json             备份元数据（无口令/Token/账号值）
    .complete                 最后写入的完成标记；没有它的目录不会被当成有效备份

  关键性质：
  - 所有组件先写到 OutDir\_staging\<id>-<随机>，全部成功并写 .complete 后，
    才整目录 Move 到 OutDir\sets\<id>；失败只清理本次 staging，旧备份不动。
  - 保留策略只删除 OutDir\sets 下符合 yyyyMMdd-HHmmss 命名、带 .complete、
    且超过 RetentionDays 的备份集；无论多旧，最近 MinCopies 份完整备份必定保留。
   不删除非本脚本命名的目录/文件，也不在本次备份失败时执行清理。
  - OutDir 不含在仓库内；根目录会收紧为当前用户/SYSTEM/Administrators 的 ACL。
  - 日志与 last-backup.json 不记录数据库口令、Token 或表行内容。
  - 失败/降级时调用 backup_alert.py 走现有内部微信通道告警；告警失败只写 WARN，
    不改变备份状态和退出码。success 不告警；-AlertMode off 可关闭，dry-run 只打印。

  用法（生产根安装计划任务见 install-data-backup.ps1）：
    powershell -NoProfile -File ops\backup\daily_backup.ps1 -DryRun
    powershell -NoProfile -File ops\backup\daily_backup.ps1
    powershell -NoProfile -File ops\backup\daily_backup.ps1 -RetentionDays 14 -MinCopies 3
#>
[CmdletBinding()]
param(
    [string]$SourceEnv = '',
    [string]$LocalAppDb = '',
    [string]$PortalAuthDb = '',
    [string]$OutDir = '',
    [string]$PgBin = '',
    [string]$PythonExe = '',
    [ValidateRange(1, 3650)]
    [int]$RetentionDays = 14,
    [ValidateRange(1, 100)]
    [int]$MinCopies = 3,
    [switch]$DryRun,
    [ValidateSet('push', 'dry-run', 'off')]
    [string]$AlertMode = 'push'
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (-not $SourceEnv) { $SourceEnv = Join-Path $RepoRoot 'apps\my_app\backend\.env' }
if (-not $LocalAppDb) { $LocalAppDb = Join-Path $RepoRoot 'apps\my_app\db\app.db' }
if (-not $PortalAuthDb) { $PortalAuthDb = Join-Path $RepoRoot 'apps\portal\auth-data\portal-auth.db' }
if (-not $OutDir) { $OutDir = Join-Path (Split-Path -Parent $RepoRoot) '02_olbr_backups' }
if (-not $PgBin) {
    $candidateBins = @(
        (Join-Path $RepoRoot 'runtime\postgresql16\bin'),
        'C:\Program Files\PostgreSQL\16\bin'
    )
    $PgBin = $candidateBins | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'pg_dump.exe') } |
        Select-Object -First 1
    if (-not $PgBin) { throw '找不到 PostgreSQL 16 的 pg_dump.exe，请用 -PgBin 指定 bin 目录' }
}
if (-not $PythonExe) {
    $pythonCmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if (-not $pythonCmd) { throw '找不到 python.exe，请用 -PythonExe 指定解释器' }
    $PythonExe = $pythonCmd.Source
}

$OutDir = [System.IO.Path]::GetFullPath($OutDir).TrimEnd('\')
$repoFull = [System.IO.Path]::GetFullPath($RepoRoot).TrimEnd('\')
if ($OutDir -ieq $repoFull -or $OutDir.StartsWith($repoFull + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "备份输出目录必须在仓库之外：$OutDir"
}
$SetsDir = Join-Path $OutDir 'sets'
$StagingRoot = Join-Path $OutDir '_staging'
$StateDir = Join-Path $OutDir 'state'
$LogDir = Join-Path $OutDir 'logs'
$LogFile = Join-Path $LogDir 'backup.log'
$SqliteScript = Join-Path $PSScriptRoot 'sqlite_snapshot.py'
$AlertScript = Join-Path $PSScriptRoot 'backup_alert.py'
$PgDump = Join-Path $PgBin 'pg_dump.exe'
$PgRestore = Join-Path $PgBin 'pg_restore.exe'
$Psql = Join-Path $PgBin 'psql.exe'

$script:StageDir = $null
$script:LogEnabled = $false
$script:OutDir = $OutDir

function Write-Log {
    param([string]$Message, [ValidateSet('INFO', 'WARN', 'ERROR')][string]$Level = 'INFO')
    $line = '[{0}] [{1}] {2}' -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), $Level, $Message
    Write-Host $line
    if ($script:LogEnabled) {
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    }
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Text)
    [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding $false))
}

function Read-DatabaseConfig {
    param([string]$EnvPath)
    if (-not (Test-Path -LiteralPath $EnvPath)) { throw "找不到 SourceEnv：$EnvPath" }
    $url = ''
    foreach ($line in [System.IO.File]::ReadAllLines($EnvPath, [System.Text.Encoding]::UTF8)) {
        $t = $line.TrimStart([char]0xFEFF).Trim()
        if ($t.StartsWith('DATABASE_URL=')) {
            $url = $t.Substring('DATABASE_URL='.Length).Trim().Trim('"').Trim("'")
            break
        }
    }
    if (-not $url) { throw "SourceEnv 里没有 DATABASE_URL：$EnvPath" }
    $m = [regex]::Match($url, '^postgresql(?:\+\w+)?://(?<u>[^:/@]+)(?::(?<p>[^@]*))?@(?<h>[^:/]+)(?::(?<port>\d+))?/(?<db>[^?]+)')
    if (-not $m.Success) { throw 'DATABASE_URL 格式无法解析（期望 postgresql://user:pass@host:port/db）' }
    [pscustomobject]@{
        User = $m.Groups['u'].Value
        Password = [System.Uri]::UnescapeDataString($m.Groups['p'].Value)
        Host = $m.Groups['h'].Value
        Port = if ($m.Groups['port'].Value) { [int]$m.Groups['port'].Value } else { 5432 }
        Database = $m.Groups['db'].Value
    }
}

function Invoke-NativeCapture {
    # 运行外部程序并捕获 stdout+stderr；不把 stderr 当终止异常。
    param([string]$FilePath, [string[]]$Arguments)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = @(& $FilePath @Arguments 2>&1)
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    [pscustomobject]@{ ExitCode = $code; Output = $out }
}

function Get-CompleteSets {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    return @(
        Get-ChildItem -LiteralPath $Path -Directory |
            Where-Object {
                $_.Name -match '^\d{8}-\d{6}$' -and
                (Test-Path -LiteralPath (Join-Path $_.FullName '.complete') -PathType Leaf)
            } |
            Sort-Object Name
    )
}

function Get-RetentionPlan {
    param([string]$Path, [datetime]$NowUtc, [int]$Days, [int]$KeepMinimum)
    $sets = @(Get-CompleteSets -Path $Path)
    $protected = @($sets | Select-Object -Last ([Math]::Min($KeepMinimum, $sets.Count)) |
        ForEach-Object { $_.Name })
    $cutoff = $NowUtc.AddDays(-$Days)
    $toRemove = @()
    $toKeep = @()
    foreach ($set in $sets) {
        $dt = [datetime]::ParseExact(
            $set.Name, 'yyyyMMdd-HHmmss', [System.Globalization.CultureInfo]::InvariantCulture,
            ([System.Globalization.DateTimeStyles]::AssumeUniversal -bor
             [System.Globalization.DateTimeStyles]::AdjustToUniversal))
        if (($protected -contains $set.Name) -or ($dt -ge $cutoff)) {
            $toKeep += $set
        } else {
            $toRemove += $set
        }
    }
    [pscustomobject]@{
        Remove = $toRemove
        Keep = $toKeep
        Protected = $protected
        CutoffUtc = $cutoff
    }
}

function Invoke-Retention {
    param([string]$Path, [datetime]$NowUtc, [int]$Days, [int]$KeepMinimum)
    $plan = Get-RetentionPlan -Path $Path -NowUtc $NowUtc -Days $Days -KeepMinimum $KeepMinimum
    $removed = @()
    foreach ($set in $plan.Remove) {
        # path 防误删第二道门：只删 sets 下的直系时间戳目录，且必须是完整备份。
        $full = [System.IO.Path]::GetFullPath($set.FullName).TrimEnd('\')
        if (-not $full.StartsWith($Path.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
            throw "拒绝删除集合目录之外的路径：$full"
        }
        if ($set.Name -notmatch '^\d{8}-\d{6}$' -or
            -not (Test-Path -LiteralPath (Join-Path $full '.complete') -PathType Leaf)) {
            throw "拒绝删除非完整备份目录：$full"
        }
        Remove-Item -LiteralPath $full -Recurse -Force
        $removed += $set.Name
        Write-Log "保留策略：已删除过期备份集 $($set.Name)"
    }
    $removedStaging = @()
    $staging = Join-Path (Split-Path -Parent $Path) '_staging'
    if (Test-Path -LiteralPath $staging) {
        $staleBefore = $NowUtc.AddDays(-1)
        foreach ($dir in @(Get-ChildItem -LiteralPath $staging -Directory)) {
            if ($dir.LastWriteTimeUtc -lt $staleBefore) {
                Remove-Item -LiteralPath $dir.FullName -Recurse -Force
                $removedStaging += $dir.Name
                Write-Log "保留策略：已清理超过 1 天的失败残留 staging $($dir.Name)"
            }
        }
    }
    [pscustomobject]@{
        Removed = $removed
        RemovedStaging = $removedStaging
        Kept = @($plan.Keep | ForEach-Object { $_.Name })
    }
}

function Initialize-BackupRoot {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
    }
    # 为什么用 icacls 而不是 Set-Acl：Set-Acl 在非提升会话里会尝试写 owner/审计信息，
    # 触发 SeSecurityPrivilege 拒绝；icacls 只改 DACL，当前用户对自己的目录即可完成。
    # 该目录专用于备份：/reset 清掉历史显式/继承 ACE，再移除继承并只授予
    # 当前用户 / SYSTEM / Administrators 完全控制。
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $currentSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $systemSid = (New-Object System.Security.Principal.SecurityIdentifier(
        [System.Security.Principal.WellKnownSidType]::LocalSystemSid, $null)).Value
    $adminsSid = (New-Object System.Security.Principal.SecurityIdentifier(
        [System.Security.Principal.WellKnownSidType]::BuiltinAdministratorsSid, $null)).Value
    $r1 = Invoke-NativeCapture -FilePath $icacls -Arguments @($Path, '/reset')
    if ($r1.ExitCode -ne 0) { throw "无法重置备份目录 ACL（$Path）：icacls exit=$($r1.ExitCode)" }
    $r2 = Invoke-NativeCapture -FilePath $icacls -Arguments @(
        $Path, '/inheritance:r', '/grant:r',
        "*${systemSid}:(OI)(CI)F", "*${adminsSid}:(OI)(CI)F", "*${currentSid}:(OI)(CI)F")
    if ($r2.ExitCode -ne 0) {
        throw "无法收紧备份目录 ACL（$Path）：icacls exit=$($r2.ExitCode)"
    }
}

function Write-BackupState {
    param([object]$State)
    try {
        if (-not (Test-Path -LiteralPath $StateDir)) { New-Item -ItemType Directory -Path $StateDir -Force | Out-Null }
        $target = Join-Path $StateDir 'last-backup.json'
        $tmp = "$target.tmp"
        Write-Utf8NoBom -Path $tmp -Text (($State | ConvertTo-Json -Depth 8) + "`n")
        Move-Item -LiteralPath $tmp -Destination $target -Force
    } catch {
        Write-Log "写 last-backup.json 失败：$($_.Exception.Message)" 'WARN'
    }
}

if ($DryRun) {
    Write-Host '=== 备份干跑（不写文件、不连接数据库） ==='
    Write-Host "生产 .env：$SourceEnv"
    Write-Host "本地权威库：$LocalAppDb"
    Write-Host "门户 auth 库：$PortalAuthDb"
    Write-Host "输出目录：$OutDir"
    Write-Host "pg_dump：$PgDump"
    Write-Host "PostgreSQL bin：$PgBin"
    Write-Host "Python：$PythonExe"
    Write-Host "保留策略：$RetentionDays 天，至少保留最近 $MinCopies 份完整备份"
    Write-Host "失败告警：$AlertMode（push=复用已有微信推送通道；dry-run 只打印；off 关闭）"
    if (-not (Test-Path -LiteralPath $SqliteScript)) { throw "缺少 SQLite 快照脚本：$SqliteScript" }
    if (-not (Test-Path -LiteralPath $PgDump)) { throw "缺少 pg_dump.exe：$PgDump" }
    if (-not (Test-Path -LiteralPath $PgRestore)) { throw "缺少 pg_restore.exe：$PgRestore" }
    if (-not (Test-Path -LiteralPath $Psql)) { throw "缺少 psql.exe：$Psql" }
    $null = Read-DatabaseConfig -EnvPath $SourceEnv
    foreach ($f in @($LocalAppDb, $PortalAuthDb, $PythonExe)) {
        if (-not (Test-Path -LiteralPath $f)) { throw "找不到必需文件：$f" }
    }
    $plan0 = Get-RetentionPlan -Path $SetsDir -NowUtc ([datetime]::UtcNow) -Days $RetentionDays -KeepMinimum $MinCopies
    Write-Host "现有完整备份集：$($plan0.Keep.Count + $plan0.Remove.Count)；按当前时间将清理：$(if ($plan0.Remove.Count) { $plan0.Remove.Name -join ', ' } else { '无' })"
    exit 0
}

$exitCode = 0
$lockStream = $null
$script:StageDir = $null
$published = $false
$backupId = $null
$startedUtc = [datetime]::UtcNow
$retentionMeta = [pscustomobject]@{ deleted = @(); deleted_staging = @(); kept_count = 0 }
$failureText = ''

try {
    Initialize-BackupRoot -Path $OutDir
    if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
    $script:LogEnabled = $true

    $lockPath = Join-Path $OutDir '.backup.lock'
    try {
        $lockStream = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate,
            [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
        $lockBytes = [System.Text.Encoding]::UTF8.GetBytes("pid=$PID started_utc=$($startedUtc.ToString('o'))`n")
        $lockStream.SetLength(0)
        $lockStream.Write($lockBytes, 0, $lockBytes.Length)
        $lockStream.Flush()
    } catch {
        Write-Log '另一个备份进程持有锁，本次不执行。' 'WARN'
        exit 2
    }

    $backupId = $startedUtc.ToString('yyyyMMdd-HHmmss')
    $finalSet = Join-Path $SetsDir $backupId
    if (Test-Path -LiteralPath $finalSet) { throw "目标备份集已存在：$finalSet" }

    if (-not (Test-Path -LiteralPath $StagingRoot)) { New-Item -ItemType Directory -Path $StagingRoot -Force | Out-Null }
    $stagingName = $backupId + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
    $script:StageDir = Join-Path $StagingRoot $stagingName
    New-Item -ItemType Directory -Path $script:StageDir -Force | Out-Null
    Write-Log "开始备份：id=$backupId retention_days=$RetentionDays min_copies=$MinCopies"

    # 1) SQLite 两个本地库（3 张权威表 + 门户 auth 整库）
    $sqliteArgs = @(
        $SqliteScript,
        '--app-db', $LocalAppDb,
        '--portal-db', $PortalAuthDb,
        '--out-dir', $script:StageDir,
        '--meta-out', (Join-Path $script:StageDir 'sqlite-meta.json')
    )
    $r = Invoke-NativeCapture -FilePath $PythonExe -Arguments $sqliteArgs
    foreach ($line in @($r.Output)) { if ("$line".Trim()) { Write-Log "  sqlite: $line" } }
    if ($r.ExitCode -ne 0) { throw "SQLite 快照失败（exit=$($r.ExitCode)）" }

    # 2) PostgreSQL 全量逻辑快照
    $pgCfg = Read-DatabaseConfig -EnvPath $SourceEnv
    $pgDumpPath = Join-Path $script:StageDir 'myapp.dump'
    $previousPgPassword = [Environment]::GetEnvironmentVariable('PGPASSWORD', 'Process')
    try {
        $env:PGPASSWORD = $pgCfg.Password
        $dumpArgs = @('-Fc', '-w', '-h', $pgCfg.Host, '-p', [string]$pgCfg.Port,
            '-U', $pgCfg.User, '-d', $pgCfg.Database, '-f', $pgDumpPath)
        $r = Invoke-NativeCapture -FilePath $PgDump -Arguments $dumpArgs
        if ($r.ExitCode -ne 0) {
            foreach ($line in @($r.Output | Select-Object -Last 8)) { if ("$line".Trim()) { Write-Log "  pg_dump: $line" } }
            throw "pg_dump 失败（exit=$($r.ExitCode)）"
        }
        $r = Invoke-NativeCapture -FilePath $PgRestore -Arguments @('-l', $pgDumpPath)
        if ($r.ExitCode -ne 0) { throw "pg_restore -l 校验失败（exit=$($r.ExitCode)）" }
        $tocEntries = @($r.Output | Where-Object { "$_".Trim() }).Count
        $r = Invoke-NativeCapture -FilePath $Psql -Arguments @(
            '-w', '-h', $pgCfg.Host, '-p', [string]$pgCfg.Port, '-U', $pgCfg.User,
            '-d', $pgCfg.Database, '-tAc', 'SHOW search_path')
        if ($r.ExitCode -ne 0) { throw "读取源库 search_path 失败（exit=$($r.ExitCode)）" }
        $searchPath = ((@($r.Output) | ForEach-Object { "$_" }) -join ' ').Trim()
        if (-not $searchPath) { throw '源库 search_path 为空，拒绝发布不完整备份' }
        Write-Utf8NoBom -Path (Join-Path $script:StageDir 'myapp.dump.searchpath') -Text ($searchPath + "`n")
    } finally {
        if ($null -ne $previousPgPassword) { $env:PGPASSWORD = $previousPgPassword }
        else { Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue }
        $pgCfg.Password = ''
    }
    Write-Log "PostgreSQL 快照完成：$(('{0:N1}' -f ((Get-Item -LiteralPath $pgDumpPath).Length / 1MB))) MB，TOC=$tocEntries"

    # 3) 校验值和元数据（先完成所有组件与 .complete，再整目录发布）
    $dataFiles = @('myapp.dump', 'myapp.dump.searchpath', 'local-authority.db',
        'portal-auth.db', 'sqlite-meta.json')
    $hashLines = @()
    $fileMeta = @()
    foreach ($name in $dataFiles) {
        $p = Join-Path $script:StageDir $name
        if (-not (Test-Path -LiteralPath $p) -or (Get-Item -LiteralPath $p).Length -le 0) {
            throw "备份组件缺失或为空：$name"
        }
        $hash = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant()
        $hashLines += "$hash  $name"
        $fileMeta += [pscustomobject]@{ name = $name; bytes = (Get-Item -LiteralPath $p).Length; sha256 = $hash }
    }
    Write-Utf8NoBom -Path (Join-Path $script:StageDir 'SHA256SUMS') -Text (($hashLines -join "`n") + "`n")
    $sqliteMeta = Get-Content -LiteralPath (Join-Path $script:StageDir 'sqlite-meta.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $finishedUtc = [datetime]::UtcNow
    $manifest = [ordered]@{
        schema_version = 1
        backup_id = $backupId
        started_utc = $startedUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
        finished_utc = $finishedUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
        postgres = [ordered]@{
            database = $pgCfg.Database
            dump_file = 'myapp.dump'
            format = 'pg_dump -Fc'
            dump_bytes = (Get-Item -LiteralPath $pgDumpPath).Length
            toc_entries = $tocEntries
            search_path = $searchPath
        }
        sqlite = $sqliteMeta
        retention = [ordered]@{ days = $RetentionDays; min_copies = $MinCopies }
    }
    $manifestPath = Join-Path $script:StageDir 'manifest.json'
    Write-Utf8NoBom -Path $manifestPath -Text (($manifest | ConvertTo-Json -Depth 10) + "`n")
    $manifestHash = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Utf8NoBom -Path (Join-Path $script:StageDir '.complete') -Text (
        "backup_id=$backupId`nfinished_utc=$($finishedUtc.ToString('yyyy-MM-ddTHH:mm:ssZ'))`nmanifest_sha256=$manifestHash`n")

    # 4) 发布：同一卷上的目录改名，成功后才算有效备份
    if (-not (Test-Path -LiteralPath $SetsDir)) { New-Item -ItemType Directory -Path $SetsDir -Force | Out-Null }
    Move-Item -LiteralPath $script:StageDir -Destination $finalSet
    $script:StageDir = $null
    $published = $true
    Write-Log "备份集已发布：$backupId"

    # 5) 保留策略：只在新备份成功发布后执行
    try {
        $ret = Invoke-Retention -Path $SetsDir -NowUtc ([datetime]::UtcNow) -Days $RetentionDays -KeepMinimum $MinCopies
        $retentionMeta = [pscustomobject]@{
            deleted = @($ret.Removed)
            deleted_staging = @($ret.RemovedStaging)
            kept_count = @($ret.Kept).Count
        }
    } catch {
        $exitCode = 1
        $failureText = " retention 清理失败：$($_.Exception.Message)"
        Write-Log $failureText 'ERROR'
    }
} catch {
    $exitCode = 1
    $failureText = $_.Exception.Message
    Write-Log "备份失败：$failureText" 'ERROR'
} finally {
    if ($script:StageDir -and (Test-Path -LiteralPath $script:StageDir)) {
        try { Remove-Item -LiteralPath $script:StageDir -Recurse -Force } catch { }
    }
    if ($lockStream) { try { $lockStream.Dispose() } catch { } }
}

$finished = [datetime]::UtcNow
$stateStatus = if ($exitCode -eq 0) { 'success' } elseif ($published) { 'degraded' } else { 'failed' }
$state = [ordered]@{
    status = $stateStatus
    backup_id = $backupId
    started_utc = $startedUtc.ToString('yyyy-MM-ddTHH:mm:ssZ')
    finished_utc = $finished.ToString('yyyy-MM-ddTHH:mm:ssZ')
    duration_seconds = [Math]::Round(($finished - $startedUtc).TotalSeconds, 1)
    published = $published
    retention = [ordered]@{
        days = $RetentionDays
        min_copies = $MinCopies
        deleted_sets = @($retentionMeta.deleted)
        deleted_staging = @($retentionMeta.deleted_staging)
        kept_count = $retentionMeta.kept_count
    }
    error = if ($failureText) { $failureText.Trim() } else { $null }
}
Write-BackupState -State $state
# 失败/降级后主动告警：复用现有内部微信通道；告警失败不改变备份状态与退出码。
if ($stateStatus -ne 'success' -and $AlertMode -ne 'off') {
    try {
        if (-not (Test-Path -LiteralPath $AlertScript)) {
            Write-Log "备份告警脚本不存在：$AlertScript；不改变备份状态/退出码" 'WARN'
        } else {
            $alertArgs = @($AlertScript, '--state-file', (Join-Path $StateDir 'last-backup.json'))
            if ($AlertMode -eq 'dry-run') { $alertArgs += '--dry-run' }
            $al = Invoke-NativeCapture -FilePath $PythonExe -Arguments $alertArgs
            if ($al.ExitCode -eq 0) {
                Write-Log ("备份告警已处理：mode={0} status={1}" -f $AlertMode, $stateStatus)
                if ($AlertMode -eq 'dry-run') {
                    foreach ($line in @($al.Output)) {
                        if ("$line".Trim()) { Write-Log "  alert: $line" }
                    }
                }
            } else {
                Write-Log ("备份告警发送失败：exit={0}；不改变备份状态/退出码" -f $al.ExitCode) 'WARN'
            }
        }
    } catch {
        Write-Log "备份告警异常：$($_.Exception.Message)；不改变备份状态/退出码" 'WARN'
    }
}
if ($exitCode -eq 0) {
    Write-Log ("备份成功：id={0}，用时 {1:N1}s，新保留集数 {2}，本次清理 {3}" -f
        $backupId, (($finished - $startedUtc).TotalSeconds), $retentionMeta.kept_count, @($retentionMeta.deleted).Count)
} else {
    Write-Log ("备份未完全成功：status={0} published={1} error={2}" -f $stateStatus, $published, $failureText)
}
exit $exitCode
