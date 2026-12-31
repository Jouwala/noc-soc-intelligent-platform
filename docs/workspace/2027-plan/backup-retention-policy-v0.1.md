# 数据备份与保留策略 v0.1（2026-12-31；同日增补失败告警与业务确认）

> 范围：my_app 生产 PostgreSQL、my_app 本地权威表、统一门户本地 auth 库。
> 本文只写策略与验收方式，不记录口令、Token、账号、邮箱或内网地址。
> 关联：`backup-restore-drill-2026-12-30.md`（PG 隔离恢复演练）、`permission-matrix-and-audit-v0.1.md`（P5 审计责任）。

## 一、目标与责任

| 项目 | 安排 |
| --- | --- |
| 目标 | 每日生成可校验的本地备份集；备份失败不影响生产数据且不删除旧备份；自动清理过期备份 |
| 运行责任 | 平台基础线（lead）：脚本、计划任务、日志与状态文件维护 |
| 备份验收 | 平台基础线执行技术校验；项目负责人（用户）可抽查备份集与恢复演练证据 |
| 业务确认 | **2026-12-31 项目负责人（用户）确认：保留 14 天 / 最少 3 份及当前 RPO/RTO 满足业务要求**。确认基准为本文当前口径（RPO ≤24h；PG 隔离恢复 RTO 约 927 秒）；该确认不代表已具备异机副本、WAL/PITR 或端到端恢复能力。后续调整保留参数或 RPO/RTO 目标须重新确认 |
| 审计责任 | 与 P5 权限审计负责人同一人（平台基础线 lead）；每季度抽查一次备份存在性、完整性与保留结果 |
| 变更管理 | 调整保留天数/最少份数/备份范围须同步改脚本、计划任务参数与本策略，并留提交记录 |

## 二、备份范围

**在做（每日备份集）**

1. my_app 生产 PostgreSQL `myapp`：`pg_dump -Fc` 全量逻辑快照，附源库角色级 `search_path`。
2. my_app 本地权威表：`credentials`、`task_schedule_config`、`email_recipients`。它们固定写 SQLite，不在 PG 中，必须单独备份。
3. 统一门户 `portal-auth.db`：用户、角色、团队、会话等；以 SQLite 在线 backup API 做整库一致快照，包含 WAL 已提交事务。

**不在本期**

- WAL 归档与时间点恢复（PITR）、主从切换；
- 异机/异地副本、对象存储；
- 代码、`.env`、nginx 配置、日志与二进制运行时；
- `D:\02_olbr_backup_drill_20261230` 等历史演练快照的保留（按一次性敏感产物单独处理）。

## 三、频率、对象与保留

