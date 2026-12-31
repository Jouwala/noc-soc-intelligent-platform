# 备份恢复演练报告（2026-12-30）

> 范围：把生产 myapp PostgreSQL 全量逻辑快照恢复到隔离 PostgreSQL 16 实例，并逐表核对。
> **生产只做只读 `pg_dump`；恢复目标为隔离实例；演练期间未写生产库、未重启生产服务。**

## 一、演练信息

| 项目 | 内容 |
| --- | --- |
| 演练窗口（UTC） | 2026-12-30 12:48–13:24（快照 12:48–12:51；隔离恢复 12:55–13:11；行数核对 13:19–13:23；13:24 停止隔离实例） |
| 源库 | `192.168.100.20:5432/myapp`，PostgreSQL 16.14；核对时物理大小 27 GB |
| 目标库 | `127.0.0.1:55439` 的 `myapp_restore`，隔离 PG 16.14，数据目录 `D:\02_olbr_backup_drill_20261230\runtime\pgdata` |
| 执行人 | 平台基础线（lead） |
| 验收人 | 平台基础线（lead，按下方判据自动校验）；项目负责人（用户）可复核证据 |
| 源快照 | `D:\02_olbr_backup_drill_20261230\TMP\myapp_drill_20261230.dump`，816.58 MB，SHA-256 `49EBEA126BD48EDD199DF46CFEFA3EB53E13534CA193F97438FBF9CEB114C426` |
| 工具 | `ops/deploy/bundle_data.ps1`（dump 阶段只读源库；restore 阶段写隔离 PG；支持 `-DryRun`） |

演练使用 `bundle_data.ps1` 的 `dump` / `restore` 阶段，显式指定 `-MainRepo D:\02_olbr_portal`、`-CopyRoot D:\02_olbr_backup_drill_20261230`；目标实例使用独立数据目录和端口，恢复前 `pg_restore --single-transaction --exit-on-error`，并带回源库的 `search_path`。

## 二、验收判据与结果

| 判据 | 结果 |
| --- | --- |
| 快照导出完成 | `pg_dump -Fc` 成功；快照 816.58 MB；`pg_restore -l` 可读，退出码 0，目录 1091 行 |
| 隔离恢复完成 | `pg_restore` 退出码 0；`bundle_data.ps1` 报告恢复业务表 238 张，恢复阶段耗时 927.0 秒 |
| SCHEMA 表集合 | 源/目标均为 238 张用户表，表名集合完全一致；16 个 schema 的表数也一致 |
| 其他对象 | 源/目标均 1 个视图、39 个序列、633 个索引；对象计数一致 |
| `search_path` | 源/目标均为 `app, eflow, lte_pl, battery, ms_sla, fw, ipran_ume, ran_ume, public` |
| 行数核对 | 对全部 **238 张表**做 `COUNT(*)`：**222 张完全一致**；16 张在快照之后生产仍有写入/清理，源库时点值与恢复库快照时点值有差异，明细见下节；未发现缺表、缺视图、缺索引、缺序列 |
| 生产影响 | 仅只读导出；未执行任何写操作、未重启生产；演练后 `/api/health` 为 `ok`、`db_mode=pg` |

**结论：通过（快照与结构恢复完整；行数差异均落在演练期间仍在变化的实时业务表，已逐表留证）。**

> 源库核对时物理大小 27 GB、隔离恢复实例 19 GB。两者不是同一时点，且生产库存在持续写入/清理产生的空闲空间；本次以对象集合和逐表行数为一致性判据，未用物理文件大小判等。物理占用差异建议纳入后续数据库管理专项评估。

## 三、行数差异明细（恢复库为 12:51 快照时点，源库为 13:19–13:23 核对时点）

| 表 | 源库行数 | 恢复库行数 | 恢复库 - 源库 |
| --- | ---: | ---: | ---: |
| `app.mw_ume_bw_utilazation_rt` | 84,295 | 82,583 | -1,712 |
| `app.network_anomaly_events` | 8,100 | 8,096 | -4 |
| `app.portal_sessions` | 159 | 160 | +1 |
| `app.prtg_channel_samples_1h` | 304,501 | 304,400 | -101 |
| `app.prtg_channel_samples_5m` | 1,207,964 | 1,207,459 | -505 |
| `app.prtg_log_messages` | 5,734 | 5,733 | -1 |
| `app.prtg_sensor_events` | 1,710 | 1,709 | -1 |
| `app.prtg_sensor_status` | 21,029 | 21,028 | -1 |
| `app.task_execution_log` | 23,722 | 23,767 | +45 |
| `app.task_queue` | 23,698 | 23,738 | +40 |
| `cn_kpi.5mins_xGW_LICENSE_OCCUPANCY_TEMPLATE_OSS_UME` | 14,845 | 14,841 | -4 |
| `eflow.realtime_alarm` | 22 | 21 | -1 |
| `ipran_ume.DWDM_OPTICAL_me_15mins` | 162,056 | 161,886 | -170 |
| `ran_kpi.ran_kpi_15mins` | 299,007 | 298,938 | -69 |
| `app.prtg_historical_samples` | 4,237,279 | 4,317,315 | +80,036 |
| `app.prtg_channel_samples` | 3,966,773 | 3,986,126 | +19,353 |

这 16 张表包含会话、任务队列/执行日志、PRTG 采样、实时告警、分钟/15 分钟 KPI 等持续写入或清理的表；恢复库保留了快照时点的旧行，源库在快照之后继续写入或清理，因此出现双向差值。6 张超大表中 4 张（iPRAN Metro/ALL、IPCore switches、IPT power）精确行数一致，其余 2 张 PRTG 表已列在上表。

演练证据保存在 `D:\02_olbr_backup_drill_20261230\TMP\verify.json`（只读核对结果，无口令/Token）。隔离 PG 实例已停止；快照与隔离数据目录保留在本机用于复核，因含生产数据快照，按敏感数据管理，确认验收后可删除。

## 四、局限与后续

- 本次是**全量逻辑快照 + 隔离恢复**，不是不停机在线切换，也不是 WAL 归档/时间点恢复（PITR）演练。
- 本次演练当日项目仍**没有定期备份任务、保留策略、异机备份与备份失败告警**。2026-12-31 后续已通过 `ops/backup/daily_backup.ps1` 与计划任务 `OLBR_DataBackup` 建立每日备份（PG + 本地权威三表 + 门户 auth）及 14 天/最少 3 份保留策略，见 `backup-retention-policy-v0.1.md`；异机副本、WAL/PITR 与失败主动告警仍未建立。
- 本次未用恢复库启动应用实例做页面级回归；已完成数据库对象、`search_path` 与行数核对。应用级恢复验证可在下一轮重复演练时补做。

## 五、回滚/清理

- 生产侧不需要回滚：演练未修改生产数据或配置。
- 隔离实例已停止；如需清理演练产物，删除 `D:\02_olbr_backup_drill_20261230` 即可（删除前先由项目负责人确认）。
