# 平台运行基线快照

- 采样时间（UTC）：2026-12-29T14:21:30+00:00
- 数据入口：http://127.0.0.1:7038

## 1. 健康检查

| 项 | 值 |
| --- | --- |
| status | ok |
| db_mode | pg |
| database | postgresql |
| db_exists | True |

## 2. 任务执行概况

| 指标 | 数量 |
| --- | --- |
| 已注册任务 | 96 |
| 已启用 | 91 |
| 已停用 | 5 |
| 运行中 | 7 |

### 2.1 任务新鲜度状态分布

| 状态 | 数量 |
| --- | --- |
| disabled | 5 |
| healthy | 62 |
| recovering | 1 |
| running | 7 |
| warning | 21 |

### 2.2 需要关注的任务（warning / overdue / unknown 等，共 22 个）

| task_id | 分类 | 状态 | cron | 最近成功（UTC） |
| --- | --- | --- | --- | --- |
| battery_email | battery | warning | 10 7,19 * * * | — |
| pm_site_snag_sync | eflow | recovering | */10 * * * * | — |
| ccn_free_rating_chart_email | email | warning | 45 7 * * * | — |
| intl_mou_daily_email | email | warning | 0 7 * * * | — |
| ipran_m6k_chart_email | email | warning | 15 8 * * * | — |
| liberia_email_1h | email | warning | 15 * * * * | — |
| liberia_email_8h | email | warning | 20 */8 * * * | — |
| mtn_mou_daily_email | email | warning | 0 7 * * * | — |
| transmission_link_daily_email | email | warning | 0 8 * * * | — |
| fw_kpi_sync | fw_kpi | warning | 15 7 * * * | — |
| kpi_ms_contract | kpi_email | warning | 30 5 * * * | — |
| kpi_ms_wo_sla | kpi_email | warning | 35 5 * * * | — |
| kpi_ran_availability | kpi_email | warning | 35 6 * * * | — |
| kpi_sp_consumables | kpi_email | warning | 40 6 * * * | — |
| kpi_sp_spareparts | kpi_email | warning | 45 5 * * * | — |
| sp_email_details | kpi_email | warning | 5 7 * * * | — |
| sp_material_report | kpi_email | warning | 45 7 * * * | — |
| sp_online_report_send | kpi_email | warning | 35 6 * * * | — |
| mailbox_cleanup | mailbox | warning | 0 * * * * | — |
| packet_loss_email | packet_loss | warning | 45 6 * * * | — |
| ran_inventory_device_email | ran_ume | warning | 30 4 * * * | — |
| ume_in_osg_report | ume_in | warning | 30 6 * * * | — |

## 3. 数据新鲜度巡检

| 项 | 值 |
| --- | --- |
| 巡检完成时间 | 2026-12-29T14:18:16.420337 |
| 巡检执行成功 | True |
| 耗时（秒） | 192.42 |
| 数据全部新鲜 | False |
| 检查项数 | 127 |
| 滞后/异常项数 | 38 |
| 可达数据库 | 6 |
| 数据库总数 | 6 |
| 任务健康检查可用 | True |
| 任务执行健康问题数 | 3 |

### 3.1 滞后/异常项按库汇总

| 库 / 域 | 项数 |
| --- | --- |
| ran_kpi_daily.sqlite3 | 4 |
| ran_kpi_daily_202606.sqlite3 | 4 |
| db.sqlite3 | 9 |
| ipran_ume_kpi.sqlite3 | 10 |
| lbr_ms_sla_kpi.sqlite3 | 6 |
| avail_recon 可用率核对宽表 | 1 |
| progress Progress 宽表 | 1 |
| task_health | 3 |

### 3.2 滞后/异常明细（展示 38 条）