| 项目 | 策略 |
| --- | --- |
| 计划任务 | `OLBR_DataBackup`，每天本机时间 **01:30**；当前生产服务器时区为 UTC |
| 运行身份 | 当前登录用户、Interactive、Limited（与现有 `OLBR_DeployWatcher` 一致）；需要保持该用户自动登录会话，任务无 S4U/服务账号回退 |
| 备份目录 | 默认 `D:\02_olbr_backups`（生产仓库之外；可由安装参数覆盖） |
| 备份集 | `sets\yyyyMMdd-HHmmss\`，含 `manifest.json`、`SHA256SUMS` 与 `.complete` 完成标记 |
| 原子发布 | 所有组件先写 `_staging`；全部成功并写完 `.complete` 后整目录移入 `sets`；失败只清理本次 staging |
| 保留天数 | 默认 **14 天**；以备份集时间戳与当前 UTC 比较 |
| 最少份数 | 无论多旧，**最近 3 份完整备份必定保留** |
| 清理条件 | 仅删除 `sets` 下匹配 `yyyyMMdd-HHmmss`、带 `.complete` 且过期、且不属于最近 3 份的时间戳目录 |
| 失败时行为 | 备份失败**不执行**旧备份清理；保留清理失败时新备份集仍有效，但状态记为 `degraded` 并返回非零退出码 |
| 日志/状态 | `logs\backup.log` 追加；`state\last-backup.json` 记录最近一次 `success` / `degraded` / `failed`，不含数据行与口令 |
| 权限 | 备份根目录由脚本用 `icacls` 限制为当前用户、`SYSTEM`、`Administrators`；目录专用，不与共享文件混放 |

保留天数与最少份数可由安装参数调整；当前生产值与任务实际参数一致。磁盘空间估算：单个 PG 逻辑快照约 0.8～0.9 GB，14 天约 12 GB 量级，另加很小的 SQLite 快照与日志；实际容量按运行记录复核。

## 四、备份内容与校验

每个备份集包括：

- `myapp.dump`、`myapp.dump.searchpath`；
- `local-authority.db`、`portal-auth.db`、`sqlite-meta.json`；
- `SHA256SUMS`、`manifest.json`、`.complete`。

生成阶段的自动校验：

1. `pg_dump -Fc` 退出码为 0；
2. `pg_restore -l` 能读取归档且退出码为 0，记录 TOC 条目数；
3. `psql` 读取源库 `search_path`，非空才发布；
4. 两个 SQLite 快照 `PRAGMA integrity_check=ok`，本地权威三表的快照行数与源库读取时一致；
5. 对全部数据文件计算 SHA-256 并写 `SHA256SUMS`；
6. 写 `manifest.json` 与 `.complete` 后才发布整个备份集。

## 五、恢复与验收

### 已验证（2026-12-31）

- 在仓库外测试目录（`D:\02_olbr_backup_test_20261231`）执行一次完整真实备份：PG 归档 `834.77 MB`、`pg_restore -l` 出 1091 条 TOC、耗时 204.5 秒；两个 SQLite 快照 `integrity_check=ok`，本地权威表快照行数为 credentials=25、task_schedule_config=76、email_recipients=12，可被 `local_authority_tools.py check` 读取并与生产三表行数一致；`SHA256SUMS` 的 5 个数据文件校验全部通过，`manifest.json` 与 `.complete` 存在。
- 以模拟的旧备份集验证保留策略：仅修改测试目录，不触碰生产备份；设 `RetentionDays=1, MinCopies=3` 后再做一次真实备份，5 个过期完整测试集被删，最近 3 份完整集保留；无 `.complete` 的目录、非时间戳命名目录均未被删，超过 1 天的失败残留 staging 被清理。
- 生产首跑（2026-12-31 16:54:02–16:59:17 UTC，315.6 秒）：计划任务 `OLBR_DataBackup` 状态 `Ready`、`LastTaskResult=0`，下次运行 2027-01-01 01:30（本机时间）；生产备份集 `D:\02_olbr_backups\sets\20261231-165402` 的 `myapp.dump` 为 833.71 MB、`pg_restore -l` 可读且 TOC 1094 条；5 个数据文件 SHA-256 全部匹配；两个 SQLite 快照 `integrity_check=ok`；本地权威三表行数 25/76/13 与生产当前一致；`local_authority_tools.py check` 通过；备份根目录 ACL 仅当前用户、`SYSTEM`、`Administrators`。
- 失败告警已验证（2026-12-31）：`apps/my_app/tests/test_backup_alert.py` 5 项离线测试通过（failed/degraded 触发、success 跳过、sender 异常不抛出、dry-run 不访问推送通道、错误摘要单行截断）；在仓库外临时目录用缺失本地库强制制造一次 SQLite 失败，日志显示告警按 dry-run 处理、状态仍为 `failed`、脚本退出码仍为 1、旧备份清理未执行。真实微信发送未做演练，生产发送能力取决于既有 `weixin` 凭据与推送通道。

### 恢复入口

- PG：使用隔离 PostgreSQL 实例恢复，步骤和 2026-12-30 演练证据见 `backup-restore-drill-2026-12-30.md`；生产切换需单独评审。
- 本地权威表：用 `ops\deploy\local_authority_tools.py migrate --source <备份集>\local-authority.db --target <新 app.db>`，该工具只处理三张权威表并做行哈希校验。
- 门户 auth：停门户服务后替换 `portal-auth.db`，同时处理 `-wal`/`-shm`，启动后做登录与账号管理验证；禁止带服务热替换。

### 目标与当前差距

- **RPO**：正常运行下不超过 24 小时；机器整夜关机、无人登录或计划任务未运行会扩大实际 RPO。`StartWhenAvailable` 会在恢复后尽快补跑，但不保证跨日补全。
- **RTO**：2026-12-30 的 PG 隔离恢复耗时约 927 秒，另加约 6 分钟逐表核对；这是在隔离实例实测值，不是生产切换承诺。本期新增的 SQLite/门户 auth 恢复尚未做端到端演练。
- **主动告警（2026-12-31 已补脚本内失败告警）**：备份脚本写完 `state\last-backup.json` 后，遇到 `failed` / `degraded` 会调用 `ops\backup\backup_alert.py`，复用 `ops\agent-nudge\status_probe.py` 的现有内部微信推送凭据与通道发送摘要；`success` 不推送，告警发送失败只记 `WARN`，不改变备份状态与退出码。未覆盖：计划任务未启动、脚本被强杀等来不及写状态的场景；尚无独立心跳看门狗检查备份新鲜度。未接入短信/工单/邮件通道之外的新收件人。
- **异机副本**：当前仅本机磁盘；机房/主机故障场景尚不能恢复。需先确定目标存储与网络策略再实施。

## 六、运维与验收清单

| 检查 | 频率 | 证据 |
| --- | --- | --- |
| 计划任务 `OLBR_DataBackup` 为 Ready，下次运行时间合理 | 每周 | `Get-ScheduledTask` / `install-data-backup.ps1 -Status` |
| `state\last-backup.json` 最近状态为 `success` | 每日/每周 | 状态文件与 `logs\backup.log` |
| 最近备份集有 `.complete`、`manifest.json`、`SHA256SUMS` | 每周 | `sets` 目录列表 |
| 抽查 SHA-256 与 SQLite `integrity_check` | 每月或演练前 | 校验命令输出 |
| PG 隔离恢复与 SQLite/门户 auth 恢复演练 | 每半年或备份方案变更后 | 演练报告（证据不得写入生产快照内容） |
| 保留策略结果（过期清理、最少 3 份） | 每季度审计 | 备份集列表与日志/任务参数 |

## 七、后续待办

1. ~~接入备份失败主动告警~~ —— **2026-12-31 已完成脚本内 failed/degraded 告警**（复用现有内部微信通道）。剩余：为“任务未启动/脚本被强杀”增加独立心跳看门狗（检查最近成功备份时间与状态新鲜度），避免只有写不出状态时无人知道。
2. 选定异机备份目标并实施加密传输与异机保留。
3. 下一轮受控演练补做 `local-authority.db` 写入恢复、门户 auth 停机替换恢复和恢复后页面回归。
4. ~~由项目负责人确认 RPO/RTO 与保留 14 天/最少 3 份~~ —— **2026-12-31 项目负责人（用户）确认满足业务要求**；见第一节“业务确认”。
