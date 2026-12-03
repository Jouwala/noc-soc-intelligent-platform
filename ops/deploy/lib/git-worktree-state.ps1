# ---------------------------------------------------------------------------
# git 工作树状态判定（smoke-watcher.ps1 / maintain-smoke-runner.ps1 共用）
# ---------------------------------------------------------------------------
# 为什么单独拆一份（2026-12-03，Issue #365）：
#
#   本机同时存在两套 git：
#     · DSH 自带的 niugit（无 core.autocrlf，DSH shell 里的 git）
#     · C:\Program Files\Git（系统级 C:\Program Files\Git\etc\gitconfig 里
#       core.autocrlf = true，计划任务/普通 PowerShell 里的 git）
#
#   冒烟 watcher 由计划任务启动，PATH 上是第二套；它 checkout PR head 时会把
#   文本文件按 CRLF 写进工作区（索引里仍是 LF）。随后维护脚本若由第一套 git
#   读取，`git status --porcelain` 就把 78 个文件报成「已跟踪改动」，于是
#   `maintain-smoke-runner.ps1 -Apply -Daily` 静默跳过代码更新（2026-12-03
#   11:27 冒烟 #362 后实测），runner 永久停在旧提交且没有告警。
#
#   判定收敛到本文件：先看 `git status`，再对「忽略 CR / 行尾空白后仍不同」
#   的路径复核；纯行尾差异返回 clean。这样两套 git 看到的是同一个结论。
#
#   `.gitattributes` 负责把 .ps1/.bat 固定为 CRLF；其余文本入库是 LF。
#   provision / 维护脚本还会把 runner 的本地 core.autocrlf 固定为 false，
#   从源头上不再生成 CRLF 噪声（双保险）。
# ---------------------------------------------------------------------------

function Invoke-GitText {
    <#
      运行 git 并保留退出码与逐行输出（不做 Trim，避免丢空行判定）。
      .OUTPUTS @{ Exit = [int]; Lines = [string[]] }
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Repo,
        [Parameter(Mandatory = $true)][string[]]$GitArgs
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & git -C $Repo @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return @{
        Exit  = $code
        Lines = @(@($out) | ForEach-Object { "$_" })
    }
}

function Get-TrackedChangePaths {
    <#
      返回工作区里「真正需要人处理」的已跟踪改动；纯 CRLF/LF 差异不算。

      判定分两步：
        1. `git status --porcelain --untracked-files=no` 先看有没有差异；
        2. 对差异用 `git diff --ignore-cr-at-eol --ignore-space-at-eol`
           复核（工作区 + 暂存区）。只有复核后仍列出的路径才算 Dirty。

      .OUTPUTS
        @{ Dirty = [bool]; Paths = [string[]]; Raw = [string[]]; EolNoise = [int]; Error = [string] }
    #>
    param([Parameter(Mandatory = $true)][string]$Repo)

    $st = Invoke-GitText -Repo $Repo -GitArgs @('status', '--porcelain', '--untracked-files=no')
    if ($st.Exit -ne 0) {
        return @{ Dirty = $true; Paths = @(); Raw = @(); EolNoise = 0; Error = ($st.Lines -join ' | ') }
    }
    $raw = @($st.Lines | Where-Object { $_ -ne '' })
    if ($raw.Count -eq 0) {
        return @{ Dirty = $false; Paths = @(); Raw = @(); EolNoise = 0; Error = '' }
    }

    # 不解析 status 的路径列（改名是 "old -> new"、非 ASCII 会被引号转义），
    # 直接用 diff --name-only 取路径，避免解析错误导致漏判/误判。
    #
    # 边界：`--ignore-space-at-eol` 会把「只有行尾空白变化」也视为干净。
    # Markdown 行尾两个空格是硬换行，语义上可能不同；本判定只用于
    # 「checkout 前的 CRLF 噪声过滤」，不用于提交/评审。真有内容变更时，
    # diff 仍会列出该文件，Dirty=true。
    $real = @()
    foreach ($diffArgs in @(
            @('diff', '--no-ext-diff', '--ignore-cr-at-eol', '--ignore-space-at-eol', '--name-only', '--'),
            @('diff', '--cached', '--no-ext-diff', '--ignore-cr-at-eol', '--ignore-space-at-eol', '--name-only', '--')
        )) {
        $d = Invoke-GitText -Repo $Repo -GitArgs $diffArgs
        if ($d.Exit -ne 0) {
            return @{ Dirty = $true; Paths = @(); Raw = $raw; EolNoise = 0; Error = ($d.Lines -join ' | ') }
        }
        $real += @($d.Lines | Where-Object { $_ -ne '' })
    }
    $real = @($real | Sort-Object -Unique)

    return @{
        Dirty    = ($real.Count -gt 0)
        Paths    = $real
        Raw      = $raw
        EolNoise = [Math]::Max(0, $raw.Count - $real.Count)
        Error    = ''
    }
}