| 库 / 域 | 表 | 原因 |
| --- | --- | --- |
| ran_kpi_daily.sqlite3 | 2G_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:00 跑完，T+1） |
| ran_kpi_daily.sqlite3 | 3G_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:00 跑完，T+1） |
| ran_kpi_daily.sqlite3 | FDD_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:00 跑完，T+1） |
| ran_kpi_daily.sqlite3 | TDD_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:00 跑完，T+1） |
| ran_kpi_daily_202606.sqlite3 | 2G_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 02:30 跑完，T+1） |
| ran_kpi_daily_202606.sqlite3 | 3G_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 02:30 跑完，T+1） |
| ran_kpi_daily_202606.sqlite3 | FDD_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 02:30 跑完，T+1） |
| ran_kpi_daily_202606.sqlite3 | TDD_OLIB_Network_KPIs | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 02:30 跑完，T+1） |
| db.sqlite3 | 2G_Main_Kpi_Cell_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 2G_Main_Kpi_Site_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 2G_Main_Kpi_group_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 3G_Main_Kpi_Cell_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 3G_Main_Kpi_Site_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 3G_Main_Kpi_group_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 4G_Main_Kpi_Cell_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 4G_Main_Kpi_Site_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| db.sqlite3 | 4G_Main_Kpi_group_Daily | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 04:30 跑完，T+1） |
| ipran_ume_kpi.sqlite3 | Banjor_ELWA_me_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | DWDM_OPTICAL_me_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | Gbarnga_Buchanna_RIA_Kakata_me_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | HQ_M6K_FW_bnctp_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | IPCORE_HQ_ODC_bnctp_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | IPCORE_SWITCHES_ip_interface_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | IPRAN_ALL_me_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | IPRAN_OPTICAL_me_1day | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | Metro_ring_me_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| ipran_ume_kpi.sqlite3 | OLT_bnctp_15mins | 窗口 [2026-12-29 12:15:04 ~ now] 内无数据，期望 最新时间戳距 now <= 2.0h |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_FDD1day_NW | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_FDD1day_SITE | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_GSM1day_NW | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_GSM1day_SITE | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_UMTS1day_NW | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| lbr_ms_sla_kpi.sqlite3 | Hourly_KPI_RPA_SITE_MS_SLA_UMTS1day_SITE | 窗口 [2026-12-28 ~ now] 内无数据，期望 最新日期 >= 2026-12-28（任务 05:11 跑完，T+1） |
| avail_recon 可用率核对宽表 | availability_daily | 最新 Begin_Time=2026-12-25，早于期望（最新日期 >= 2026-12-28（任务 06:10 跑完，T+1））—— 派生表停更 |
| progress Progress 宽表 | progress_full | 最新 Alarm Occur Time=2026-12-26 12:26:49，早于期望（最新日期 >= 2026-12-28（任务 07:50 跑完，T+1））—— 派生表停更 |
| task_health | task_execution_log | 任务最近 24h 无执行记录: ['whatsapp_kb_sync_push_rules', 'whatsapp_kb_sync_alarm_rules'] |
| task_health | task_execution_log(success) | 2 个任务因**外部依赖不可用**而逾期（任务在正常重试，非停摆；逐条失败告警由 task_runner 发出）: liberia_email_1h、mailbox_cleanup     最近失败示例: EWS_DEFERRED: 邮箱通道未恢复（server_down，最后探测 2026-12-29T13:12:38：ErrorTimeoutExpired: Reraised from Con |
| task_health | task_execution_log(success) | 任务成功逾期（超过一个调度周期无成功执行）: ['liberia_email_1h（最后成功 2026-12-29T00:21:04，12-29 01:15 应产出新一期）', 'mailbox_cleanup（最后成功 2026-12-29T00:00:11，12-29 01:00 应产出新一期）'] |

## 4. 近 7 天失败聚类（Top 10）

- 失败记录：200 条（达到接口上限 200，实际可能更多），聚类：49 个

| 次数 | 状态 | 错误分类 | 涉及任务 | 最近发生（UTC） |
| --- | --- | --- | --- | --- |
| 74 | active | eFlow Punchlist 请求失败 | pm_site_snag_sync | 2026-12-29T14:20:00.990535 |
| 4 | active | EWS_DEFERRED | battery_email, intl_mou_daily_email, mailbox_cleanup, mtn_mou_daily_email | 2026-12-29T07:10:03.585982 |
| 2 | active | EWS_DEFERRED | ipran_m6k_chart_email, liberia_email_1h | 2026-12-29T08:20:48.623296 |
| 2 | active | EWS_DEFERRED | mailbox_cleanup, transmission_link_daily_email | 2026-12-29T08:02:43.654433 |
| 2 | active | EWS_DEFERRED | ccn_free_rating_chart_email, sp_material_report | 2026-12-29T07:46:57.610716 |
| 2 | active | EWS_DEFERRED | fw_kpi_sync, liberia_email_1h | 2026-12-29T07:16:22.872620 |
| 2 | active | EWS_DEFERRED | kpi_ran_availability, kpi_sp_consumables | 2026-12-29T06:40:03.005604 |
| 2 | active | Email | sp_online_report_send, ume_in_osg_report | 2026-12-29T06:35:03.645181 |
| 2 | active | EWS_DEFERRED | kpi_ms_contract, kpi_ms_wo_sla | 2026-12-29T05:35:03.367525 |
| 1 | active | EWS_DEFERRED | liberia_email_1h | 2026-12-29T14:18:16.912740 |
