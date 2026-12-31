# 生产数据每日备份（`OLBR_DataBackup`）

> 目标：为 my_app 生产数据建立可重复、可校验、可恢复定位的每日备份，并按保留策略自动清理过期备份。
> 本目录脚本只读取生产源库；写入均在独立的备份目录。口令只在运行时从 `.env` 读入内存，不写入日志、清单或备份文件名。

## 一、备份什么

每个备份集是一个时间戳目录 `D:\02_olbr_backups\sets\yyyyMMdd-HHmmss`（默认目录可改）：

| 文件 | 内容 | 说明 |
| --- | --- | --- |
| `myapp.dump` | 生产 PostgreSQL `myapp` 的 `pg_dump -Fc` 全量逻辑快照 | 与 2026-12-30 演练同样的导出方式；生产只读 |
| `myapp.dump.searchpath` | 源库角色级 `search_path` | 恢复时补回，否则跨 schema 表可能找不到 |
| `local-authority.db` | my_app 三张本地权威表：`credentials` / `task_schedule_config` / `email_recipients` | 这三张表不走 PG，不能靠 PG 快照恢复；只导出这三张，不复制 16 GB 的 PG 镜像库 |
| `portal-auth.db` | 统一门户 `portal-auth.db` 的整库一致快照 | 使用 SQLite 在线 backup API，包含 WAL 中已提交事务；含账号/会话哈希，按敏感数据管理 |
| `sqlite-meta.json` | 两个 SQLite 快照的表数/行数与 `integrity_check` | 不含表行内容 |
| `SHA256SUMS` | 数据文件 SHA-256 | 恢复前校验 |
| `manifest.json` | 备份元数据（时间、文件大小、PG TOC 条目数、保留策略） | 不含口令、Token、账号、邮件地址或表行内容 |
| `.complete` | 完成标记 | 只有全部组件成功后才写；保留策略与恢复流程只认带此标记的目录 |

**不在本期范围**：WAL 归档/PITR、异机副本、代码/配置/nginx/日志备份。它们是后续工作，见
`docs/workspace/2027-plan/backup-retention-policy-v0.1.md`。

## 二、自动运行与保留策略

- 计划任务：`OLBR_DataBackup`；每天 **01:30（本机时间）** 经 `ops\deploy\run-hidden.vbs` 无窗口运行。
- 运行身份与现有 `OLBR_DeployWatcher` 相同：当前登录用户、Interactive、Limited；需保持该用户自动登录，注销/无人登录时不会运行。
- 保留：默认 **14 天**；无论多久，**最近 3 份完整备份必定保留**。
- 只删除 `OutDir\sets` 下名称匹配 `yyyyMMdd-HHmmss`、带 `.complete`、且时间戳早于保留截止日的目录；不删 `sets` 之外的内容，不删非本脚本命名的目录，不删本次刚发布的备份。
- 保留清理只在**新备份全部成功并发布后**执行；备份失败时不动任何旧备份。
- 超过 1 天的失败残留 `_staging\*` 会在成功运行的保留阶段清理。
- 状态：`OutDir\state\last-backup.json`（`status` = `success` / `degraded` / `failed`）；日志：`OutDir\logs\backup.log`。当前未接入主动外呼告警，值班需查看计划任务结果、状态文件或日志。

OutDir 专用于备份。每次运行会通过 `icacls` 将根目录 ACL 重置为仅当前用户、`SYSTEM`、`Administrators` 完全控制；不要在同一个 OutDir 放置需要共享给其他账号的文件。

## 三、手工运行与注册

在生产根 `D:\02_olbr_portal` 执行：

```powershell
# 干跑：只解析配置、检查工具与文件、预览保留计划；不写文件、不连数据库
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup\daily_backup.ps1 -DryRun

# 立即备份一次
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup\daily_backup.ps1

# 注册/重建每日计划任务
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup\install-data-backup.ps1

# 查看任务与最近状态
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup\install-data-backup.ps1 -Status

# 手动触发一轮（实际耗时约数分钟）
Start-ScheduledTask -TaskName OLBR_DataBackup

# 停用（不删除备份与目录）
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup\install-data-backup.ps1 -Uninstall
```

常用参数：`-SourceEnv`（默认生产根 `apps\my_app\backend\.env`）、`-OutDir`（默认生产根上一级的
`02_olbr_backups`）、`-RetentionDays`（默认 14）、`-MinCopies`（默认 3）、`-PgBin`、`-PythonExe`。

安装脚本只在带 `PRODUCTION.flag` 的生产根运行；不要在 worktree 里注册生产任务。

## 四、恢复步骤

恢复是人工受控操作；不要直接把备份覆盖到正在运行的数据库。

1. **校验备份集**：确认 `.complete` 存在；逐项核对 `SHA256SUMS`：

   ```powershell
   Get-Content .\SHA256SUMS | ForEach-Object {
     $expected, $file = $_ -split '\s+', 2
     $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLower()
     [pscustomobject]@{ File = $file; Match = ($actual -eq $expected) }
   }
   ```

2. **PostgreSQL**：用 `pg_restore -l myapp.dump` 确认归档可读，再恢复到**隔离 PostgreSQL 实例**，
   恢复后补回 `myapp.dump.searchpath`。完整演练步骤与验收判据见
   `docs/workspace/2027-plan/backup-restore-drill-2026-12-30.md`；生产切换需单独评审，不在备份脚本中自动执行。

3. **my_app 本地权威表**：目标应用至少启动过一次并建好 `app.db` 后，用迁移工具从快照恢复三张表：

   ```powershell
   python ops\deploy\local_authority_tools.py check `
     --source <备份集>\local-authority.db --target <目标部署>\apps\my_app\db\app.db
   python ops\deploy\local_authority_tools.py migrate `
     --source <备份集>\local-authority.db --target <目标部署>\apps\my_app\db\app.db
   ```

   工具只比对/复制 `credentials`、`task_schedule_config`、`email_recipients`，不打印行内容；写入前会在目标侧 `TMP` 留一份含敏感值的回滚快照。

4. **门户 auth 库**：先停门户服务（9267），将当前 `portal-auth.db` 及 `-wal`/`-shm` 移出作为回滚副本，再放回快照文件；启动后用门户登录与账号管理做页面验证。不要在门户运行中热替换该文件。

## 五、已验证与未覆盖

- 已验证（仓库外测试目录）：备份脚本完成真实 PG 快照 + 两个 SQLite 快照；PG 归档 834.77 MB、`pg_restore -l` 1091 条、TOC 可读；5 个数据文件 SHA-256 全部匹配；SQLite `integrity_check=ok`；本地权威快照可被 `local_authority_tools.py check` 读取并与生产三表行数一致。另用模拟旧集实测保留：过期 5 份被删，最近 3 份完整集保留，无完成标记/非匹配目录未删。
- 未覆盖：异机副本、WAL/PITR、失败主动告警。门户 auth 的完整替换恢复与本地权威表写入恢复应在下一次受控演练中做端到端验证；本期已验证备份可读、结构/行数一致。