function Set-GitCoreAutocrlfFalse {
    <#
      把指定仓库的本地 core.autocrlf 固定为 false（幂等）。
      返回 $true 表示本次做了修改。

      为什么是本地配置：系统级 gitconfig 是 true，只有仓库级能压过它；
      不改系统配置（会影响其他项目），也不依赖调用方用的是哪套 git。
    #>
    param([Parameter(Mandatory = $true)][string]$Repo)

    $cur = Invoke-GitText -Repo $Repo -GitArgs @('config', '--local', '--get', 'core.autocrlf')
    if ($cur.Exit -eq 0 -and $cur.Lines.Count -gt 0 -and $cur.Lines[0].Trim() -eq 'false') {
        return $false
    }
    $set = Invoke-GitText -Repo $Repo -GitArgs @('config', '--local', 'core.autocrlf', 'false')
    if ($set.Exit -ne 0) {
        throw "设置 core.autocrlf=false 失败：$($set.Lines -join ' | ')"
    }
    return $true
}

function Repair-EolOnlyWorktree {
    <#
      把「只差行尾」的工作树恢复成与索引一致，让后续 `git checkout` 能切换提交。

      为什么需要这一步（#365 审核实测）：
        `git status` 把 CRLF 工作树报成已修改；即使 `Get-TrackedChangePaths`
        判定「纯行尾、无真实改动」，`git checkout <target>` 仍会以
        "local changes would be overwritten" 拒绝切换。所以判定放行之后必须
        先 `git checkout -- .` 从索引重写被跟踪文件，再确认 status 为空。

      安全前提：调用前必须确认 $tree.Dirty = $false（没有真实内容改动）。
      本函数会再复核一次；有真实改动直接抛错，绝不覆盖。
    #>
    param([Parameter(Mandatory = $true)][string]$Repo)

    $tree = Get-TrackedChangePaths -Repo $Repo
    if ($tree.Error) { throw "git status 失败：$($tree.Error)" }
    if ($tree.Dirty) {
        throw ("工作树有真实改动，拒绝按行尾噪声修复：{0}" -f ($tree.Paths -join ', '))
    }
    if ($tree.Raw.Count -eq 0) {
        return @{ Repaired = $false; Count = 0 }
    }

    $restore = Invoke-GitText -Repo $Repo -GitArgs @('checkout', '--', '.')
    if ($restore.Exit -ne 0) {
        throw "按索引重写工作树失败：$($restore.Lines -join ' | ')"
    }
    $after = Invoke-GitText -Repo $Repo -GitArgs @('status', '--porcelain', '--untracked-files=no')
    if ($after.Exit -ne 0) { throw "复核 git status 失败：$($after.Lines -join ' | ')" }
    $left = @($after.Lines | Where-Object { $_ -ne '' })
    if ($left.Count -gt 0) {
        throw ("行尾噪声修复后工作树仍不干净（{0} 条）：{1}" -f $left.Count, (($left | Select-Object -First 5) -join ' | '))
    }
    return @{ Repaired = $true; Count = $tree.Raw.Count }
}
