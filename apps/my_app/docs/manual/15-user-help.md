# my_app 使用帮助

> 面向使用者的平台功能与操作指南。本文件由「使用帮助」页面同源生成（frontend/src/helpMarkdown.ts），内容依据 docs/manual/ 各章与 backend/task_registry.py 整理。生成日期：2027-01-01。

> 站内入口：侧边栏「使用帮助」，或直链 `http://<host>/myapp/?page=help`。

---

## 目录

- [1. 平台简介](#1-平台简介)
- [2. 通用操作](#2-通用操作)
- [3. 任务管理详解（97 个任务）](#3-任务管理详解)
- [4. 页面指南](#4-页面指南)
- [5. 运维与排障](#5-运维与排障)
- [6. 常见问题](#6-常见问题)

## 1. 平台简介

面向网络运维的自动化数据平台：定时从 eFlow、各制式网管（RAN/iPRAN/CNN/MW UME、CN EMS）、FineBI、FTP、邮箱等上游系统采集与同步数据，统一入库后以看板、表格与报告的形式呈现。

典型链路：定时任务采集 → 数据入库（PostgreSQL 主库 + 各任务独立 SQLite）→ 看板展示 / Excel 报表与邮件、WhatsApp 分发 → 告警与工单闭环分析。

服务场景是「每天要看板、要发报表、报表不能漏」的 NOC 运维：41+ 个定时任务、20+ 个功能页、失败自动重试与漏跑补投、进程级看门狗自愈。

**它做什么**

- 41+ 个定时任务驱动数据采集与报表投递（backend/task_registry.py 统一注册）
- 所有功能页在一个 SPA 内，中英文可切换，看板指标可点击下钻
- 通用表能力：任意表浏览、字段画像、Excel/CSV 导入导出、视图模板
- 自动补漏：失败任务自动重试、漏跑任务自动补投；进程自愈：看门狗托管 + 心跳强杀重拉

**它不做什么（能力边界）**

- 没有多用户体系：没有注册/角色/审计，任何能访问入口的人都拥有完整操作能力
- 不对外提供 HTTPS：TLS 需由前置 nginx 终结；上游证书校验默认关闭
- 不做数据编辑：数据「抓进来只读」，页面无业务写回上游的能力（仅凭据/收件人/排程等配置可写）
- 不是高可用服务：单实例锁（db/instance.lock）保证同机只跑一份，无集群与故障转移

---

## 2. 通用操作

| 操作 | 说明 |
| --- | --- |
| 侧边栏导航 | 侧边栏默认收起，点左上角 ☰ 按钮展开/收起；移动端以抽屉浮层从顶栏下方滑出。 |
| 新标签页打开 | 在左侧菜单项上右键 → 「在新标签页打开」，适合大屏/多屏分屏值守。 |
| 直链访问 | 任何页面都可用 ?page=<key> 直接打开，例如 /myapp/?page=battery，可收藏、可分享。 |
| 自动刷新 | 默认关闭，且每个页面各自设置：顶栏右上角头像菜单里的「自动刷新」开关 + 间隔下拉对任何页面都可用，打开时落到该页建议间隔（实时告警页 1 分钟、看板页 5 分钟、上游日更的报表 15 分钟、配置与操作页 30 分钟），可再用下拉调整为 0/30 秒~30 分钟；选择按页记忆在本机（localStorage），换页面互不影响。关掉开关即停止。正在输入、弹窗打开或标签页在后台时本轮自动跳过，不打断操作。 |
| 主题与语言 | 右上角切换深/浅色主题与中/英文界面，偏好自动保存在本机（localStorage）。 |
| 数据新鲜度 | 部分页面页头显示「最近同步」时间。看板数据由定时任务写入，各任务频率不同（实时告警每分钟、微波拓扑每天 05:15、丢包每天 06:30 等），完整清单见「任务管理详解」。 |

---

## 3. 任务管理详解

### 3.1 一条任务的一生

**① 调度到点** APScheduler 在后端进程内按 cron 到点触发（backend/task_runner.py）。默认 cron 写在 task_registry.py 的 TASK_SPECS，实际排程读 task_schedule_config 表——所以在页面改排程立即生效且重启不丢。

**② 入队** enqueue_task() 向主库 task_queue 写一行待执行记录。

**③ worker 认领** 对应分组的 worker 进程用 UPDATE…RETURNING 原子认领该行（backend/worker.py）。MY_APP_TASK_QUEUE=1 未设置时退化为调度器进程内线程执行。

**④ 执行** run_task() 调用真正的 service 函数（task_registry.py 里每条任务声明 func 或 loader=("模块路径","函数名") 懒加载）。业务函数抛异常即记为失败——不要在业务代码里吞异常。

**⑤ 回写终态** _finish() 回写任务终态并写 task_execution_log 执行历史（队列与执行日志保留 7 天）。失败时经微信 + 邮件双通道通知。

### 3.2 Worker 分组：组内串行、组间并行

| 组 | 约束原因 |
| --- | --- |
| **u** | RAN UME 单账号会话，组内必须串行（并发会被踢会话）；2026-11-07 新增 23:00 的 ran_element_management_sync（RNM 网元管理表格落 PG），与 02:00 的 ran_ume_daily 共用 zte_ume 会话；2026-11-24 新增周日 02:00 的 ngi_param_coverage_sync（NGI 工参与覆盖网格落 PG，独立主机 + 独立 ngi 凭据，不占 UME 会话；2026-12-02 新增周日 04:00 的 ngi_composite_build（只读 PG 重新生成位置页「综合评估（200 米）」图层，不访问外部系统、不用凭据，排在 ngi_param_coverage_sync 之后） |
| **n** | 网管 / eFlow API / 远程系统：彼此独立但保守同组 |
| **v** | VMAX 门户（本机 8790 单会话代理）：三个任务共用同一会话必须串行；2026-09-18 从 n 组拆出，不再被 1.5~2h 长任务堵住 |
| **m** | 内务轻任务：EWS 邮件会话 + 截图/WhatsApp 文件依赖 |
| **c** | CN EMS 独立会话：缓存同步与日聚合共享 _pmcache，同组保证互斥 |
| **x** | 实时告警专属组：2026-10-15 从 n 组拆出，独占一条道不再排在 eflow_sync 等长任务后面（此前最差排队 854s） |
| **g** | RAN Greenplum 取数组：2026-10-19 新增。上游是 control1 两跳 SSH，与 eFlow/UME/VMAX GBase 无会话交集。独立成组的理由是故障域而非时长（实测单轮 72.6s）—— 这条链路每一跳都可能挂死在网络层，与当年 s 组 sp_data_sync 挂死 5.5h 拖停整组同型，而 m 组跑着每分钟的告警 WhatsApp 推送 |
| **s** | SP 备件 SFTP：独立 SFTP 服务器 + UNC 镜像库，2026-09-27 从 n 组拆出（曾是 n 组最大单体负载，也是已知挂死源） |
| **w** | MW UME 微波网管（凭证分组 mw_ume）：独立会话，2026-09-27 从 n 组拆出，避免 */15 的实时同步排在长任务后面 |
| **p** | PG 全量快照专属组：2026-10-28 从 m 组拆出。本任务每小时 :45 把 PG 全库灌进 db/app.db（113 表 / 489 万行 / 1.5GB，实测单轮 577~1174s），挂在 m 组会把每分钟的告警推送一起堵死 |

> ⚠️ **新增任务必须同时登记进 `worker_watchdog.py` 的 `GROUP_TASK_MAP`** —— 只写 `TASK_SPECS` 不分组 = 任务入队后永远 pending。这是本项目已发生过四次的事故模式（finebi_report_sync / whatsapp_send_ext / sp_email_details / 2026-09-18 的 olib_soc 与 vmax_multi_data_sync）。

### 3.3 全量任务清单（97 个）

| 任务 | task_id | 默认 cron | 组 | 工作流脚本 |
| --- | --- | --- | --- | --- |
| eFlow 数据同步 | `eflow_sync` | `22 * * * *` | n | `services/eflow/sync_from_eflow_api.py → sync_from_eflow_api(mode="delta")` |
| eFlow 每日全量同步 | `eflow_sync_full` | `0 1 * * *` | n | `services/eflow/sync_from_eflow_api.py → sync_from_eflow_api(mode="full")` |
| Site PM Snag 同步 | `pm_site_snag_sync` | `*/10 * * * *` | n | `backend/services/pm/pm_snag_sync.py → run_pm_site_snag_sync` |
| RAN UME 日报 | `ran_ume_daily` | `0 2 * * *` | u | `services/ran/ran_ume_service.py → run_ran_ume_full_task` |
| RAN 资产台账按设备邮件 | `ran_inventory_device_email` | `30 4 * * *` | u | `services/ran_inventory/ran_inventory_device_mail.py → run_ran_inventory_device_email` |
| Site Outage 截图 | `site_outage_screenshot` | `0 1 * * *` | m | `services/site/site_outage_service.py → run_site_outage_screenshot` |
| WhatsApp 消息发送 | `whatsapp_send` | `0 3 * * *` | m | `services/whatsapp/whatsapp_service.py → run_whatsapp_send` |
| WhatsApp 消息发送（Baileys） | `whatsapp_send_baileys` | `0 4 * * *` | m | `services/whatsapp/whatsapp_send_baileys_service.py → run_whatsapp_send_baileys` |
| eFlow P1 告警 WhatsApp 推送 | `tt_alarm_whatsapp_alert` | `2-59/5 * * * *` | m | `services/tt/tt_alarm_whatsapp_service.py → run_tt_alarm_whatsapp_alert` |
| MS SLA 完整同步 | `ms_sla_full` | `0 5 * * *` | n | `services/ms/ms_sla_service.py → run_full_sync` |
| DC server 告警 WhatsApp 推送 | `ume_alarm_whatsapp_alert` | `* * * * *` | m | `services/ume_alarm/ume_alarm_whatsapp_service.py → run_ume_alarm_whatsapp` |
| FMM 站点监控 WhatsApp | `fmm_site_monitor` | `17 * * * *` | m | `services/fmm_site_monitor.py → run_fmm_site_monitor` |
| Fiber Break 告警自动派单 | `eflow_fiber_assign` | `3-59/5 * * * *` | m | `services/eflow_fiber/fiber_assign_service.py → run_fiber_assign` |
| 5G 站点告警自动派单 | `eflow_5g_assign` | `8-59/5 * * * *` | m | `services/eflow_5g/g5_assign_service.py → run_5g_assign` |
| CMDB 站点同步比对 | `eflow_site_update` | `0 7 * * *` | m | `services/eflow/eflow_site_update_task.py → run_eflow_site_update` |
| eFlow 实时告警同步 | `eflow_active_alarm` | `*/1 * * * *` | x | `services/eflow/eflow_api_client.py → fetch_and_save_active_alarm` |
| eFlow 历史告警同步 | `eflow_history_alarm` | `0 */3 * * *` | n | `services/eflow/eflow_api_client.py → fetch_and_save_history_alarm` |
| eFlow TT 规则收集与匹配检查 | `eflow_tt_rules_check` | `20 4 * * *` | n | `services/eflow_rules/eflow_tt_rules_check_task.py → run_eflow_tt_rules_check` |
| RAN Main KPI 同步 | `main_kpi_sync` | `0 4 * * *` | u | `services/ran/ran_ume_main_kpi.py → run_main_kpi_sync` |
| RAN 小区可用性 1-Day 同步 | `cell_availability_sync` | `30 4 * * *` | u | `services/ran/ran_cell_availability_sync.py → run_cell_availability_sync` |
| RAN Cells KPI 同步 | `cells_kpi_sync` | `50 4 * * *` | u | `services/ran/ran_cells_kpi_sync.py → run_cells_kpi_sync` |
| RAN Network KPI 同步 | `network_kpi_sync` | `0 5 * * *` | u | `services/ran/ran_ume_network_kpi.py → run_network_kpi_sync` |
| 可用率核对宽表重建 | `avail_recon_sync` | `10 6 * * *` | u | `services/avail/avail_recon_sync.py → run_avail_recon_sync` |
| BP Cells Report 更新 | `bp_report_sync` | `20 6 * * *` | u | `services/bp/bp_report_sync.py → run_bp_report_sync` |
| CNN UME KPI 同步 | `cnn_kpi_sync` | `0 6 * * *` | n | `services/cnn/ccn_ume_kpi_service.py → run_cnn_kpi_sync` |
| CNN UME KPI 5分钟同步 | `cnn_kpi_sync_5mins` | `*/15 * * * *` | n | `services/cnn/cnn_ume_kpi_5mins_service.py → run_cnn_kpi_sync_5mins` |
| CN 小时KPI同步 | `cn_hourly_kpi_sync` | `5 * * * *` | n | `services/cn_kpl/cn_hourly_kpi_service.py → run_cn_hourly_kpi_sync` |
| SP 备件数据同步 | `sp_data_sync` | `10 * * * *` | s | `services/sp/get_sp_table.py → run_sp_data_sync` |
| iPRAN UME KPI 同步 | `ipran_kpi_sync` | `0 * * * *` | u | `services/ipran/ipran_ume_kpi_service.py → run_ipran_kpi_sync` |
| DWDM 光功率同步 | `dwdm_optical_sync` | `13,28,43,58 * * * *` | u | `services/ipran_topo/dwdm_power.py → run_dwdm_power_sync` |
| Liberia 宕站 1小时报告邮件 | `liberia_email_1h` | `15 * * * *` | m | `services/email/liberia_email_report.py → run_1h_report` |
| Liberia 宕站 8小时报告邮件 | `liberia_email_8h` | `20 */8 * * *` | m | `services/email/liberia_email_report.py → run_8h_report` |
| MS Contract KPIs 日报邮件 | `kpi_ms_contract` | `30 5 * * *` | m | `services/email/kpi_email_report.py → run_ms_contract_kpi` |
| MS WOs SLA 日报邮件 | `kpi_ms_wo_sla` | `35 5 * * *` | m | `services/email/kpi_email_report.py → run_ms_wo_sla` |
| SpareParts 备件报表邮件 | `kpi_sp_spareparts` | `45 9 * * *` | m | `services/email/kpi_email_report.py → run_sp_spareparts` |
| Comsumables 耗材报表邮件 | `kpi_sp_consumables` | `50 9 * * *` | m | `services/email/kpi_email_report.py → run_sp_consumables` |
| SP 备件报表生成 | `sp_report_generate` | `15 5 * * *` | m | `services/email/kpi_email_report.py → run_sp_report_generate` |
| SP 备件周报（上周一→上周日） | `sp_weekly_report` | `0 7 * * mon` | m | `services/email/kpi_email_report.py → run_sp_weekly_report` |
| SP 备件明细报表邮件 | `sp_email_details` | `5 7 * * *` | m | `services/email/kpi_email_report.py → run_sp_details_email` |
| SP 备件明细分文件邮件 | `sp_details_files_email` | `5 10 * * *` | m | `services/email/kpi_email_report.py → run_sp_details_files_email` |
| Comsumables&SpareParts Report Whatsapp | `sp_whatsapp_report` | `55 7 * * *` | m | `services/email/kpi_email_report.py → run_sp_whatsapp_report` |
| SP 物料库存与消耗报表邮件 | `sp_material_report` | `45 7 * * *` | m | `services/email/kpi_email_report.py → run_sp_material_stock_consumption` |
| MS Network Availability 日报邮件 | `kpi_ran_availability` | `30 9 * * *` | m | `services/email/kpi_email_report.py → run_ran_availability` |
| EWS 恢复后邮件补发 | `email_recovery` | `*/10 * * * *` | m | `services/email/email_recovery.py → run_email_recovery_task` |
| Packet Loss 丢包同步 | `packet_loss_sync` | `30 6 * * *` | u | `services/packet_loss_service.py → run_packet_loss_sync` |
| Packet Loss 丢包日报邮件 | `packet_loss_email` | `45 6 * * *` | u | `services/email/kpi_email_report.py → run_packet_loss_email` |
| IP RAN M6K-FW 图表邮件 | `ipran_m6k_chart_email` | `45 6 * * *` | m | `services/ipran/ipran_chart_service.py → run_ipran_m6k_chart_email` |
| CNN Free Rating 图表邮件 | `ccn_free_rating_chart_email` | `45 7 * * *` | m | `services/cnn/ccn_free_rating_chart_service.py → run_ccn_free_rating_chart_email` |
| MTN MOU 日报图表邮件 | `mtn_mou_daily_email` | `0 7 * * *` | m | `services/mtn_mou_chart_service.py → run_mtn_mou_chart_email` |
| International MOU 日报图表邮件 | `intl_mou_daily_email` | `0 7 * * *` | m | `services/intl_mou_chart_service.py → run_intl_mou_chart_email` |
| International Traffic by Trunk 图表邮件 | `international_traffic_by_trunk_email` | `0 7 * * *` | m | `services/international_traffic_chart_service.py → run_international_traffic_chart_email` |
| FW 吞吐 KPI 同步+图表邮件 | `fw_kpi_sync` | `15 7 * * *` | n | `services/fw_kpi/fw_kpi_services.py → run_fw_kpi_sync` |
| 电池 KPI 同步 | `battery_kpi_sync` | `5 * * * *` | u | `services/battary_kpi_fetch/battery_kpi_service.py → run_battery_kpi_sync` |
| 电池 KPI 邮件 | `battery_email` | `10 7,19 * * *` | m | `services/battary_kpi_fetch/battery_kpi_service.py → run_battery_email` |
| 邮箱空间清理 | `mailbox_cleanup` | `0 * * * *` | m | `services/cleanup/mailbox_cleanup.py → run_mailbox_cleanup` |
| Incident Overview 数据同步 | `incident_overview_sync` | `20 * * * *` | m | `services/incident/incident_overview_sync.py → run_incident_overview_sync` |
| 数据库数据新鲜度巡检 | `db_freshness_check` | `15 * * * *` | m | `services/db/db_freshness_check.py → run_db_freshness_check` |
| 鉴权健康巡检 | `auth_health_check` | `0 7 * * *` | m | `scripts/auth_health_check.py → run_auth_health_check` |
| MTTR/TT 宽表重建 | `mttr_tt_sync` | `40 7 * * *` | m | `services/tt/mttr_tt_sync.py → run_mttr_tt_sync` |
| Progress 宽表重建 | `progress_sync` | `50 7 * * *` | m | `services/progress_sync.py → run_progress_sync` |
| 失败任务自动重试 | `auto_retry_failed` | `*/10 * * * *` | m | `services/auto_retry.py → run_auto_retry_task` |
| RAN CM 小区数据同步 | `cm_data_sync` | `30 8 * * *` | u | `services/cm_data/cm_data_export.py → run_cm_data_sync` |
| PG→SQLite 数据快照 | `pg_to_sqlite_sync` | `45 * * * *` | p | `backend/scripts/sync_pg_to_sqlite.py → main` |
| MW UME KPI 同步 | `mw_ume_kpi_sync` | `15 5 * * *` | w | `services/mw_ume/mw_ume_kpi_service.py → run_mw_ume_kpi_sync` |
| MW UME KPI 实时同步 | `mw_ume_kpi_sync_rt` | `*/15 * * * *` | w | `services/mw_ume/mw_ume_kpi_service.py → run_mw_ume_kpi_sync_rt` |
| CN EMS KPI 缓存同步 | `ems_kpi_cache_sync` | `*/15 * * * *` | c | `services/cn_ems/ems_kpi_service.py → run_ems_kpi_cache_sync` |
| CN EMS KPI 日粒度CSV | `ems_kpi_daily` | `20 0 * * *` | c | `services/cn_ems/ems_kpi_service.py → run_ems_kpi_daily` |
| CXO 看板数据缓存同步 | `cxo_dashboard_cache_sync` | `*/10 * * * *` | v | `services/cxo/cxo_dashboard_cache.py → run_cxo_dashboard_cache_sync` |
| VMAX CXO 天粒度日值归档 | `vmax_cxo_daily_sync` | `15 * * * *` | v | `services/cxo/vmax_cxo_daily_cache.py → run_vmax_cxo_daily_sync` |
| VMAX 多报表指标采集 | `vmax_multi_data_sync` | `45 * * * *` | v | `services/vmax_multi_data/vmax_multi_data_service.py → run_vmax_multi_data_sync` |
| SOC 多维趋势同步 | `soc_trend_sync` | `40 * * * *` | v | `services/soc_trend/soc_trend_sync.py → run_soc_trend_sync` |
| OLIB SOC 看板 KPI 增量 | `olib_soc_kpi_daily_sync` | `20 6 * * *` | m | `services/olib_soc_report/olib_soc_report_service.py → run_olib_soc_kpi_sync` |
| OLIB SOC VMAX 例行报表 | `olib_soc_vmax_report` | `30 7 1 * *` | m | `services/olib_soc_report/olib_soc_report_service.py → run_olib_soc_report` |
| 客户业务 KPI 同步 | `ume_in_kpi_sync` | `45 5 * * *` | n | `services/ume_in/ume_in_kpi_service.py → run_ume_in_kpi_sync` |
| 客户业务 KPI + OSG 周报邮件 | `ume_in_osg_report` | `30 6 * * *` | n | `services/ume_in/osg_report_task.py → run_ume_in_osg_report（内部依次调 ume_in_kpi_service + t_osg_build.py）` |
| SP Online 工单同步 | `sp_online_sync` | `35 */6 * * *` | n | `services/sp/sp_online_sync.py → run_sp_online_sync` |
| SP 物料主数据同步 | `sp_material_sync` | `55 4 * * *` | n | `services/sp/sp_material_sync.py → run_sp_material_sync` |
| SP 在线未关闭单报表生成 | `sp_online_report_generate` | `0 6 * * *` | m | `services/email/kpi_email_report.py → run_sp_online_report_generate` |
| SP 在线未关闭单报表发送 | `sp_online_report_send` | `35 6 * * *` | m | `services/email/kpi_email_report.py → run_sp_online_report` |
| eFlow 告警规则收集 | `eflow_alarm_rules_collect` | `59 23 */3 * *` | n | `services/eflow_rules/eflow_Alarm_Rule_Collector.py → run_eflow_alarm_rules` |
| eFlow 推单规则收集 | `eflow_push_rules_collect` | `59 23 */3 * *` | n | `services/eflow_rules/eflow_Push_Rule_Collector.py → run_eflow_push_rules` |
| eFlow 推单规则检查 | `eflow_push_rules_check` | `10 5 * * 2` | n | `services/eflow_rules/eflow_push_rules_check_task.py → run_eflow_push_rules_check` |
| WhatsApp 知识库同步（推单规则） | `whatsapp_kb_sync_push_rules` | `4 0 */3 * *` | n | `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_push_rules → whatsapp-kb-bot/scripts/sync-kb.mjs` |
| WhatsApp 知识库同步（告警规则） | `whatsapp_kb_sync_alarm_rules` | `4 0 */3 * *` | n | `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_alarm_rules → whatsapp-kb-bot/scripts/sync-kb.mjs` |
| WhatsApp 知识库同步（TT 级别规则） | `whatsapp_kb_sync_tt_rules` | `35 4 * * *` | n | `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_tt_rules → whatsapp-kb-bot/scripts/sync-kb.mjs` |
| 日志文件清理 | `log_cleanup` | `17 3 * * *` | m | `services/cleanup/log_cleanup.py → run_log_cleanup` |
| 临时产物清理 | `tmp_cleanup` | `47 3 * * *` | m | `services/cleanup/tmp_cleanup.py → run_tmp_cleanup` |
| PG 大表保留期清理 | `pg_retention_cleanup` | `52 3 * * *` | m | `services/cleanup/pg_retention.py → run_pg_retention_cleanup` |
| TTs and MTTR 报表生成 | `tt_mttr_report_generate` | `20 7 * * *` | m | `services/tt/tt_mttr_report.py → run_tt_mttr_report` |
| RAN 用户身份清单（VoLTE/N78） | `gp_ran_user_sync` | `20 13 * * *` | g | `services/gp_ran/gp_ran_sync.py → run_gp_ran_user_sync` |
| IPT 站点电源采集 | `ipt_power_collect` | `*/5 * * * *` | m | `services/ipt_data/ipt_power_collector.py → run_ipt_power_collect` |
| RAN 网元管理表同步 | `ran_element_management_sync` | `0 23 * * *` | u | `services/RANElementManagement/ran_element_management_service.py → run_ran_element_management_sync` |
| RAN KPI 15分钟同步 | `ran_kpi_15mins_sync` | `6,21,36,51 * * * *` | u | `services/ran_kpi_assurance/ran_kpi_15mins_service.py → run_ran_kpi_15mins_sync` |
| RNC KPI 小时同步 | `rnc_kpi_hourly_sync` | `27 * * * *` | u | `services/ran_kpi_assurance/RNC_KPI_15mins_service.py → run_rnc_kpi_hourly_sync` |
| NGI 工参与覆盖数据同步 | `ngi_param_coverage_sync` | `0 2 * * sun` | u | `services/ngi_data/ngi_sync_service.py → run_ngi_param_coverage_sync` |
| 综合评估（200 米）图层生成 | `ngi_composite_build` | `0 4 * * sun` | u | `services/ngi_data/ngi_composite.py → run_ngi_composite` |
| MW/IPRAN/DWDM 链路日利用率与流量日报 | `transmission_link_daily_email` | `0 8 * * *` | m | `services/transmission_link_report/task.py → run_transmission_link_daily_email` |

每个任务的工作流与维护要点：

#### eFlow 数据同步（`eflow_sync`）

- 默认 cron: `22 * * * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow/sync_from_eflow_api.py → sync_from_eflow_api(mode="delta")`

**功能**: 从 ZTE eFlow API 增量同步 TT/WO/CR/PM/Site/Person 六类数据

**工作流与数据流**:

1. 每小时 :22 调 eFlow API 增量拉取 TT/WO/CR/PM/Site/Person
1. 清洗后写主库动态 eFlow 表（运行时按上游字段建表，不进 Alembic）
1. 为 TT&WO / 告警 / GIS / eFlow 知识库等页面供数

**维护要点**:

- 增量只拉新变更且**从不删除**（3 天窗口天然不完整，删了就是事故）；发现漏数据靠次日 eflow_sync_full 全量兜底，**删除 eFlow 已删的单也由该任务做对账**
- 凭据分组 eflow；会话被踢会连续 failed，由 auto_retry_failed 自动重试

#### eFlow 每日全量同步（`eflow_sync_full`）

- 默认 cron: `0 1 * * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow/sync_from_eflow_api.py → sync_from_eflow_api(mode="full")`

**功能**: eFlow 全量兜底：拉全量窗口（默认自 2026-01-01），补齐增量遗漏、**删除 eFlow 已删除的单**并刷新报告。大窗口下 TT/WO 分段拉取，避免单次大导出失败；TT/WO 缺失即判任务失败

**工作流与数据流**:

1. 每天 01:00 按全量窗口拉取全部记录
1. 窗口跨度大时 TT/WO **分段拉取**（默认 30 天/段）后合并去重，避免单次大导出超过 120s 轮询窗口而 500 失败
1. 与增量写同一批主库表，去重覆盖
1. **对账删除**：比对上游权威单号集合，删掉 eFlow 已删除、本地仍残留的 TT/WO/CR
1. 完成后刷新相关报告产物

**维护要点**:

- 白天发现 eFlow 缺数的首要修复手段，可在任务管理页手动执行一次
- 全量窗口起点可配置，调整时注意拉取时长；段长由 EFLOW_FULL_SEGMENT_DAYS 控制（默认 30 天）
- 2026-10-09 修复：此前 TT/WO 全量导出连续多日 500 失败，而任务仍报 success=True（缺失键被静默 continue）。现 TT/WO 缺失即写 errors → success=False
- 2026-11-16 新增对账删除：此前只 upsert 从不删除，eFlow 删掉的单永久残留（实测本地多出 TT 11 行 / WO 54 行）。**权威源走 base/list 直查而非全量导出** —— 实测导出比直查少约 43/27 行正常单，用导出会误删。四道闸门（只在 full 模式做 / 权威集合必须扫全 / 空集合跳过该表 / 超阈值跳过该表）见 03-data-layer.md；EFLOW_RECONCILE_DELETE=0 可零改码关闭

#### Site PM Snag 同步（`pm_site_snag_sync`）

- 默认 cron: `*/10 * * * *`　|　worker 组: **n**
- 工作流脚本: `backend/services/pm/pm_snag_sync.py → run_pm_site_snag_sync`

**功能**: 把 eFlow Punchlist 的 Site PM Snag 增量同步到本机 pm_site_snags 表，供 Site PM Snag Tracker 列表、搜索、筛选与全量导出直接读取；首次和每 24 小时全量对账

**工作流与数据流**:

1. 每 10 分钟按 lastModifiedTime 水位向上游取变化工单（升序分页，最多本轮 5000 条）
1. 只对新增、修改时间或状态变化的工单读取明细，其余工单跳过；明细规范化为一张工单一行后按 woId upsert
1. 首次运行或距上次全量满 24 小时：扫描全部受关注状态的 Punchlist，删除本地已不在列表的工单，并校验修改时间变化项
1. 单条明细失败保留旧行：增量把水位回退到失败项之前下次重试；全量水位不低于既有水位、不推进 last_full_at，下一轮继续全量重试并保留失败告警。全量列表超过 50000 条或异常为空（本地非空时）都失败回滚，不删除任何本地数据

**维护要点**:

- 明确禁止跳过 n 组的串行约束：本任务与 eflow_sync 共用 eFlow 会话，并发登录可能互踢
- 页面搜索、列过滤、分页、序号与全量导出都读本机表；照片字节仍按需从 eFlow 代取
- 本地表只有已脱敏的规范化字段，附件 JSON 的 _ftp_path 仅后端内部使用，API 输出前剥离
- 迁移 0017_pm_site_snags 新建 pm_site_snags 与单行 pm_site_snag_sync_state；回滚时先停任务再 downgrade

#### RAN UME 日报（`ran_ume_daily`）

- 默认 cron: `0 2 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran/ran_ume_service.py → run_ran_ume_full_task`

**功能**: RAN UME PM 数据获取 + Daily Availability KPI 报表生成 + FTP 上传

**工作流与数据流**:

1. RSA 加密登录 RAN UME 网管查询 PM 数据
1. 生成 Daily Availability KPI 报表
1. 报表经 FTP 上传远程主机，供后续邮件/看板使用

**维护要点**:

- 凭据分组 zte_ume；u 组内串行，前序任务卡住会顺延
- 查询模板与回溯天数在 services/ran_ume_config.json

#### RAN 资产台账按设备邮件（`ran_inventory_device_email`）

- 默认 cron: `30 4 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran_inventory/ran_inventory_device_mail.py → run_ran_inventory_device_email`

**功能**: 导出「资产台账明细（按设备）」Excel + 只到 RRU 列的截图，经 OWA 账户发送

**工作流与数据流**:

1. 从 RAN UME 取台账后固定只筛 Online 网元（与页面 ?page=ran_inventory 同源；页面的状态筛选可切 Online / Disconnect，邮件不随它变）
1. 生成 Excel 与只到 RRU 列的 PNG（同页面导出 RAN_Asset_By_Device 的列，含「状态」列；固定 Online）
1. 经 OWA 发送到 Settings → 邮件收件人 → RAN 资产台账按设备邮件

**维护要点**:

- 排在 04:30，资产表 04:00 刷新之后；u 组内串行
- 截图只取第一页 20 行，完整数据在 Excel 附件
- 收件人未保存时默认 dong.xinmin@zte.com.cn

#### Site Outage 截图（`site_outage_screenshot`）

- 默认 cron: `0 1 * * *`　|　worker 组: **m**
- 工作流脚本: `services/site/site_outage_service.py → run_site_outage_screenshot`

**功能**: 对告警管理看板（Site Outage Monitor）的 ERA/Regular/ALL 三个视图自动截图

**工作流与数据流**:

1. Playwright 打开告警管理看板页面
1. 分别对 ERA / Regular / ALL 视图截图落盘
1. 产出供 03:00 的 whatsapp_send 发送

**维护要点**:

- 截图对象是 iframe 页 alarm-management.html——改该页 DOM 前先确认截图选择器仍找得到
- 与 whatsapp_send 同在 m 组，靠 cron 时间顺序（01:00 → 03:00）保证先后

#### WhatsApp 消息发送（`whatsapp_send`）

- 默认 cron: `0 3 * * *`　|　worker 组: **m**
- 工作流脚本: `services/whatsapp/whatsapp_service.py → run_whatsapp_send`

**功能**: 发送 Site Outage 截图和文件到 WhatsApp 群组（Playwright 自动化）

**工作流与数据流**:

1. 读取 01:00 site_outage_screenshot 产出的截图
1. Playwright 操作 WhatsApp Web 发送到群组

**维护要点**:

- 依赖截图任务先成功；WhatsApp Web 登录态失效时需人工重新扫码

#### WhatsApp 消息发送（Baileys）（`whatsapp_send_baileys`）

- 默认 cron: `0 4 * * *`　|　worker 组: **m**
- 工作流脚本: `services/whatsapp/whatsapp_send_baileys_service.py → run_whatsapp_send_baileys`

**功能**: 第三种 WhatsApp 发图通道：走 Baileys 协议直发（不依赖浏览器/Playwright），与 Playwright/扩展版并存；默认禁用，必须在「任务管理」页手动启用（Baileys 违反 WhatsApp ToS，启用前须走人工审批）

**工作流与数据流**:

1. 本任务扫 SITE_OUTAGE_DIR（与 whatsapp_send 共享同一份图片目录与 GROUPS 配置）并把 items（含磁盘绝对路径）写进作业文件 data/whatsapp_send_baileys_job.json
1. whatsapp-kb-bot/src/notify.js 进程的轮询器认领（claim 即置 running + 原子写回），按 (群 × 文件) 调 sock.sendMessage({ image|document, ... })
1. 服务端回执（res.key.id）确认送达才计入 sent；单条失败不重试到群（避免重复），由 my_app 的 auto_retry_failed 决定
1. notify.js 回写 result 到作业文件；本任务轮询到 done/failed 后返回（task_runner 据此记任务历史）

**维护要点**:

- 默认 enabled=False——新部署不会自动跑，必须先确认 whatsapp-kb-bot notify 进程在跑、auth-notify/ 凭据有效，再在「任务管理」页手动启用
- 已被主开关豁免（MASTER_SWITCH_EXEMPT_IDS），批量切换不参与
- 与 whatsapp_send（Playwright 0 3 * * *）默认并存而非互斥；时间错开 1 小时避免同时投递双份图
- 回执是服务端 message id（不是猜的），与扩展通道的「数 DOM 气泡」判据不同；这是治本 2026-09-15 SP Details Report 1.5MB 静默漏发事故的根因
- 群发限频由 whatsapp-kb-bot/config.json 的 notify.fileSend 控制（默认 6 图 + 1 文档 / 作业）

#### eFlow P1 告警 WhatsApp 推送（`tt_alarm_whatsapp_alert`）

- 默认 cron: `2-59/5 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/tt/tt_alarm_whatsapp_service.py → run_tt_alarm_whatsapp_alert`

**功能**: 触发制推送：每 5 分钟（相位 2-59/5，与上游同步错开 2 分钟）扫 realtime_alarm 实时告警表，发现「带 TT + 触发窗口内 + 告警码白名单」的 P1 告警后实时回 eFlow 查单，首推后按双档重报（无更新满 10 分钟催报、有更新满 30 分钟才报，均带 REMINDER 横幅），告警清除即止损。发送状态（是否已发/发了几次）落 eflow_tt_whatsapp_alert_log

**工作流与数据流**:

1. 扫 realtime_alarm（由 eflow_active_alarm 同步，注册表默认与生产配置均为 */1）：tt_id 非空、alarmraisedtime 在触发窗口内、告警码过白名单，按 tt_id 去重
1. 对触发单实时回 eFlow 查单（fetch_tt_live_batch，一次分页遍历），拿最新 ticket_severity / last_modified_time / alarm_clear_time；实时查不到回退本地 eflow_tt 镜像
1. 级别命中才推：首推发精简分析（分析引擎 --brief），重报双档——自上次发送后工单无更新满 10 分钟催报、有更新满 30 分钟才报（均带 ⚠️ REMINDER #N 横幅），未满间隔只记跟踪字段不打扰群里
1. 消息经 Baileys 推送进程（whatsapp-kb-bot/src/notify.js）发出，服务端回执确认后才把该单 send_status 置 Y（send_count 记发送次数）

**维护要点**:

- 2026-10-05 机制切换：触发源由 eflow_tt 定时扫描改为 realtime_alarm 触发 + 实时查单，首推时延从 45~75 分钟压到分钟级；window_minutes 语义变为「触发窗口」
- 依赖 eflow_active_alarm 的同步周期：realtime_alarm 的 _sync_time 滞后超过「实际调度周期 × 1.5」（自适应，现 */1 下约 1.5 分钟）会在任务结果里告警（触发面静默变空的预防项）
- 99933 的排除在 Python 侧做——告警码 '99933' 与 '99933.0' 并存，写进 SQL 会漏；白名单留空 = 不过滤
- 从未确认送达的单按同一节流重试；一轮全部未确认会通过 warnings 走微信/邮件主动喊人（2026-10-01「群内静默」事故的治本项）
- 群组留空会回退测试群 test123 并在任务结果里显式告警（group_fallback=true），不会静默消失

#### MS SLA 完整同步（`ms_sla_full`）

- 默认 cron: `0 5 * * *`　|　worker 组: **n**
- 工作流脚本: `services/ms/ms_sla_service.py → run_full_sync`

**功能**: SLA 指标同步 + Contract KPIs 报表更新（项目自包含，无需外部文件）

**工作流与数据流**:

1. 每 6 小时按 nur_calc 实时口径重算 NUR/SLA/WO 指标
1. 写 data/ms_sla/ms_sla_dashboard.sqlite3
1. 供 MS SLA 看板与两份日报邮件使用

**维护要点**:

- 看板数字以本任务的实时计算为准（与历史快照文件可能不一致）
- 口径调整改 backend/services/nur_calc.py

#### DC server 告警 WhatsApp 推送（`ume_alarm_whatsapp_alert`）

- 默认 cron: `* * * * *`　|　worker 组: **m**
- 工作流脚本: `services/ume_alarm/ume_alarm_whatsapp_service.py → run_ume_alarm_whatsapp`

**功能**: 每分钟直连 ZTE UME 网管（10.121.8.2）拉当前告警，命中精确「告警码:级别」对（默认 89029:major、89006:major）才推送到指定群；未清除告警按配置间隔催报（带 REMINDER 横幅），曾推送过的告警从上游消失则补发「已恢复」；首轮只登记不发送（防存量刷群），状态落 ume_alarm 相关表

**工作流与数据流**:

1. 每分钟从 UME 拉取当前告警快照
1. 按「告警码:级别」精确配对过滤
1. 经 WhatsApp 推送；未清除的按间隔催报，消失的补发恢复通知

**维护要点**:

- 首轮只登记不发送，避免把存量告警一次性刷进群
- 与 eflow 系列的 tt_alarm_whatsapp_alert 是两条独立通道（不同上游、不同告警码体系）

#### FMM 站点监控 WhatsApp（`fmm_site_monitor`）

- 默认 cron: `17 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/fmm_site_monitor.py → run_fmm_site_monitor`

**功能**: 每小时登录 FMM UME，拉当前告警（列表为空就写「没有告警」）和登记网元最近 24 小时的 15 分钟 CSFB 指标。E-UTRAN FDD Cell Name 末尾的连续数字是扇区号（S10 与 S0 分开），同一扇区的小区画在一张图里，发到 WhatsApp 群 FMM Site Monitor

**工作流与数据流**:

1. 登录 FMM UME（凭据分组 fmm_ume）
1. 查当前告警表；0 条即没有告警
1. 查该网元 15 分钟 CSFB 历史
1. 按扇区出图并发送

**维护要点**:

- 口令只在凭据分组 fmm_ume，不要写进代码
- 改网元或群名用环境变量 FMM_UME_ME_ID / FMM_WA_GROUP
- worker m 组重启后每小时第 17 分才会自动跑

#### Fiber Break 告警自动派单（`eflow_fiber_assign`）

- 默认 cron: `3-59/5 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/eflow_fiber/fiber_assign_service.py → run_fiber_assign`

**功能**: 查 eFlow 实时告警，命中告警码白名单（默认 4758 Fiber Break，页面可配）、存续时长满 15 分钟（派单等待时长，页面可配）、在触发窗口内、且同站点同时间窗口无 99933 告警时，把 ME 名解析成站点 ID+站点名后派单到指定用户组；派单后回查 ttid 确认真建出（内置重试）才通报到 WhatsApp 群。默认演练模式

**工作流与数据流**:

1. 查 eFlow 实时告警（未清除）
1. 按告警码 + 存续满 15 分钟（派单等待时长）+ 触发窗口 + 同站点无 99933 过滤（站名对不上则按「无关联」继续派单）
1. 跳过上游已有 TT（ttid 非空）与已派过的告警
1. ME 名解析成站点名 → cmdb 查数字站点 ID（精确 → 归一化 → 等长元音近似）
1. 调派单接口建 TT → 回查 ttid 确认 → WhatsApp 通报

**维护要点**:

- 派单等待时长 15 分钟：告警升起后要先存在满 15 分钟才派单并发 WhatsApp（业务口径「告警发生到选择超过 15 分钟才派」）——不是一升起就派，留这段时间让短时闪断自然清除；配 0 可恢复立即派单
- 默认 dry_run 演练（只匹配记录不真派单），核对无误后到「任务配置」关掉
- 关联 99933 无法判定时（fiber 只有 ME 推导站名、与 cmdb 写法不同，如 luogan/luogon）按「没有关联」继续派单并记 correlation_undetermined 留痕——不能因为站名匹配不到就长期漏派
- 站点解析失败（cmdb 无此站点，如实测 Tokadeh）时自动派不了：记 N 并在群里发一条「需人工在 eFlow 处理」通报，同一告警 6 小时内只发一次（notified_recently 按时效抑制；alarm_key 被复用时跨天的新告警仍会通报），不静默漏派
- 站点解析失败是 cmdb 缺档（ME/站名在 cmdb 里找不到站点），不是任务错误（2026-11-17）：本轮失败全是这一类、且 cmdb 索引本身拉到了时，结果记 pending_cmdb（success=true，提示文案留在 message），执行历史显示橙色「待补 cmdb」提示而不是红色 Error；补齐 cmdb 站点/ME 命名后下一轮自动派单。cmdb 索引为空（没拉到）或混有建单失败时仍判 failed
- 上游未建单（2026-11-25）：派单接口回 success 但回查 ttid 仍为空（含 eFlow 侧 ttstatus 异常导致的不建单）—— 这是 eFlow 上游侧派单问题，跟本任务脚本无关；本轮失败全是这一类时结果记 upstream_no_tt（success=true，不写 error），执行历史显示橙色「上游未建单」提示而不是红色 Error，同时在 WhatsApp 群按条通报一次「请人工在 eFlow 建单」（同一告警 6 小时内只通报一次），下一轮自动重试；接口真报错（HTTP 5xx / 超时 / ok=false）或与真失败混在同一轮时仍判 failed
- Fiber 派单必须带数字站点 ID + 站点名，只传 ME 名接口回 success 却不建 TT（实测教训）
- Fiber 派单时灵时不灵，故内置重试，且以回查到 ttid 才判成功（不信接口的 status:true）
- 告警上游已有 ttid 时直接跳过：eFlow 自己的派单规则会先建 TT，不跳过就会重复建单（实测 Zardun 两条）
- 关联 99933 的站点比对按「数字站号 + 站点名」多键取交集（4758 与 99933 的 site/mename 形态不同，单键比对会漏判）
- 站点名近似匹配只接受「等长且仅元音互换」（如 luogan→luogon）：扫生产 cmdb 830 站，通用 0.9 相似度会把 Garplay/Gbarplay、Butuo/Buutuo、Sanniquillie 5/1 这些不同站点判成同一个；另拒绝分期站点(X/X2)与歧义候选。命中会写 warnings 并在通报里附提示，需人工核对
- eFlow 侧 ttstatus 非 0 不再阻断派单（2026-10-27 业务要求：不能被 ME 未绑定站点挡住）：照派，但只用最小预算（1 次尝试 × 2 次回查）；派不出时记 N 并在群里通报一次「需人工在 eFlow 处理」，ME 绑定修好后下一轮自动派单成功
- 同一次光纤中断只派一个 TT（2026-10-27 需求）：一条光缆断掉会让链路上多个站点同时告警（实测 14:21 一次故障 9 秒内 5 条告警、建出 5 个重复单）；升起时间落在合并窗口（group_window_minutes，默认 10 分钟）内的告警合并成一个 TT，以组内最早的那条为组长建单，其余登记同一个单号，通报正文列出本单实际涵盖的站点；配 0 = 关闭合并（回滚开关）。判据用时间窗而非拓扑，是因为现有数据判不出同一条光纤：probeid 全库同一个 UUID、impact_site_list/link_path 全空、flm_database.fdn 被 96 个站点共用（太粗）、victim_topology 里 R.I.A 与 Tower Hill 互不包含且各是独立网关、eFlow relatedAlarms 返回 0 条
- 状态落 eflow_fiber_assign_log：Y=已派成功/上游已有 TT，D=演练（关掉演练会重新处理），N=失败下轮重试
- TT 标题由 eFlow 自动生成，格式 `<site>.[<站点名>]<告警名>`，接口不接受自定义标题
- 通报正文一律英文（2026-10-27 要求）：字段标签、警示语、失败原因全英文；中文只留在状态表 last_error、结果 warnings 与日志里，因为群是一线英文环境

#### 5G 站点告警自动派单（`eflow_5g_assign`）

- 默认 cron: `8-59/5 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/eflow_5g/g5_assign_service.py → run_5g_assign`

**功能**: 查 eFlow 实时告警，命中告警码白名单（支持多个，默认 200201001 DU cell out-of-service / 200201018 Super cell CP out-of-service / 200201041 gNodeB DU out-of-service / 200201043 NSA unavailable / 200201060 Super MIMO cell CP out-of-service，页面可配）、存续时长满 15 分钟（派单等待时长）、在触发窗口内、且同站点同时间窗口无 99933 告警时，派单到指定用户组；同一 gNB 的多个小区同时退服时合并成一个 TT，通报列出涵盖的小区；派单后回查 ttid 确认真建出才通报到 WhatsApp 群。默认演练模式

**工作流与数据流**:

1. 服务端按码过滤拉 eFlow 实时告警（实测 21 条 / 0.03s，全量是 6752 条 / 4.45s）
1. 定期全量审计对账：发现告警码被 restype 配漏（会静默永不触发）立即告警
1. 按告警码 + 存续满 15 分钟（派单等待时长）+ 触发窗口 + 同站点无 99933 过滤
1. 跳过上游已有 TT（ttid 非空）与已派过的告警
1. 按「同站点 + 时间窗」合并一站多小区告警（cell 50/51/52）
1. 调派单接口建 TT → 回查 ttid 确认 → WhatsApp 通报（正文列出涵盖的小区）

**维护要点**:

- 告警码支持多个（需求明确要求），页面改逗号分隔即可；留空回退 5 个默认退服码
- 派单等待时长 15 分钟：告警升起后要先存在满 15 分钟才派单并发 WhatsApp（需求口径「5G 站点告警发生 15 分钟条件满足后派单和推送」）——不是一升起就派，留这段时间让短时抖动自然清除；配 0 可恢复立即派单
- 默认 dry_run 演练：只匹配 + 记录 + **渲染将发的通报正文**（结果里的 dry_run_preview，不投递），核对文案与 Cells 行无误后到「任务配置」关掉
- 一站多小区去重：同一 gNB 的多个小区退服各产生一条告警，不合并就是一堆重复单；按「同站点 + 时间窗」合并成一个 TT，通报正文列出涵盖的小区
- 只合并同站点告警，不同站点即使同时退服也各派一单（那是两个故障，合并后现场要跑两个站）
- 5G 的 site 字段本身就是数字站点 ID、sitename 已是站点名（实测 4162/Liscr），不需要像 Fiber 那样从 ME 名解析 cmdb
- 服务端按码过滤必须带 restype（只给 alarmcode 返回 HTTP 499），且通配 restype 不被支持（zte.ran.* 返回 0 条）→ 只能穷举具体值；默认已配 12 个常见 RAN restype
- 全量审计是防「静默失效」的关键：restype 配漏会让某个告警码永远拉不到且无任何报错，审计发现后直接写 warnings 报出（实测混入无实例的码不会让查询失败，HTTP 200）
- 关联 99933 无法判定时按「无关联」继续派单并记 correlation_undetermined 留痕——不能因为站点信息对不上就长期漏派
- 站点解析失败时记 N 并在群里发一条「需人工在 eFlow 处理」通报，同一条只发一次（send_status 抑制），不静默漏派
- eFlow 侧 ttstatus 非 0 不阻断派单：照派但只用最小预算，失败后通报人工去 eFlow 修站点绑定
- eFlow 派单时灵时不灵，故内置重试，且以回查到 ttid 才判成功（不信接口的 status:true）
- 告警上游已有 ttid 时直接跳过：eFlow 自己的派单规则会先建 TT，不跳过就会重复建单

#### CMDB 站点同步比对（`eflow_site_update`）

- 默认 cron: `0 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/eflow/eflow_site_update_task.py → run_eflow_site_update`

**功能**: 比对 CMDB 主数据（my_app/db 下最新的 ZTE OLR MS Master Site Database）与 eflow 基线、PG master_site_db 基线，生成带 A/M/D 标记与着色的差异文件（eflow_site_update.xlsx / master_site_db .xlsx / 导入副本 / 同步报告）。只生成文件供人工审查，不写入 eflow 与 PostgreSQL

**工作流与数据流**:

1. 扫描 my_app/db 下最新的 CMDB 主数据源
1. 与 eflow 基线、PG master_site_db 基线逐字段比对
1. 生成带 A/M/D 标记与着色的差异文件（eflow_site_update.xlsx / master_site_db .xlsx / 导入副本 / 同步报告）
1. 供 Email Reports →「站点同步」页签下载与人工审查

**维护要点**:

- 只生成待审查文件，绝不写库：服务层显式传 --pg none --cmdb none，审查通过后由人工导入
- 每日 07:00 兜底跑一次；关掉自动调度不影响页面按钮（任务 enabled 为 True 时手动触发仍可用）
- 也可由「任务管理」页手动触发一次

#### eFlow 实时告警同步（`eflow_active_alarm`）

- 默认 cron: `*/1 * * * *`　|　worker 组: **x**
- 工作流脚本: `services/eflow/eflow_api_client.py → fetch_and_save_active_alarm`

**功能**: 从 eFlow FM Active 接口获取实时告警，保存 CSV + SQLite（每分钟）

**工作流与数据流**:

1. 每分钟拉 FM Active 活跃告警（注册表默认与生产配置均为 */1）
1. 双写 app.db 的 realtime_alarm 与 eflow.sqlite3 副本（副本仅供报表）
1. 供实时告警看板 / 实时告警地图 / 告警管理看板使用，同时是 P1 告警 WhatsApp 推送的触发源

**维护要点**:

- 页面只读 app.db；「实时」粒度 = 实际调度周期（现为 1 分钟），并非秒级推送
- 改调度请在「任务配置」页操作（写 task_schedule_config 表，该行优先于注册表默认值）
- 本任务 2026-10-15 从 n 组拆到 x 组单独一组：原先与 eflow_sync 共用一条串行道，改 cron 也会被长任务挡住（实测最差排队 854s）
- ⚠️ 每分钟跑的可行性依赖会话复用（ensure_login 命中进程内/磁盘缓存而不再登录），若改动会话逻辑需重新评估频率
- 告警字段映射在 services/eflow_alarm_config.json

#### eFlow 历史告警同步（`eflow_history_alarm`）

- 默认 cron: `0 */3 * * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow/eflow_api_client.py → fetch_and_save_history_alarm`

**功能**: 从 eFlow FM History 接口获取近 7 天历史告警，过滤 TT ID，保存 CSV + SQLite

**工作流与数据流**:

1. 每 3 小时拉近 7 天 FM History 告警
1. 过滤出关联 TT 的记录后入库 history_alarm

**维护要点**:

- 7 天窗口固定；更早的历史需查主库保留数据

#### eFlow TT 规则收集与匹配检查（`eflow_tt_rules_check`）

- 默认 cron: `20 4 * * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow_rules/eflow_tt_rules_check_task.py → run_eflow_tt_rules_check`

**功能**: 每天 04:20 从 eFlow 拉取激活的 TT Update Severity Rule，对最新 1000 条 eflow_tt 记录做规则匹配与级别矫正

**工作流与数据流**:

1. 拉取最新规则生成 eflow_TT_rules.xlsx（正式规则表）
1. 对最新 1000 条 eflow_tt 记录做规则匹配与级别矫正
1. 规则/矫正表/报告落盘，供任务报告文件页下载

**维护要点**:

- 正式规则表是 backend/services/eflow_rules/eflow_TT_rules.xlsx——根目录同名文件只是副本，改它不生效
- 「任务报告文件」页的 eFlow 规则页签可「立即执行」手动触发一次

#### RAN Main KPI 同步（`main_kpi_sync`）

- 默认 cron: `0 4 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran/ran_ume_main_kpi.py → run_main_kpi_sync`

**功能**: RAN UME Main KPI 历史指标同步（2G/3G/4G × Cells/Sites/Group/NW），导出 Excel 并增量更新 SQLite + FTP 上传

**工作流与数据流**:

1. 登录 RAN UME 按 2G/3G/4G 模板查询 Main KPI 历史
1. 导出 Excel、增量更新 SQLite、FTP 上传远程主机

**维护要点**:

- 查询模板与回溯天数在 services/main_kpi_config.json（days_back）
- u 组串行，04:00 执行，前面任务（02:00 日报）卡住会顺延

#### RAN 小区可用性 1-Day 同步（`cell_availability_sync`）

- 默认 cron: `30 4 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran/ran_cell_availability_sync.py → run_cell_availability_sync`

**功能**: RAN UME 小区可用性天粒度 KPI 同步（FDD/UMTS/GSM/TDD 4 模板），写 ran_kpi_avalability_1day.sqlite3 + FTP 上传

**工作流与数据流**:

1. 按 FDD/UMTS/GSM/TDD 4 个模板查询小区可用性天粒度 KPI
1. 写 data/ran_kpi_avalability_1day.sqlite3
1. FTP 上传远程主机

**维护要点**:

- 库名 ran_kpi_avalability_1day.sqlite3 的 avalability 是历史拼写，多处按字符串引用，不要改名

#### RAN Cells KPI 同步（`cells_kpi_sync`）

- 默认 cron: `50 4 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran/ran_cells_kpi_sync.py → run_cells_kpi_sync`

**功能**: RAN UME 小区数据（2G/3G/4G）每日同步，聚合 Cells KPI（达标值 99.65%）物化写 ran_cells_kpi.sqlite3，只保留当月

**工作流与数据流**:

1. 复用小区可用性同步的 UME 获取方法拉取 GSM/UMTS/FDD 小区数据
1. 按小区逐条折算可用率并统计达标/未达标/无数据
1. 物化写 data/ran_cells_kpi.sqlite3（表 cells_kpi_daily，只保留当月）

**维护要点**:

- 口径与达标值定义在 services/ran/ran_cells_kpi_service.py 顶部；2G 用信道折算，3G/4G 用服务时长/86400
- 看板 RAN 小区 KPI 优先读物化库，缺失时回退实时聚合 ran_kpi_avalability_1day.sqlite3

#### RAN Network KPI 同步（`network_kpi_sync`）

- 默认 cron: `0 5 * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran/ran_ume_network_kpi.py → run_network_kpi_sync`

**功能**: RAN UME Network KPI（Zeenshan）历史指标同步（2G/3G/4G × Group/NW），导出 Excel 并导入 SQLite + FTP 上传

**工作流与数据流**:

1. 登录 RAN UME（Zeenshan）按 Group/NW 维度查 Network KPI 历史
1. 导出 Excel、导入 SQLite、FTP 上传

**维护要点**:

- 查询模板在 services/network_kpi_config.json

#### 可用率核对宽表重建（`avail_recon_sync`）

- 默认 cron: `10 6 * * *`　|　worker 组: **u**
- 工作流脚本: `services/avail/avail_recon_sync.py → run_avail_recon_sync`

**功能**: 重建 avail_recon 可用率核对宽表（本机 PG native_db Site_Daily × 本机 Site 主数据 Region 近似聚合，不读远端库），写本机 data/avail_recon.sqlite3，供 Daily Availability KPI / Availability(TT) 看板

**工作流与数据流**:

1. 读本机 master_site_db 的站点主数据（Site_Name → Region）
1. 按 Region 把站点名单内联进 SQL，在本机 PG native_db 聚合 2G/3G/4G_Main_Kpi_Site_Daily 的 AVG(可用率)
1. 原子替换本机 data/avail_recon.sqlite3（表 availability_daily）

**维护要点**:

- 口径在 services/avail/avail_recon_sync.py 顶部：Cell_Availability=AVG(rate)，不是「达标站点占比」（v1 曾算错，值域 40~100%）
- 看板侧经 dashboard_service.DB_ALIASES 把 avail_recon.sqlite3 解析到本机库；新增派生库照此登记
- 本任务 2026-09-21 上线前，该表由已退役的 my-finebi 手工 ETL 维护，无人调度导致冻结在 2026-09-13、看板静默停更

#### BP Cells Report 更新（`bp_report_sync`）

- 默认 cron: `20 6 * * *`　|　worker 组: **u**
- 工作流脚本: `services/bp/bp_report_sync.py → run_bp_report_sync`

**功能**: 从 RAN_UME 读取 4G 小区级 PRB/吞吐/流量与小时级活跃用户数，按 umlaut 忙时口径重算 BP 劣化小区（日/周/月），更新本机 data/bp_report.sqlite3 并与 Excel 真值对账

**工作流与数据流**:

1. 按天从本机 PG native_db 读 4G_Main_Kpi_Cell_Daily 的 PRB 利用率 / DL IP 吞吐 / DL+UL 流量（2026-12-26 本地权威收口，不再读远端；逐日一条 SQL，撞 5 万行上限会显式报错）
1. 经独立小时粒度通道取 Average DL Active User Number 与同小时的 PRB/吞吐（该指标日粒度不可用），按「活跃用户最大的那个小时」聚合出当天三值
1. 关联 bp_cell_dict 补上 Cluster/Layer（RAN_UME 无此维度，字典来自 Excel 的 BP Cells List）
1. 按口径重算每小区每日 is_bp，并重算日/周/月汇总（周 4/7 天、月 3/4 个完整周）；周/月为纯 INSERT（只写新周期，不动 Excel 既存行），判定列另由 backfill_period_verdicts 填空
1. 与 Excel 的 bp_cells_excel 逐日对账，差异与口径说明一并写入 bp_sync_meta

**维护要点**:

- 口径唯一真相源在 services/bp/bp_caliber.py：日（忙时三值）、周 4/7、月 3/4
- ⚠️ Average DL Active User Number 只在**小时粒度**可用：日粒度下 UME 返回 HTTP 200 + 合法 queryid 但**静默丢弃该列**、无任何报错，故走 services/bp/bp_active_user.py 的独立通道（C373384373 + 1638004469342 + 1638004469332）。取不到时该日 is_bp=NULL（不可判定），**绝不当 0**
- ⚠️ UME 返回的数值是字符串且 PRB 带百分号（如 "2.46%"），必须去 % 再 /100；且 itemsposition 必须全为 0，写成 [0,1,2] 会返回 0001619999 拒绝查询
- ⚠️ PRB 利用率在源表里是**小数**（0~1，实测 max 0.9751），阈值是 0.80 不是 80；写成 80 会让条件永不成立且不报错
- ⚠️ 源表列名 "E-UTRAN\xa0FDD\xa0Cell Name" 里的分隔符是**不换行空格**；写成普通空格时 SQLite 不报错，而是把双引号标识符当字符串字面量返回，整列变成列名文本（bp_caliber.assert_columns_exist / assert_no_literal_fallback 就是为此加的守卫）
- Excel 的 BP Cells List 最后一天（2026-09-26）只有 53 行、远少于当日真值 486，属导出未完成；对账时不要把该日差异当实现缺陷
- ⚠️ 周/月重算**必须是纯 INSERT**（先查该周期是否已存在，存在就跳过）：曾经按整月聚合 + ON CONFLICT DO UPDATE，把 Excel 的 2026-W39/W40/2026-09 三行覆盖成 bp_cells=0；既存 Excel 行的指标真值一律不动，判定列为 NULL 时由 backfill_period_verdicts 单独填空
- ⚠️ 周/月判定需要的完整周数：week_days_in_month 实测 2026-09 只有 3 个完整周、而 MONTH_TOTAL_WEEKS=4，故该月 is_bp_month 恒为 NULL（口径与日历错配，非缺数据）；界面显示成因而非仅「不可判定」

#### CNN UME KPI 同步（`cnn_kpi_sync`）

- 默认 cron: `0 6 * * *`　|　worker 组: **n**
- 工作流脚本: `services/cnn/ccn_ume_kpi_service.py → run_cnn_kpi_sync`

**功能**: CNN UME 核心网 KPI 同步（xGW License/CPU/Voice/VLR/Data/3G/4G/Free Rating），API 写入 DB CNN

**工作流与数据流**:

1. 登录 CNN UME 查核心网 KPI（xGW License/CPU/Voice/VLR/Data/3G/4G/Free Rating）
1. 经 API 写入远程 DB CNN

**维护要点**:

- Free Rating 数据同时供 ccn_free_rating_chart_email 出图

#### CNN UME KPI 5分钟同步（`cnn_kpi_sync_5mins`）

- 默认 cron: `*/15 * * * *`　|　worker 组: **n**
- 工作流脚本: `services/cnn/cnn_ume_kpi_5mins_service.py → run_cnn_kpi_sync_5mins`

**功能**: 与「CNN UME KPI 同步」同源同账号，但取细粒度（5 个模板 5 分钟、3 个模板 15 分钟）、查询窗口默认增量（最近 120 分钟，上一轮失败自动回退全窗口补缺口），API 写入 DB CNN 的 5mins_* 新表，供「CN KPI 5分钟」看板做 Day0/Day1/Day7 叠画；日/月粒度表不受影响

**工作流与数据流**:

1. 登录 CNN UME（与 cnn_kpi_sync 共用会话缓存）
1. 按 8 个模板并发查询 5 分钟粒度数据（增量窗口：最近 120 分钟）
1. 写入 db_ps_cs_cn 的 5mins_<原表名> 表（upsert）

**维护要点**:

- ⚠ 混合粒度：Voice/VLR/Data/4G FDD/Free Rating 用 5 分钟档（gr=300）；xGW License、xGW CPU、3G FDD 的原模板没有 5 分钟档，改走上游 2026-10-19 补建的 15 分钟档模板（gr=900，见 FIFTEEN_MIN_TEMPLATES）
- ⚠ 本任务保留「0 行 → 跳过该表且不计失败」的兜底（原 cnn_kpi_sync 的逻辑是 0 行即报错，本任务刻意不同），上游再调整档位时不会让任务每 15 分钟失败一次
- ⚠ 全窗口时代实测单轮约 105 秒（Free Rating 一天就有 1.4 万行）；2026-11-15 起窗口默认增量（最近 120 分钟），每轮写入降到百行级 —— 这同时解掉了远端 SQLite 写锁卡 cn-kpi-5mins 页面读的问题（当天实测读被卡 120s+）
- 与 cnn_kpi_sync 同在 n 组串行，避免两个任务各自登录同一账号互踢
- 页面为本任务的唯一消费方：?page=cn_kpi_5mins（services/cn/cn_kpi_5mins_service.py 读 5mins_* 表）

#### CN 小时KPI同步（`cn_hourly_kpi_sync`）

- 默认 cron: `5 * * * *`　|　worker 组: **n**
- 工作流脚本: `services/cn_kpl/cn_hourly_kpi_service.py → run_cn_hourly_kpi_sync`

**功能**: 从 UME「KPI 模板管理」导出件 KPI Template.xlsx 解析 4 个模板（PS_xGW_Session_Capacity_OSS / PS_xGW_Throughput_Capacity_OSS / CS_MRFP96_Resource_Utilization_OSS / CS_MRFP96_Resource_Capacity_OSS），另按用户抓到的请求体补采 1 个不在 xlsx 里的模板（DNS_SUCCESS_RATIO_OSS_updated，templateid 1649220598196 / motid 4927），共 5 个；以小时粒度（gr=3600）查询并 API 写入 DB CNN 的 <模板名>_UME 五张表，供「CN 小时KPI」「CS CN KPI」与「PS CN KPI」看板按日期区间出图；Object Scope=ALL 覆盖全部网元，Utilization 与 Capacity 两族各自重复、各留一张做载体（用户 2026-11-18 定，Capacity 与 DNS 2026-11-20 补入）；2026-11-22 起由「每天 06:20」改为每小时 :05，5 个模板并行查/导出（单模板 95~180 秒，串行 9 分钟 → 并行约 3 分钟），15 分钟看板的小时源卡片滞后从 8~24 小时降到约 1~2 小时

**工作流与数据流**:

1. 解析 KPI Template.xlsx（缺文件时用内置兜底配置并告警）
1. 登录 CNN UME（与 cnn_kpi_sync 共用会话缓存）
1. 5 个模板并行查询小时粒度数据（每个 95~180 秒；默认 2 天增量窗口；首次回补 python -m ... --days 31，新增模板可加 --templates <模板名> 单跑）
1. 写入 db_ps_cs_cn 的 <模板名>_UME 表（upsert，主键 Begin Time+NE(+SERVICE)）

**维护要点**:

- ⚠ 导出 0 行视为空态跳过、不计失败（与 5 分钟任务同约定）
- 与 cnn_kpi_sync / cnn_kpi_sync_5mins 同在 n 组串行，避免共用 CNN UME 会话互踢
- 页面消费方：?page=cn_hourly_kpi（routers/cn_hourly_kpi.py + cn_kpl/cn_hourly_kpi_service.py 读取侧）；Capacity/DNS 表供 ?page=cs_cn_kpi / ?page=ps_cn_kpi
- 上游改模板后重新导出 xlsx 覆盖 cn_kpl/KPI Template.xlsx 即可，无需改代码

#### SP 备件数据同步（`sp_data_sync`）

- 默认 cron: `10 * * * *`　|　worker 组: **s**
- 工作流脚本: `services/sp/get_sp_table.py → run_sp_data_sync`

**功能**: 从 SFTP 拉取 5 份备件报表（Inbound/Outbound/Inventory/OC Rule/Transfer）写入 app.db，并镜像写入 FineBI WareHouseDashBoard inventory.db

**工作流与数据流**:

1. 登录备件 SFTP（凭据分组 sftp_sp / pict，路径 /home/pict/sp/...）
1. OC Rule 另走 SSH pict→su root（凭据 sftp_sp_root）读 /home/ubuntu/OCAuto/OCAutoOutput
1. 拉取 Inbound/Outbound/Inventory/OC Rule/Transfer 5 份报表
1. 清洗后写主库，供仓库看板与 SP 报表使用；写库前 Material Name 按 Material No. 取物料主数据 sp_material 的最新名（物料改名后看板不会出现新旧两种写法）
1. 全部落库后镜像写入 FineBI inventory.db（UNC 路径；普通表整表替换、Inventory 只追加新行）
1. 最后按保留期清理 Inventory 历史快照（app.db 与镜像库同口径，默认 180 天）

**维护要点**:

- 仓库看板 iframe 读的就是这批数据；报表缺失先看本任务是否成功
- 镜像失败会在任务消息提示但影响不到 app.db；路径/开关在 Settings → 任务配置（mirror_db_path / mirror_enabled）
- inventory_details 只追加不覆盖，靠保留期控制体积：Settings → 任务配置 inventory_retention_days（默认 180）。清理基准取表内最新 update_date，上游断流时不会清空整表
- 仓库看板「Inventory Quantity Trend」直接读取本表全部日期（无日期参数时返回全量），调小保留天数会直接缩短趋势图历史
- 2026-09-20 起由每天 07:00 改为每小时 :10：上游 SFTP 本就每小时 :00:03 导出一份，而 MsPortal 的 QC 面板 SPMS 卡读本任务写的 inband_details/outband_details，按天同步时那个数字最长滞后 24 小时。排 :10 是为了避开同组的 eflow_sync(:00) 与 sp_online_sync(:35)
- 单次耗时被末尾的 FineBI 镜像拖长（UNC inventory.db 偶发 database is locked，实测 1~9min）；队列有单飞保护，上一轮没跑完会跳过本轮触发，不会堆叠，但那一小时的数据就是旧的。若 QC 面板其它指标（TT/WO/CR/PMT）跟着一起变慢，先查本任务是否占住了 n 组 worker
- 2026-11-20：普通表改 /home/pict/sp；OCAuto 仍在 /home/ubuntu，需 sftp_sp_root

#### iPRAN UME KPI 同步（`ipran_kpi_sync`）

- 默认 cron: `0 * * * *`　|　worker 组: **u**
- 工作流脚本: `services/ipran/ipran_ume_kpi_service.py → run_ipran_kpi_sync`

**功能**: iPRAN UME M6000 路由器 KPI 同步（HQ M6K-FW 等），导出 Excel 并导入 SQLite + FTP 上传

**工作流与数据流**:

1. 登录 iPRAN UME 查 M6000 路由器 KPI
1. 导出 Excel、写 data/ipran_ume/ipran_ume_kpi.sqlite3、FTP 上传

**维护要点**:

- 产出同时供 ipran_m6k_chart_email（06:45）出图，邮件读到的是最近一轮已完成的小时同步；每小时全量拉取是本意（2026-11-06 与用户确认，代码默认值已按此对齐）

#### DWDM 光功率同步（`dwdm_optical_sync`）

- 默认 cron: `13,28,43,58 * * * *`　|　worker 组: **u**
- 工作流脚本: `services/ipran_topo/dwdm_power.py → run_dwdm_power_sync`

**功能**: 从 UME 当前性能查询（保存查询 DWDM-Power-KPI，gr=900）采集 ZXONE 9700 的端口收/发光功率；同 shelf slot±2 扩反向伙伴板卡、只留 OTS/OMS 线路端口，写入 DWDM_OPTICAL_me_15mins

**工作流与数据流**:

1. 登录 UME，读取保存查询 DWDM-Power-KPI 的定义
1. 同 shelf slot±2 扩伙伴板卡（92 个位置），当前性能查询返回约 441 行
1. 过滤 OTS/OMS 线路端口（约 85 行）按 EAV 写 DWDM_OPTICAL_me_15mins；反向方向由拓扑读端按同 shelf 伙伴板卡配对

**维护要点**:

- 与 ipran_kpi_sync 同组（u）串行，共用 ipran_ume 账号与会话；网管侧删除/改名保存查询会让本任务失败（0 行不静默当成功）
- 当前性能返回的是本 15 分钟区间进行中的平均值；带 (Incomplete) 的值按无数据处理，不当 -60 dBm
- 反向方向是读端推断的（明细标 inferred），不是 UME 拓扑链路；同一站点对有多条并行 span 时配对可能不唯一

#### Liberia 宕站 1小时报告邮件（`liberia_email_1h`）

- 默认 cron: `15 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/liberia_email_report.py → run_1h_report`

**功能**: 发送 Liberia Orange Site Down hourly Report（内嵌图 + Excel）到主送/抄送名单

**工作流与数据流**:

1. 每小时 :05 汇总最近 1 小时宕站数据
1. 生成内嵌图 + Excel 报表
1. 发送到主送/抄送名单（收件人在系统设置维护）

**维护要点**:

- EWS 不可用时漏发由 email_recovery（每 10 分钟）自动补发

#### Liberia 宕站 8小时报告邮件（`liberia_email_8h`）

- 默认 cron: `20 */8 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/liberia_email_report.py → run_8h_report`

**功能**: 发送 Liberia Orange Site Down 8 hours Report（内嵌图 + Excel）到主送/抄送名单

**工作流与数据流**:

1. 每 8 小时（00/08/16 时 :10）汇总窗口内宕站数据
1. 生成内嵌图 + Excel 报表并发送

**维护要点**:

- 与 1 小时版同一脚本不同入口；收件人名单改动后两种报表同时生效

#### MS Contract KPIs 日报邮件（`kpi_ms_contract`）

- 默认 cron: `30 5 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_ms_contract_kpi`

**功能**: 发送 MS Contract KPIs Achievements Daily Report（本地数据 + 远程名单）

**工作流与数据流**:

1. 读取 ms_sla_full（05:00）产出的本地 ms_sla 数据
1. 生成 Contract KPIs 日报
1. 发送到远程名单中的收件人

**维护要点**:

- 数据来自 ms_sla_full（05:00 同步，约 05:11 完成）；本任务 05:30 发送，用的是当天这一轮的数

#### MS WOs SLA 日报邮件（`kpi_ms_wo_sla`）

- 默认 cron: `35 5 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_ms_wo_sla`

**功能**: 发送 MS WOs SLA Achievements Daily Report（本地数据 + 远程名单）

**工作流与数据流**:

1. 读取本地 ms_sla 数据
1. 生成 WOs SLA 日报并发送到远程名单

**维护要点**:

- 与 kpi_ms_contract 同一脚本不同入口，只差 5 分钟错峰

#### SpareParts 备件报表邮件（`kpi_sp_spareparts`）

- 默认 cron: `45 9 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_spareparts`

**功能**: 发送 SpareParts 报表（本地 sp_email 数据 + 远程共享名单）

**工作流与数据流**:

1. 读取 sp_report_generate（05:15）生成到 data/sp_email 的报表
1. 发送 SpareParts 报表到远程共享名单

**维护要点**:

- 报表文件缺失说明 05:15 的生成任务失败，先修上游再重发本任务

#### Comsumables 耗材报表邮件（`kpi_sp_consumables`）

- 默认 cron: `50 9 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_consumables`

**功能**: 发送 Comsumables 报表（本地 sp_email 数据 + 远程共享名单）

**工作流与数据流**:

1. 读取 data/sp_email 下 sp_report_generate 产出的耗材报表
1. 发送到远程共享名单

**维护要点**:

- 任务名 Comsumables 是历史拼写（实为 Consumables），注册表按此引用，勿改

#### SP 备件报表生成（`sp_report_generate`）

- 默认 cron: `15 5 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_report_generate`

**功能**: 先从 eFlow 刷新物料主数据 sp_material，再从 SFTP 下载备件数据，生成 Comsumables & SpareParts Inbound&Outbound&Inventory 报表到本地 data/sp_email；明细与原始快照的 Material Name 一律按 Material No. 取主数据最新名

**工作流与数据流**:

1. Step 0：调 sp_material_sync 从 eFlow 拉全量物料主数据写 sp_material（失败只告警，沿用库里现有表）
1. 登录 SFTP 下载备件原始数据，并留一份未过滤的 *_source.xlsx 原始快照
1. 剔除名单 → 状态过滤 → Canceled/Terminated 过滤（Operation Result Status） → **Material Name 按主数据归一**（五份明细 + 五份快照，只改名不动行）
1. 生成 Comsumables & SpareParts Inbound&Outbound&Inventory 报表（含 Summary-Current 补库建议）
1. 落盘 data/sp_email 供 09:45/09:50 两个邮件任务与 07:05 明细邮件使用

**维护要点**:

- 是 3 个 SP 邮件任务的上游，失败会导致当天备件邮件整体缺报

#### SP 备件周报（上周一→上周日）（`sp_weekly_report`）

- 默认 cron: `0 7 * * mon`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_weekly_report`

**功能**: 每周一 07:00 生成上一个完整自然周（上周一 00:00 → 上周日 23:59）的 SP 周报 xlsx 并邮件发送；文件名与邮件主题都带周期日期

**工作流与数据流**:

1. 读取 data/sp_email/data 下已过滤的 inband / outband / inventory 明细（sp_report_generate 每天 05:15 产出）
1. 按周期窗口筛选：end = 最近一个已结束的周日，start = end-6 天 → 恒为「周一 00:00:00 ~ 周日 23:59:59」，周一跑即上周一~上周日；站点名与站点 ID 取工单（WO/TT/PMT）的 Related Ticket Title / Site Id
1. 生成 8 个 sheet：Summary / Inventory / Inbound&Outbound Summary / Daily report（7 个日期列按真实星期+日期动态生成）/ Top 10 Consumed Spares / Replenishment / Details / Warehouse-info
1. 落盘 data/sp_weekly/SP Weekly Report <start> to <end>.xlsx，并作为附件邮件发送

**维护要点**:

- day_of_week 一律写 mon / sun 这类名字，不要写数字：APScheduler 数字 0=周一、6=周日，与 Linux cron 相反
- 周期按自然周对齐：--week-end 必须是周日，否则直接报错；不要改成「昨天往前 7 天」，周二补跑会变成周二~周一
- 数量带单位显示（7PCS / 50Meter）但底层仍是数值；跨单位的格子是文本 4PCS+50Meter，那一格不能求和
- Replenishment 的安全库存/告警等级直接复用 gernarate_sp_report.build_replenishment，禁止另写一套口径
- 收件人在系统设置 → 邮件收件人 → sp_weekly_report 分组配置，默认回退 SP 共享名单

#### SP 备件明细报表邮件（`sp_email_details`）

- 默认 cron: `5 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_details_email`

**功能**: 把 data/sp_email/data 下 4 份备件明细（inventory/inband/outband/transfer）合并为一个 Excel（sheet: Inventory/Inbound/Outbound/Transfer）发送邮件，邮件发出后把同一份 Excel 作为文档发到 WhatsApp 群 WH&SP Management

**工作流与数据流**:

1. 合并 data/sp_email/data 下 4 份 *_details.xlsx（inventory/inband/outband/transfer）为一个工作簿，附件名与主题带时间戳
1. 邮件发送（默认收件人为固定地址，可在系统设置 → 邮件收件人覆盖）
1. 邮件之后把同一份合并 Excel 作为文档发到 WhatsApp 群 WH&SP Management（2026-09-14 新增）

**维护要点**:

- 2026-09-01 上线时曾漏分组导致 pending 卡死，后补入 m 组——新增任务务必登记 GROUP_TASK_MAP
- 本任务在 EMAIL_TASK_IDS 内：WhatsApp 侧失败时 error 只写 WHATSAPP_FAIL 固定标记，不拼底层异常原文，避免命中 EWS 关键字触发 email_recovery 整链补发（11 位收件人重复收报表）
- 上游是 sp_report_generate（05:15）：它不产出明细文件，本任务合并即失败，邮件与群都不发
- 2026-10-11 起 WhatsApp 侧改走「Baileys 主通道 → Playwright 回退」（whatsapp_dispatch）；发送者变为 Baileys 副号

#### SP 备件明细分文件邮件（`sp_details_files_email`）

- 默认 cron: `5 10 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_details_files_email`

**功能**: 每天 10:05 把 data/sp_email/data 下的 6 份备件明细**一份文件一封邮件**逐个发给 NOC，主题 Liberia OLR W.H <文件名> <日期时间>

**工作流与数据流**:

1. 逐份选取明细：优先未过滤的 *_source.xlsx 原始快照（sp_report_generate 05:15 在任何过滤之前留的 SFTP 快照），缺失时回退过滤后的 *_details.xlsx
1. 先整体校验 6 份是否齐全：缺任一份即整体失败、**一封都不发**（宁可一封不发，也不让收件人拿到不完整的一套报表）
1. 按**对外文件名**在 TMP 下各落一份副本（磁盘上是 inband/outband，对外写成 inbound/outbound），发完即清
1. 逐个发送，每封只挂 1 个附件，主题为「Liberia OLR W.H <附件文件名> <日期时间>」（例：Liberia OLR W.H inbound_details_source.xlsx 2026-09-30 10-05-00）
1. 单封发送失败不中断后续：已成功的继续发完，最后把失败项汇总进 error 供人工只补发缺的那几封

**维护要点**:

- 默认主送 MS.NOC@zte.com.cn，抄送 li.jing132@zte.com.cn / luo.wutao@zte.com.cn，可在系统设置 → 邮件收件人 的 sp_details_files 分组覆盖
- 对外文件名与磁盘源名不同（用户指定）：inband/outband → inbound/outbound，且 6 份一律带 _source 后缀，故附件需先按对外名落副本再发（owa_mail_report 取 Path(fp).name 作附件名）
- 与 sp_email_details（05:00）同数据源但打包方式不同：那个合并成一个多 sheet 工作簿并发 WhatsApp 群，本任务一文件一邮件发 NOC，互不影响
- 一文件一邮件 => 一次任务最多 6 次 EWS 会话，耗时约为单封的 6 倍；任务在 m 组串行，长时间占用会推迟同组其它轻任务
- 单封失败时 error 只写 SEND_FAIL 固定标记 + 文件名，**不拼底层异常原文**——否则命中 EWS 关键字会让 email_recovery 把 6 封全部补发，已成功的重复投递；底层细节在 result.failed 里
- ocrule_details 没有 *_source 快照，磁盘上只读过滤版；但对外名按用户要求统一带 _source（2026-10-09），故「名字带 _source、内容是过滤版」是预期行为，不是取错文件
- 上游是 sp_report_generate（m 组 05:15）：明细文件缺失先查它，而不是本任务

#### Comsumables&SpareParts Report Whatsapp（`sp_whatsapp_report`）

- 默认 cron: `55 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_whatsapp_report`

**功能**: 每天 07:55 把 Comsumables / SpareParts 两个邮件任务的同一批产物（合并总表 XLSX + 报表 PNG）发送到 WhatsApp 群 WH&SP Management

**工作流与数据流**:

1. 在 data/sp_email 下选取 Comsumables / SpareParts 的合并总表 XLSX（不含 " - Liberia" 分站点）
1. 收集两类报表的 PNG（主图在前、Summary-Changed 在后）
1. 经 whatsapp_dispatch 发送：Baileys 主通道 → Playwright 回退，发到群 WH&SP Management

**维护要点**:

- 上游是 sp_report_generate（m 组 05:15），它失败会导致本任务找不到报表文件
- 不发送邮件——邮件由 kpi_sp_consumables / kpi_sp_spareparts 负责
- 2026-10-11 起走「Baileys → Playwright」双通道；本任务发 4 图 + 2 xlsx，需 Baileys 单作业文档配额 ≥2（已放宽为 8 图 / 3 文档）

#### SP 物料库存与消耗报表邮件（`sp_material_report`）

- 默认 cron: `45 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_material_stock_consumption`

**功能**: 每天 07:45 把 SP 物料库存与消耗汇总（同「SP 物料库存与消耗统计」页面 page=sp_material 的口径）导出为 UNIFIED_EXCEL_V1 版式 Excel 附件 + 同内容 PNG 内嵌正文并邮件发送

**工作流与数据流**:

1. 调用 sp_material_summary_service.get_material_summary()（inventory_details 每日快照 + outband_details 报修出库）
1. 生成 UNIFIED_EXCEL_V1 版式 Excel（标题 / 副标题 / 两行合并表头 / 合计行在前 / 13 列 + Info 页），与页面「导出 Excel」逐格一致
1. 用 Pillow 把同一张汇总表画成 PNG（手法同 SP 报表图片：蓝表头 + 橙色区块条 + 斑马纹）
1. 落盘 data/sp_material_report（只保留最新一份）：Excel 作附件、PNG 内嵌正文发送

**维护要点**:

- 默认 15 主送 + 2 抄送，可在系统设置 → 邮件收件人 覆盖
- 汇总表无数据行时跳过发送并记为失败（多为上游 SP 数据同步未跑）
- PNG 生成失败只告警不阻断，邮件仍带 Excel 发出

#### MS Network Availability 日报邮件（`kpi_ran_availability`）

- 默认 cron: `30 9 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_ran_availability`

**功能**: 发送 MS Network Availability Daily Report（本机 data/ran_ume 当日生成的 4 张图，无 Excel）

**工作流与数据流**:

1. 直接内嵌本机 data/ran_ume 下由 ran_ume_daily 生成的 4 张 Availability 图（数据来自本机 PG ran_kpi）
1. 发送前校验本机数据与图片新鲜度，过期则拒发；组装日报（无 Excel 附件）发送到本机保存的名单

**维护要点**:

- 图片缺失或过期通常是 ran_ume_daily / network_kpi_sync 失败——查本机任务、本机 PG 与 worker 日志，不再依赖 192.168.100.19 的 FTP

#### EWS 恢复后邮件补发（`email_recovery`）

- 默认 cron: `*/10 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/email_recovery.py → run_email_recovery_task`

**功能**: 每 10 分钟真实探测 EWS；通道不可用时纯发信任务在到点执行前就被延后（不空跑、不告警），恢复后按各任务时效窗口补发（小时报=本小时、8 小时报=本 8 小时块、日报=24 小时），过期丢弃

**工作流与数据流**:

1. 探测 Exchange（EWS）连通性并落盘状态
1. 扫描近 24 小时内因 EWS 失败或被延后的邮件任务
1. 恢复后按时效窗口逐个补发，越过窗口的不再发送

**维护要点**:

- 邮件没收到先查它的执行历史，而不是手动重跑原邮件任务
- 执行历史里 trigger=「已延后」表示通道未恢复、本轮没执行；它不算任务故障，恢复后会自动补发
- 带数据同步或 WhatsApp 副通道的邮件任务不参与延后（延后会把同步/群发一起停掉）

#### Packet Loss 丢包同步（`packet_loss_sync`）

- 默认 cron: `30 6 * * *`　|　worker 组: **u**
- 工作流脚本: `services/packet_loss_service.py → run_packet_loss_sync`

**功能**: RAN UME 丢包率（SDR/IPRAN IPPD）同步，入库 lte_pl.sqlite3 并生成丢包报告；只展示最近 7 个完整自然日

**工作流与数据流**:

1. 登录 RAN UME 拉丢包率（SDR/IPRAN IPPD）
1. 计算 STATUS（0~23 小时标志块）与 FINAL_STATUS 五级分类
1. 写 data/packet_lost/lte_pl.sqlite3（注意目录名是 packet_lost）并生成报告

**维护要点**:

- 看板与报告口径与 Packet_Loss 自动化 Excel 完全一致；当天没过完不展示
- 目录名 packet_lost 是历史拼写，不要改名

#### Packet Loss 丢包日报邮件（`packet_loss_email`）

- 默认 cron: `45 6 * * *`　|　worker 组: **u**
- 工作流脚本: `services/email/kpi_email_report.py → run_packet_loss_email`

**功能**: 发送 Packet Loss 丢包看板日报邮件（本地截图 + 最新报告 xlsx + 远程收件人清单），经 OWA 账户发送

**工作流与数据流**:

1. 截取丢包看板画面 + 取 06:30 同步生成的最新报告 xlsx
1. 经 OWA 账户发送到远程收件人清单

**维护要点**:

- 排在 06:45，紧跟 06:30 同步任务（同在 u 组串行，顺序有保证）

#### IP RAN M6K-FW 图表邮件（`ipran_m6k_chart_email`）

- 默认 cron: `45 6 * * *`　|　worker 组: **m**
- 工作流脚本: `services/ipran/ipran_chart_service.py → run_ipran_m6k_chart_email`

**功能**: 从 ipran_ume_kpi.sqlite3 查询 HQ_M6K_FW_bnctp_15mins，按 ME+SmartGroup 生成 3 张利用率折线图并发送

**工作流与数据流**:

1. 查询 ipran_ume_kpi.sqlite3 的 HQ_M6K_FW_bnctp_15mins 表
1. 按 ME+SmartGroup 生成 3 张利用率折线图
1. 发送图表邮件

**维护要点**:

- 依赖 ipran_kpi_sync 最近一轮（每小时）的数据；u 组任务失败时本邮件会出空图或失败

#### CNN Free Rating 图表邮件（`ccn_free_rating_chart_email`）

- 默认 cron: `45 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/cnn/ccn_free_rating_chart_service.py → run_ccn_free_rating_chart_email`

**功能**: 从 db_ps_cs_cn.sqlite3 查询 FREE_RATING_GROUP_TEMPLATE_OSS_update_UME，按 MO 生成 4 张柱状图并发送

**工作流与数据流**:

1. 查询 db_ps_cs_cn.sqlite3 的 FREE_RATING 模板表
1. 按 MO 生成 4 张柱状图并发送

**维护要点**:

- 数据来自 cnn_kpi_sync（n 组，每天 06:00）写入的 DB CNN

#### MTN MOU 日报图表邮件（`mtn_mou_daily_email`）

- 默认 cron: `0 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/mtn_mou_chart_service.py → run_mtn_mou_chart_email`

**功能**: 从 db_ps_cs_cn.sqlite3 的 MTN_Outgoing_MOU_OSS_EMS 读取按日 MOU，生成 Outgoing / Incoming 两张折线图，主题 MTN MOU Daily Traffic 末尾附带发送日期

**工作流与数据流**:

1. 读取 MTN_Outgoing_MOU_OSS_EMS（PS_CS_CORE 按天汇总入库）
1. 剔除运行当天未过完的数据
1. 生成 Outgoing / Incoming 两张折线图并发送

**维护要点**:

- 数据由 PS_CS_CORE 脚本（ps_cs_core.py / ps_cs_core_1month.py）写入远程 db_ps_cs_cn；脚本不跑则日报会缺天
- 收件人在「设置 → 邮件收件人 → MTN MOU 日报图表邮件」修改

#### International MOU 日报图表邮件（`intl_mou_daily_email`）

- 默认 cron: `0 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/intl_mou_chart_service.py → run_intl_mou_chart_email`

**功能**: 取 ?page=cn_kpi 的「International MOU」图表数据（International_MOU_OSS_EMS，复用 c16 的 SQL），生成 Outgoing / Incoming 两张折线图，主题 International MOU Daily Traffic 发送

**工作流与数据流**:

1. 复用 cn_kpi 组件 c16 的 SQL 读 International_MOU_OSS_EMS（与图表逐点同数）
1. 把图表用的 End Time 日期键还原成统计日，并剔除运行当天未过完的数据
1. 生成 Outgoing / Incoming 两张折线图并发送

**维护要点**:

- 数据由 PS_CS_CORE 的 CSV_EXTRA（daily_sum）写入远程 db_ps_cs_cn；oss 停导则日报缺天
- 收件人在「设置 → 邮件收件人 → International MOU 日报图表邮件」修改
- 日期换算依赖 c16 的 End Time 口径；c16 改日期键时服务会显式报错，不会错标一天

#### International Traffic by Trunk 图表邮件（`international_traffic_by_trunk_email`）

- 默认 cron: `0 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/international_traffic_chart_service.py → run_international_traffic_chart_email`

**功能**: 从本机 PG 的 cn_kpi.International_Traffic 读取过滤后的国际中继小时流量（仅全指标非零行），按 by KPI 视图为每个 MO Location 生成一张面积图（每条线一个指标），主题末尾带日期发送

**工作流与数据流**:

1. 读取 cn_kpi.International_Traffic（外部脚本 international_traffic_hourly.py 入库）
1. 取最近 7 个自然日，每个 MO Location 一张图、每条线一个指标
1. 主题 International Traffic by Trunk Daily Traffic <日期>，经 EWS 内嵌图片发送

**维护要点**:

- 数据由 D:\01_RPA\Task\PS_CS_CORE_Scripts\international_traffic_hourly.py 从 OSS 导出的 International_Traffic CSV 写入本机 PG
- 收件人在「设置 → 邮件收件人 → International Traffic by Trunk 图表邮件」修改，默认 dong.xinmin@zte.com.cn
- 页面与邮件共用 backend/services/international_traffic_service.py，不会出现两套口径

#### FW 吞吐 KPI 同步+图表邮件（`fw_kpi_sync`）

- 默认 cron: `15 7 * * *`　|　worker 组: **n**
- 工作流脚本: `services/fw_kpi/fw_kpi_services.py → run_fw_kpi_sync`

**功能**: 从 DPtech UMC 拉取整机吞吐数据，写入本机 PG 的 fw schema（device_whole_throughput），生成近 14 天吞吐折线图并邮件发送

**工作流与数据流**:

1. 登录 DPtech UMC（凭据分组 fw_kpi）拉整机吞吐
1. 写入本机 PG 的 fw schema（device_whole_throughput）
1. 生成近 14 天吞吐折线图并发送

**维护要点**:

- 同步与出图发信在同一个任务里完成，失败时整链路（入库+邮件）都停

#### 电池 KPI 同步（`battery_kpi_sync`）

- 默认 cron: `5 * * * *`　|　worker 组: **u**
- 工作流脚本: `services/battary_kpi_fetch/battery_kpi_service.py → run_battery_kpi_sync`

**功能**: 从 UME 拉取电池实时 KPI（健康度/SOC/充放电状态），全程内存不落盘，写入 battery_kpi.sqlite3 供电池看板使用

**工作流与数据流**:

1. 每小时 :05 登录 UME 拉电池实时 KPI
1. 全程内存处理（中间不落盘）
1. 写 data/battery/battery_kpi.sqlite3

**维护要点**:

- 电池看板默认只统计 24h 内新鲜读数（BATT_FRESH_HOURS 等环境变量控制阈值）
- 注意模块目录名是 battary_kpi_fetch（历史拼写），勿改

#### 电池 KPI 邮件（`battery_email`）

- 默认 cron: `10 7,19 * * *`　|　worker 组: **m**
- 工作流脚本: `services/battary_kpi_fetch/battery_kpi_service.py → run_battery_email`

**功能**: 将电池 KPI 报表（Excel）发送至远程名单中的邮箱，每日 07:00 与 19:00 各一次

**工作流与数据流**:

1. 从 battery_kpi.sqlite3 生成 Excel 报表
1. 发送到远程名单中的邮箱（每天两次）

**维护要点**:

- 与同步任务同脚本不同入口；收件人来自远程 FTP 名单

#### 邮箱空间清理（`mailbox_cleanup`）

- 默认 cron: `0 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/cleanup/mailbox_cleanup.py → run_mailbox_cleanup`

**功能**: 每小时检查 Exchange 邮箱：邮件数 >500 且空间 >70% 时，硬删除最旧 200 封邮件，避免 storage limit 告警

**工作流与数据流**:

1. 每小时 :00 检查 Exchange 邮箱（exchangelib/EWS）
1. 邮件数 >500 且空间 >70% 时硬删除最旧 200 封

**维护要点**:

- 删除的是发件箱历史（含已发报表邮件），是防止报表发不出去的守卫任务，不要停用

#### Incident Overview 数据同步（`incident_overview_sync`）

- 默认 cron: `20 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/incident/incident_overview_sync.py → run_incident_overview_sync`

**功能**: 每小时第 20 分钟从 FineBI FTP /webroot/WEB-INF/schedule/TT_WO/ 所有子目录取最新 incident_overview.xlsx，版本化落盘 + current.json 指针

**工作流与数据流**:

1. 每小时第 20 分钟扫描 FineBI FTP 的 TT_WO/ 全部子目录
1. 取最新 incident_overview.xlsx 落盘为版本化文件 + current.json 指针
1. best-effort 刷新 incident_overview.xlsx 快照，供事件总览页使用

**维护要点**:

- 版本化设计使上游 Excel 被打开占用时也不会取数失败——这是历史踩坑后的修复，勿改回直接覆盖
- 调度必须留在 :20，不要改回整点——FineBI 每小时 :53 会先删掉上一轮输出目录，新副本约 :02–:05 才落盘，整点取数正好撞空档（2026-09 曾因此每小时误报「未找到 incident_overview.xlsx」）；撞上空档时只要本地副本不超过 90 分钟就沿用上、不判失败

#### 数据库数据新鲜度巡检（`db_freshness_check`）

- 默认 cron: `15 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/db/db_freshness_check.py → run_db_freshness_check`

**功能**: 每小时巡检远程 DB（db_writer_api）、本地回退库各表最新数据日期，以及本机文件型数据源（FTP 落盘的 Excel）的落盘年龄，滞后时输出调用链路与检查方向

**工作流与数据流**:

1. 每小时 :15 巡检远程库与本地回退库各表的最新数据日期
1. 同时按最新文件的落盘年龄判定本机文件型源（如事件总览的 incident_overview.xlsx）
1. 滞后时在执行日志输出调用链与排查方向

**维护要点**:

- 怀疑「某类数据停更」时先看它的执行历史，按给出的调用链排查，比翻任务列表快
- 取数任务"成功/失败"和数据"几小时没更新"是两件事：2026-09-30 事件总览滞后 2 小时却只表现为任务告警，因此文件年龄单独进巡检（FILE_CHECKS），新增文件型看板数据源时在这里补一条

#### 鉴权健康巡检（`auth_health_check`）

- 默认 cron: `0 7 * * *`　|　worker 组: **m**
- 工作流脚本: `scripts/auth_health_check.py → run_auth_health_check`

**功能**: 每日 07:00 只读扫描锁定熔断标记、近 1 天日志里的验证码/锁定/密码错误、会话缓存新鲜度；md 报告 + JSON 明细留档到 outputs/auth_health/；仅 CRITICAL（验证码/锁定）推微信

**工作流与数据流**:

1. 每日 07:00 扫描 auth_cache/.locked_* 锁定标记、近 1 天日志鉴权错误、会话缓存年龄
1. md 报告 + JSON 明细存到 outputs/auth_health/
1. CRITICAL（验证码/锁定）时推微信，WARN（密码错误/空密码）只记结果不判失败

**维护要点**:

- 验证码/锁定出现时按报告第 4 节处置，不要反复重试登录（连续 3 次密码错误会锁 1440 分钟）
- 报告每天一份在 outputs/auth_health/，排查先看最新一份

#### MTTR/TT 宽表重建（`mttr_tt_sync`）

- 默认 cron: `40 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/tt/mttr_tt_sync.py → run_mttr_tt_sync`

**功能**: 重建 mttr_tt 宽表（Eflow_TT_FB + OLR_CELLS/Site_Maintainer_Category 参考库），写本机 data/mttr_tt.sqlite3，供 MTTR 看板（日/周/月）

**工作流与数据流**:

1. 读本机参考库 data/excel_ds.sqlite3（Site ID→Site Category、Site Name→各制式小区数）
1. 从本机 PG native_db 读 Eflow_TT_FB 全量（不再读远端）
1. 推导 Vender/MTTR1/MTTR2/MTTR_RANG_2H/Month/WK/Outage_Mins 后原子替换 data/mttr_tt.sqlite3

**维护要点**:

- 口径解析自 FineDB 数据集 4bc5a679，定义在 services/tt/mttr_tt_sync.py 顶部；MTTR2 只在 0<MTTR1<48h 时非空
- 参考库 excel_ds.sqlite3 是从 my-finebi 固化的静态文件（114KB，2026-08-31 后未变）；FineBI 侧 Excel 数据集若更新需重新导出覆盖
- 2026-09-21 上线前该表由已退役 my-finebi 的手工 ETL 维护，无调度 → 冻结在 2026-08-31

#### Progress 宽表重建（`progress_sync`）

- 默认 cron: `50 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/progress_sync.py → run_progress_sync`

**功能**: 重建 progress 宽表（Eflow_TT_FB LEFT JOIN Eflow_WO_FB，复刻 FineBI Progress 计算列），写本机 data/progress.sqlite3，供 Progress / Progress V3 看板

**工作流与数据流**:

1. 从本机 PG native_db 读 Eflow_TT_FB 与 Eflow_WO_FB（按 WO No. 1:1 关联，不再读远端）
1. 逐行复刻 FineDB 数据集 4bc5a679 的 Progress 计算列（各环节 ORG/STATUS、FB_* 级联、ORG_Handler、Month、MTTR1/2、clear_null）
1. 原子替换 data/progress.sqlite3

**维护要点**:

- Duration(Hours)/SLA(%) 依赖「当前时间」，刻意不落库，组件 SQL 用 julianday('now','localtime') 实时算
- 口径在 services/progress_sync.py 的 _derive()；SWITCH 级联逐字移植，改动前先对照原脚本 TMP/etl_progress.py
- 2026-09-21 上线前该表由已退役 my-finebi 的手工 ETL 维护，无调度 → 冻结在 2026-08-31

#### 失败任务自动重试（`auto_retry_failed`）

- 默认 cron: `*/10 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/auto_retry.py → run_auto_retry_task`

**功能**: 每 10 分钟扫描：失败任务若数据缺口尚未被后续成功执行补上则自动重投（MAX_ATTEMPTS=2，超 24h 放弃）；漏跑任务在时效窗口内无任何执行记录时补投一次

**工作流与数据流**:

1. 每 10 分钟扫描最近 24 小时执行记录
1. 失败任务：先判断数据缺口是否已被后续成功执行补上，未补上且未超次数上限才重投
1. 漏跑任务：时效窗口内应触发却无任何执行记录时补投（15 分钟宽限）；邮件任务默认排除（归 EWS 补发）

**维护要点**:

- 重试不是「失败就重跑」——缺口已被补上就不重投；环境变量 AUTO_RETRY_* 可调

#### RAN CM 小区数据同步（`cm_data_sync`）

- 默认 cron: `30 8 * * *`　|　worker 组: **u**
- 工作流脚本: `services/cm_data/cm_data_export.py → run_cm_data_sync`

**功能**: 从 RAN UME 获取 GSM/UMTS/LTE/NR 小区配置数据，经 API 全量替换写入远程 db.sqlite3（cm_cell_data/cm_site_summary），本地仅保留一份最新 Excel

**工作流与数据流**:

1. 登录 RAN UME 按 services/cm_data/cm_flows.json 定义的流程导出小区配置
1. 经远程主机 API 全量替换 db.sqlite3 的 cm_cell_data / cm_site_summary
1. 本地仅保留一份最新 Excel

**维护要点**:

- 导出流程（flows/payload/moc）在 services/cm_data/cm_flows.json 维护；网管界面改版后优先检查这里

#### PG→SQLite 数据快照（`pg_to_sqlite_sync`）

- 默认 cron: `45 * * * *`　|　worker 组: **p**
- 工作流脚本: `backend/scripts/sync_pg_to_sqlite.py → main`

**功能**: 把远程 PostgreSQL 全库数据同步到本地 db/app.db 作为离线备份/回退快照

**工作流与数据流**:

1. 每小时 :45 全量同步远程 PG 到本地 db/app.db
1. app.db 兼作凭据表（credentials，明文）宿主

**维护要点**:

- app.db 里的业务表是「上一小时的镜像」，别在它上面做实时假设；也不要把它当垃圾删除（含凭据 + 快照，≈954MB）

#### MW UME KPI 同步（`mw_ume_kpi_sync`）

- 默认 cron: `15 5 * * *`　|　worker 组: **w**
- 工作流脚本: `services/mw_ume/mw_ume_kpi_service.py → run_mw_ume_kpi_sync`

**功能**: MW UME（ZXMW 微波）KPI 历史指标同步（FINBI 模板 1 天粒度），内存导出不落盘，直接写入 app.db 表 mw_ume_bw_ultilazation

**工作流与数据流**:

1. 每天 05:15 经 FINBI 模板导出 1 天粒度 KPI（内存处理，不落临时文件）
1. 按 Begin Time + 元素标识列联合去重后写主库 mw_ume_bw_ultilazation

**维护要点**:

- 微波拓扑看板一天只变一次（05:15 后）；表名 ultilazation 是历史拼写，勿改

#### MW UME KPI 实时同步（`mw_ume_kpi_sync_rt`）

- 默认 cron: `*/15 * * * *`　|　worker 组: **w**
- 工作流脚本: `services/mw_ume/mw_ume_kpi_service.py → run_mw_ume_kpi_sync_rt`

**功能**: MW UME KPI 实时同步（FINBI 模板 15 分钟粒度），每 15 分钟取最近 2 小时数据，直写 app.db 表 mw_ume_bw_ultilazation_rt

**工作流与数据流**:

1. 每 15 分钟经 FINBI 模板（gr=900）取最近 2 小时数据
1. 内存导出直写 mw_ume_bw_ultilazation_rt（覆盖窗口内槽位）
1. 微波实时看板默认只取最新一个 15 分钟槽位，滑杆可回看

**维护要点**:

- 与日粒度任务共用网管会话，同在 n 组串行；看板自动刷新默认关闭（顶栏按页开启，建议 900 秒），开启后支持软刷新

#### CN EMS KPI 缓存同步（`ems_kpi_cache_sync`）

- 默认 cron: `*/15 * * * *`　|　worker 组: **c**
- 工作流脚本: `services/cn_ems/ems_kpi_service.py → run_ems_kpi_cache_sync`

**功能**: 每 15 分钟增量下载 CN EMS 当日（UTC）原始 PM 测量文件到本地 _pmcache（服务器仅保留约 1 天；只下载缺失文件不解析）

**工作流与数据流**:

1. 每 15 分钟经 SFTP 增量下载当日 UTC 原始 PM 文件
1. 只下载缺失文件，不做解析（轻量）
1. 落到本地 _pmcache 缓存

**维护要点**:

- CN EMS 服务器只保留约 1 天原始文件——本任务是把整天数据在服务端清理前抢回来的关键，不要停用

#### CN EMS KPI 日粒度CSV（`ems_kpi_daily`）

- 默认 cron: `20 0 * * *`　|　worker 组: **c**
- 工作流脚本: `services/cn_ems/ems_kpi_service.py → run_ems_kpi_daily`

**功能**: 聚合前一个完整 UTC 日的 CN EMS KPI 并生成 csv_out/<模板名>.csv（VLR/USSD/语音/位置更新/License/TDD/Data 订阅者 7 模板）

**工作流与数据流**:

1. 每天 00:20 UTC（北京 08:20）先 best-effort 补抓前一日窗口
1. 纯本地 _pmcache 缓存聚合（不再依赖服务端）
1. 按 Query_Template.xml + samples 公式输出 csv_out/<模板名>.csv，共 7 个模板

**维护要点**:

- 与缓存同步共享 _pmcache/daily_raw.json，同在 c 组串行保证互斥

#### CXO 看板数据缓存同步（`cxo_dashboard_cache_sync`）

- 默认 cron: `*/10 * * * *`　|　worker 组: **v**
- 工作流脚本: `services/cxo/cxo_dashboard_cache.py → run_cxo_dashboard_cache_sync`

**功能**: 每 10 分钟经本机 8790 VMAX 代理拉取 CXO 看板全量接口，按接口粒度合并为 last-known-good 缓存（空值保留旧值），供看板兜底展示

**工作流与数据流**:

1. 每 10 分钟经 127.0.0.1:8790 VMAX 代理拉取 CXO 看板全部接口
1. 按接口粒度合并 last-known-good：某接口本轮取空只保留旧值，不把看板打成空白
1. 落盘 data/cxo_dashboard/last_known_good.json

**维护要点**:

- 2026-09-18 与另两个 8790 任务一起从 n 组拆到 v 组：同会话必须串行，但不再排在 sp_data_sync（1.5~2h）后面
- 上线时曾漏登记 GROUP_TASK_MAP → 队列 pending 卡死、看板停在旧日期（第四次踩坑）
- 8790 会话失效时本任务失败，而看板会继续用 last-known-good 展示（看着正常其实已停更）——以任务执行历史为准

#### VMAX CXO 天粒度日值归档（`vmax_cxo_daily_sync`）

- 默认 cron: `15 * * * *`　|　worker 组: **v**
- 工作流脚本: `services/cxo/vmax_cxo_daily_cache.py → run_vmax_cxo_daily_sync`

**功能**: 每小时经 8790 VMAX 代理按监控批量拉取最近 8 天的 1hour 明细（50 个指标压成 8 个多列请求），聚合为日值落盘，供页签化天粒度看板累积回看约三周

**工作流与数据流**:

1. 每小时 :15 按监控批量拉最近 8 天的 1hour 明细（6 个 CXO 趋势 + 14 个网络 KPI + 30 个服务/OTT KPI）
1. 按流量 SUM / 用户 PEAK / 速率 AVG 聚合为日值
1. 落盘 data/vmax_cxo_daily/daily.json

**维护要点**:

- 与 cxo_dashboard_cache_sync、vmax_multi_data_sync 共用 8790 单会话，同在 v 组串行
- 日值由小时明细聚合：错过几个小时可由 8 天窗口自动补回，无需人工回填

#### VMAX 多报表指标采集（`vmax_multi_data_sync`）

- 默认 cron: `45 * * * *`　|　worker 组: **v**
- 工作流脚本: `services/vmax_multi_data/vmax_multi_data_service.py → run_vmax_multi_data_sync`

**功能**: 每小时经 8790 VMAX 代理抓取 url.txt 记录的 vreport 报表（5GSA 流量 / 5GSA 视频）指标明细，落盘 latest.json 与 vmax_multi_data.sqlite3

**工作流与数据流**:

1. 每小时 :45 经 8790 代理请求 vreport 报表（sys_5gsa_traffic_ciservice / sys_5gsa_video_ciservice）
1. report_query 参数走 RSA 分块加密
1. 落盘 data/vmax_multi_data/<报表>_latest.json 与 vmax_multi_data.sqlite3（kpi_rows 明细 + sync_runs 运行记录）

**维护要点**:

- 2026-09-18 补登记分组前从未执行过（第四次踩坑），现与另两个 8790 任务同属 v 组
- 页面取的是 latest.json 快照，任务失败时页面仍显示上一次数据，不会报错

#### SOC 多维趋势同步（`soc_trend_sync`）

- 默认 cron: `40 * * * *`　|　worker 组: **v**
- 工作流脚本: `services/soc_trend/soc_trend_sync.py → run_soc_trend_sync`

**功能**: 每小时直连 VMAX 数仓 GBase 只读拉取流量 / TCP / 分业务类目（流量、视频、网页、游戏、OTT 语音、OTT 视频）的小时与天粒度聚合，供 SOC 多维趋势组合看板的双基线告警与三日对比

**工作流与数据流**:

1. 每小时 :40 建独立 pymysql 连接直连 VMAX 数仓 GBase（只读断言：仅允许 SELECT / SHOW / DESC）
1. 先 SHOW TABLES 探分区，再按分区跑 ciservice（按区域 + targetid）、spservice（按区域 × 业务）与 video 专项聚合
1. 整日先删后插写入 data/soc_trend/soc_trend.sqlite3（小时表约 94 天、天表约 90 天；最近 2 天每次重拉，其余缺哪天补哪天）

**维护要点**:

- 与 olib_soc_* / vmax_cxo_daily_sync 同源 VMAX 数仓但走独立连接，不占用本机 8790 门户代理会话，故同组串行即可、不会互相挤会话
- GBase 不可用时本轮降级返回（记 error，不抛异常），链路恢复后按「缺失分区补拉」自动续上，无需人工回填
- 2026-10-30 上线时只登记了 TASK_SPECS、漏登记 worker 分组 → 首次调度（23:15:55）无 worker 认领，被队列过期判定为失败；2026-10-31 补录 v 组

#### OLIB SOC 看板 KPI 增量（`olib_soc_kpi_daily_sync`）

- 默认 cron: `20 6 * * *`　|　worker 组: **m**
- 工作流脚本: `services/olib_soc_report/olib_soc_report_service.py → run_olib_soc_kpi_sync`

**功能**: 每日增量补齐 VMAX 90 天经营看板的 KPI 库（daily_kpi 表）：只跑 7 个看板块，只取缺的日期 + 关键指标为 NULL 的残缺日 + 重取最新 1 天，并同批续写下钻明细表（逐 APP video/game + 逐网元 TCP），不出 Excel

**工作流与数据流**:

1. 每天 06:20 直连 VMAX 数仓 GBase（10.123.255.12:5258，库 zxvmax）
1. 只跑流量/活跃用户/缓存/视频/游戏/TCP/TOP 业务 7 个块
1. 只取缺失日期 + 关键指标为 NULL 的残缺日 + 重取最新 1 天（默认回看 7 天，幂等自愈），写 data/olib_soc_report/olib_soc_report.sqlite3 的 daily_kpi
1. 按明细表自己的缺口（video/game/tcp 三表任一缺天）同批续写下钻明细；逐网元 TCP 来自伪块 tcp_ne 的一条只读 SELECT，配置 blocks.tcp_ne=false 可整体关停

**维护要点**:

- 数仓分区只保留约 90 天，回看窗口必须落在保留期内
- GBase 不可达时本任务失败；链路恢复后 days_back=7 会自动补齐断档，无需人工回填
- 上线时漏登记分组→ 90 天看板停在旧日期（2026-09-18 补录 m 组）

#### OLIB SOC VMAX 例行报表（`olib_soc_vmax_report`）

- 默认 cron: `30 7 1 * *`　|　worker 组: **m**
- 工作流脚本: `services/olib_soc_report/olib_soc_report_service.py → run_olib_soc_report`

**功能**: 直连 VMAX 数仓 GBase 按日分区跑 notebook 移植的 9 段 SQL，生成多 sheet Excel 与运行记录；默认出上一个自然月

**工作流与数据流**:

1. 每月 1 日 07:30 直连 GBase 按日分区跑 9 段 SQL（traffic/Active_user/cache/GUW/Video/game/TCP/TOP 业务/TOP 视频）
1. 生成多 sheet Excel 与运行记录，默认窗口为上一个自然月（可配 last_n_days/weekly/explicit）
1. 窗口自动截断到数仓约 90 天保留期内

**维护要点**:

- 低频任务（每月一次）：健康巡检按 cron 间隔判定，不会因为“24h 没跑”被误报
- 配置在 services/olib_soc_report/ 的 json（range_mode/days/mail.enabled）；GBase 口令走凭据分组 vmax_gbase

#### 客户业务 KPI 同步（`ume_in_kpi_sync`）

- 默认 cron: `45 5 * * *`　|　worker 组: **n**
- 工作流脚本: `services/ume_in/ume_in_kpi_service.py → run_ume_in_kpi_sync`

**功能**: 从 UME 门户 172.17.208.1:28808 抓取 Dong customer 周期业务 KPI（IVR/P4M/VC/USSD/PPS/CPU/Memory 共 7 个模板，1 天粒度，默认回看 7 天），直写主库表 ume_in_customer_kpi

**工作流与数据流**:

1. 每天 05:45 登录 UME 门户抓 7 个模板的 1 天粒度 KPI
1. 内存导出不落盘
1. 直写主库表 ume_in_customer_kpi（Begin Time + KPI + NE + SERVICE 联合去重）

**维护要点**:

- 与其它网管类任务同在 n 组串行
- 默认回看 7 天幂等：门户侧延迟出数会自动补回

#### 客户业务 KPI + OSG 周报邮件（`ume_in_osg_report`）

- 默认 cron: `30 6 * * *`　|　worker 组: **n**
- 工作流脚本: `services/ume_in/osg_report_task.py → run_ume_in_osg_report（内部依次调 ume_in_kpi_service + t_osg_build.py）`

**功能**: 每天早上分步执行：先做一次 ume_in KPI 同步，再按 ume_in_customer_kpi 最新 7 天生成 OSG Weekly QoS Analysis Report Excel，最后把该 Excel 作为附件发给 djoumene.reussite1@zte.com.cn（抄送 dong.xinmin@zte.com.cn）

**工作流与数据流**:

1. 06:30 ① 调 ume_in_kpi_service.run_ume_in_kpi_sync() 同步 7 个模板到 ume_in_customer_kpi（与 ume_in_kpi_sync 同一门户会话）
1. ② 调 services/ume_in/t_osg_build.py 取表里最新 7 天填充 OSG 模板，产出 data/in_data/OSG Weekly QoS Analysis Report_<起>_<止>.xlsx（图表/条件格式/样式不动；派生列按原模板公式写入公式+缓存值：PPS 的 C/E/J、USSD 的 C/E/I、VC 的 H、IVR 的 E）
1. ③ 附件经 Orange EWS 发给主送 djoumene.reussite1@zte.com.cn、抄送 dong.xinmin@zte.com.cn

**维护要点**:

- 与 ume_in_kpi_sync 同组 n 串行：同一步骤共用 UME Dong 门户单会话
- 第 1 步同步失败即中止，不会把上一窗口的旧数据当新报告发出去
- 收件人可在 Settings → Email Recipient Settings 的 ume_in_osg_report 组覆盖；产物只保留最近 10 份

#### SP Online 工单同步（`sp_online_sync`）

- 默认 cron: `35 */6 * * *`　|　worker 组: **n**
- 工作流脚本: `services/sp/sp_online_sync.py → run_sp_online_sync`

**功能**: 每 6 小时从 eFlow SP 接口拉在线工单（sp-outbound / sp-inbound / sp-transfer），写库表对应三张表。取「原始 filter」与「状态全集 filter」两份结果的并集，避免 filter 与其返回结果自相矛盾时静默取错数据。表语义=上游当前快照：全量重建，删除上游已消失的单据

**工作流与数据流**:

1. 每 6 小时 :35 请求 eFlow SP 三个接口，同一接口用原始 filter 与状态全集 filter 各拉一次
1. 两份结果按 woId 合并去重后写库表 sp_outbound / sp_inbound / sp_transfer
1. 全量重建：upsert 后删除表中不在本轮 woId 集合里的行（表=上游快照）；拉取不完整时只 upsert、不删除
1. 返回行的状态若全不在 filter 枚举内则告警（过滤条件与结果自相矛盾）
1. 「表浏览器」可直查；sp_online_report_generate 的 Outbound 支路直接消费 sp_outbound 表

**维护要点**:

- 上游账号走 eflow 凭据分组；eFlow 会话被踢时表现为该组任务连续 failed，由 auto_retry_failed 兜底
- 2026-09-30 由「原始 filter 取到 0 行才回退全集」改为取并集：旧判据会把「该 filter 本就没有匹配」误判成「filter 坏了」，inbound 因此把「查在途」变成了「查历史关闭单」（282 行全 Closed）且无告警
- 实测上游并不真正遵循 filter 的收窄语义（inbound 用 4 个在途态与 15 态全集请求返回同一份数据），故不要依赖 filter 精确性
- 2026-10-09 增加全量重建：旧实现只 upsert 从不删除，上游已消失的单据会永久残留（sp_outbound 积了 37 条僵尸 WaitingForUpdate，被 sp_online 报表原样呈现）。安全阀：仅当端点两份 filter 全部成功且结果非空才删除，否则退化为只 upsert

#### SP 物料主数据同步（`sp_material_sync`）

- 默认 cron: `55 4 * * *`　|　worker 组: **n**
- 工作流脚本: `services/sp/sp_material_sync.py → run_sp_material_sync`

**功能**: 从 eFlow SP 物料接口（eflow-sp-material）拉全量物料主数据，按 materialNo 唯一键 upsert 写 app.db 表 sp_material。表语义=上游当前快照：全量重建，删除上游已消失的物料

**工作流与数据流**:

1. 每天 04:55 拉 eflow-sp-material 全量物料主数据
1. 按 materialNo upsert 写 app.db 表 sp_material
1. 全量重建：删除表中不在本轮 materialNo 集合里的行（表=上游快照）；拉取不完整时只 upsert、不删除
1. 「表浏览器」可查，下游 sp_material_report 出库存与消耗报表

**维护要点**:

- 下游 sp_material_report（07:45）只读表不拉接口：本任务停更时邮件仍会正常发，但内容是旧数据（db_freshness_check 已覆盖 sp_material 新鲜度）
- 2026-10-09 增加全量重建：旧实现只 upsert 从不删除，上游停用/删除的物料会永久残留（与 sp_online 同型）。安全阀：仅当 fetch_all 完整拉取（未达 MAX_PAGES 上限、非 0 行）才删除，否则退化为只 upsert

#### SP 在线未关闭单报表生成（`sp_online_report_generate`）

- 默认 cron: `0 6 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_online_report_generate`

**功能**: 生成 sp_online 下未关闭单报表（PNG+XLSX，Create Time 倒序）：Inbound 读明细 xlsx 未关闭单，Outbound 读库表 sp_outbound 跟踪等待归还 / 等待确认（2026-12-07 起不再跟踪等待更新 WaitingForUpdate）

**工作流与数据流**:

1. 每天 06:00 生成 data/sp_email/sp_online 的 Inbound/Outbound 报表（PNG + XLSX）
1. Inbound：读 data/sp_email/data 最新 inband_details.xlsx，过滤未关闭单
1. Outbound：读库表 sp_outbound（sp_online_sync 每小时拉 eFlow），取等待归还/等待确认两类在途单；WaitingForUpdate 属「尚未生效、不算待处理」，已剔除

**维护要点**:

- 纯生成不发信，发送由 06:20 的 sp_online_report_send 负责——两者拆开后重跑发送不必重新取数
- Outbound 曾读 SFTP 明细 xlsx，因该导出不含 WaitingForUpdate（等待更新）而于 2026-09-30 改读库表 sp_outbound，见 sp_report_gen/README.md
- 2026-12-07 起每个 sheet 标题下新增 Filters 备注行（版式：标题 / Generated / Filters / 表头 / 数据），写明数据源、状态过滤与按单号去重；文案由 EXCLUDED_STATUS / OUTBOUND_TRACK_STATUS 现拼，改状态清单备注自动跟着变
- 2026-12-07 起 Outbound 不再跟踪 WaitingForUpdate：它只是申请人还没提交更新的尚未生效单据，与 sp_common.SP_IGNORED_WORDS 的「未关闭单」口径一致；只改本报表，sp_online_sync 仍按上游快照把它同步进 sp_outbound，勿连带改同步任务

#### SP 在线未关闭单报表发送（`sp_online_report_send`）

- 默认 cron: `35 6 * * *`　|　worker 组: **m**
- 工作流脚本: `services/email/kpi_email_report.py → run_sp_online_report`

**功能**: 发送 sp_online 未关闭单报表：邮件（PNG 内嵌 + XLSX 附件，默认复用 SP 报表远程名单）+ WhatsApp 群

**工作流与数据流**:

1. 每天 06:35 取 sp_online 最新报表文件
1. 邮件：Inbound/Outbound PNG 内嵌 + XLSX 附件
1. 同时经 whatsapp_dispatch（Baileys → Playwright）发到 WhatsApp 群，收件人可在「系统设置 → 邮件收件人」覆盖

**维护要点**:

- 依赖 06:00 的 sp_online_report_generate 产物，上游缺文件时本任务直接失败
- 属邮件类任务：默认不参与漏跑补投，EWS 恢复后由 email_recovery 补发
- 本任务在 EMAIL_TASK_IDS 内：WhatsApp 失败时 error 只写固定标记，不拼底层异常原文（避免命中 EWS 关键字触发邮件重复补发）
- 2026-10-11 起 WhatsApp 侧走「Baileys → Playwright」双通道；发送者变为 Baileys 副号

#### eFlow 告警规则收集（`eflow_alarm_rules_collect`）

- 默认 cron: `59 23 */3 * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow_rules/eflow_Alarm_Rule_Collector.py → run_eflow_alarm_rules`

**功能**: 每 3 天 23:59 从 eFlow 拉取规则类型目录与告警关联规则（correlation-mgt），导出 eflow_alarm_rules.xlsx

**工作流与数据流**:

1. 每 3 天 23:59 拉 eFlow 规则类型目录与告警关联规则（correlation-mgt）
1. 导出 backend/services/eflow_rules/eflow_alarm_rules.xlsx（Alarm_Rules + Rule_Types 两个 Sheet）

**维护要点**:

- 低频任务（每 3 天）：健康巡检按 cron 间隔判定，不会因“24h 未执行”被误报
- 导出的 xlsx 是下游规则比对的输入，属代码资产，不要手工改动

#### eFlow 推单规则收集（`eflow_push_rules_collect`）

- 默认 cron: `59 23 */3 * *`　|　worker 组: **n**
- 工作流脚本: `services/eflow_rules/eflow_Push_Rule_Collector.py → run_eflow_push_rules`

**功能**: 每 3 天 23:59 从 eFlow config-center 拉取全部规则（推单/升级/分组/自动关闭等全部规则类型，实际类型数随 eFlow 配置变化，以导出的 Rule_Type_Summary Sheet 为准），逐条合并 detail 后导出 eflow_push_rules.xlsx

**工作流与数据流**:

1. 每 3 天 23:59 以 query filter="" 拉 config-center 全部规则（类型数随 eFlow 配置变化，见 Rule_Type_Summary Sheet）
1. 逐条合并规则 detail
1. 导出 backend/services/eflow_rules/eflow_push_rules.xlsx（Push_Rules + Rule_Type_Summary）

**维护要点**:

- 低频任务（每 3 天），与告警规则收集同组同周期
- 与 eflow_tt_rules_check 用的规则表同处 services/eflow_rules/，目录与文件名不要改名

#### eFlow 推单规则检查（`eflow_push_rules_check`）

- 默认 cron: `10 5 * * 2`　|　worker 组: **n**
- 工作流脚本: `services/eflow_rules/eflow_push_rules_check_task.py → run_eflow_push_rules_check`

**功能**: 每周二 05:10：先用最新推单规则（ttPushOrderRule / 触发步骤 FOAccept）批量评估最新 1000 条 eflow_tt，逐单比出「规则判定」与「实际派单」是否一致，并留周快照供跨次对比

**工作流与数据流**:

1. 子进程跑 eflow_Push_Rule_Collector 刷新 eflow_push_rules.xlsx（失败则降级用已有规则）
1. 取与 eflow_tt_rules_check 同一批样本（created_time 最新 1000 条、alarm_code 非空）
1. 按 FOAccept 推单规则逐单判定：命中规则 / 是否建 WO / 目标处理人 / 推送路径
1. 解析实际派单（wo_no + fo_accept_detail 的 Operator / Assignee Group）
1. 分类为 一致 / 不一致 / 无法判定 / 无规则适用，导出 xlsx 并在 push_rules_snapshots/ 留快照

**维护要点**:

- 样本口径必须与 eflow_tt_rules_check 保持一致，否则两个页签的「总 TT」会对不上
- 与 eflow_push_rules_collect 同组（n）：两者登录同一 eFlow 账号，跨组并发会互踢会话
- 规则表「历史建 WO 率」用 Python 侧算好的截止时间传参 —— datetime('now') 只有 SQLite 有
- 快照只保留最近 10 份（_SNAPSHOT_KEEP），如需长期留存请另存

#### WhatsApp 知识库同步（推单规则）（`whatsapp_kb_sync_push_rules`）

- 默认 cron: `4 0 */3 * *`　|　worker 组: **n**
- 工作流脚本: `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_push_rules → whatsapp-kb-bot/scripts/sync-kb.mjs`

**功能**: eFlow 推单规则收集完成后触发：比对规则 xlsx 指纹，有变化才重导知识文档、重建索引并重启 whatsapp-kb-bot

**工作流与数据流**:

1. 比对四份规则 xlsx 的 size+mtime 指纹
1. 无变化直接退出（不重启 bot，避免与提问竞态）
1. 有变化时执行 export-kb → ingest → 重启 bot → 核对索引一致

**维护要点**:

- 幂等设计：绝大多数轮次什么都不做，不会频繁重启 bot
- 指纹只覆盖规则 xlsx；手改 knowledge/ 下的 md 不会被发现，靠 @bot ping 的「磁盘知识比索引新」告警兜底
- 同一批规则还有实时通道（带 TT 单号提问）直接读 xlsx，不走本任务也不会答错

#### WhatsApp 知识库同步（告警规则）（`whatsapp_kb_sync_alarm_rules`）

- 默认 cron: `4 0 */3 * *`　|　worker 组: **n**
- 工作流脚本: `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_alarm_rules → whatsapp-kb-bot/scripts/sync-kb.mjs`

**功能**: eFlow 告警规则收集完成后触发知识库同步；告警压缩规则来自 eflow_alarm_rules.xlsx，无变化自动跳过

**工作流与数据流**:

1. 比对规则 xlsx 指纹
1. 有变化时重导 TT单-告警压缩规则.md 并重建索引、重启 bot
1. 无变化直接退出

**维护要点**:

- 与推单规则同步共用同一套 sync-kb.mjs 逻辑，只是触发时机不同
- 压缩规则影响「某个告警码会压缩成什么」这类知识库问答

#### WhatsApp 知识库同步（TT 级别规则）（`whatsapp_kb_sync_tt_rules`）

- 默认 cron: `35 4 * * *`　|　worker 组: **n**
- 工作流脚本: `services/whatsapp/whatsapp_kb_service.py → run_whatsapp_kb_sync_after_tt_rules → whatsapp-kb-bot/scripts/sync-kb.mjs`

**功能**: eFlow TT 级别规则收集（每日 04:20）完成后触发知识库同步；级别规则来自 eflow_TT_rules.xlsx

**工作流与数据流**:

1. 04:35 触发（比 04:20 的规则采集晚 15 分钟，确保 xlsx 已落盘）
1. 比对指纹，有变化才重导 TT单-级别判定规则.md 并重建索引、重启 bot

**维护要点**:

- 级别规则每天采集一次，所以本任务也是每日节拍
- 无变化时不做任何事，不会每天重启 bot

#### 日志文件清理（`log_cleanup`）

- 默认 cron: `17 3 * * *`　|　worker 组: **m**
- 工作流脚本: `services/cleanup/log_cleanup.py → run_log_cleanup`

**功能**: 每天清理 my_app/log 下超过保留期（默认 7 天，LOG_RETENTION_DAYS 可调）的日志，并把已无进程写入的旧命名日志补上日期后缀

**工作流与数据流**:

1. 每天 03:17 扫描 log/ 下符合日志特征的文件
1. 删除超过保留期的（LOG_CLEANUP_DRY_RUN=1 只报告不删）
1. 给已无进程写入的旧命名日志补日期后缀，与各 watchdog 的按日期命名配合滚动保留

**维护要点**:

- Windows 下被进程占用的日志无法外部重命名/删除，只能由写入方按日期分文件——这就是日志名带日期的原因
- db/app.db（含凭据表）、backend/services/auth_cache/、data/ 下任务产物不在清理范围

#### 临时产物清理（`tmp_cleanup`）

- 默认 cron: `47 3 * * *`　|　worker 组: **m**
- 工作流脚本: `services/cleanup/tmp_cleanup.py → run_tmp_cleanup`

**功能**: 两段式回收 TMP 下超保留期（默认 7 天）的临时产物，以及 data/ 下按次产物（网管导出中间文件 / 临时浏览器 profile / 损坏镜像快照 / 逐次运行摘要 / IP 追踪留档，保留期逐类设定）：先同盘移进 _quarantine_YYYYMMDD/（可还原），隔离期满才真删

**工作流与数据流**:

1. 每天 03:47 扫描 TMP/ 与 data/ 下命中规则的条目
1. 同盘 mv 进 _quarantine_<日期>/ 隔离（不直接删，留一次反悔机会）
1. TMP 隔离期满 7 天、data/ 隔离期满 30 天后彻底删除；服务在用路径与白名单规则跳过

**维护要点**:

- TMP/ 是临时产物的固定去处，但体积没人管（上线首日实测 462MB）——清理是必需的
- charts/dl/状态文件等服务在用路径在 TMP 的 WHITELIST 里，永不处理；新增此类路径要补白名单
- data/ 只处理 data_residue_cleanup.RULES 里显式列出的按次产物 —— data/ 下绝大多数文件是业务库与报表源，通用「超过 N 天就删」是灾难；加一类只加一行 RULES 并写清「谁写的、为什么留着没用」
- 2026-11-20 起并入 data/ 残留：此前 data/cnn_ume/exports 的 2026-07-31 导出文件躺了四个月无人发现（写入方改内存模式、删除逻辑只删刚读到的那一个、data/ 被 gitignore 挡住）
- 与 log_cleanup（03:17）错峰，避免同一时段两次全盘扫描

#### PG 大表保留期清理（`pg_retention_cleanup`）

- 默认 cron: `52 3 * * *`　|　worker 组: **m**
- 工作流脚本: `services/cleanup/pg_retention.py → run_pg_retention_cleanup`

**功能**: 按用户确认的保留口径分批删除本机 PG 大表的历史行：ipran_ume 10 张 15 分钟原始表保留 35 天（看板默认 31 天 + 缓冲），cn_kpi 8 张 5 分钟原始表保留 90 天，ran_kpi.rnc_kpi_hourly 保留 30 天（看板只用 7 天）；本机 PG 是唯一权威库，删除不可恢复

**工作流与数据流**:

1. 每天 03:52 按代码内置规则扫描待删范围；PG_RETENTION_DRY_RUN=1 只统计不删除
1. 按每张表自己的 TEXT 时间格式生成 UTC 截断值（Metro_ring 是 ISO-T+00:00，其余是空格格式），并加 2000-01-01 同格式下界与整串格式正则；空串/脏值/另一种格式不会被误删
1. 按 ctid 每次最多删 5 万行、每表单次最多 100 万行；单表失败只记错误，不拖垮其他表

**维护要点**:

- PRTG 原始采样 30 天、5m/1h 聚合 180/400 天由 prtg collector 自己的 prune 执行，ipt_power 快照 3 天由 ipt_power_collector 自己执行，本任务不重复删
- 本任务只删 RULES 显式列出的表；表/时间列缺失直接记失败，不猜测、不建表
- DELETE 只释放页给复用，磁盘真正变小还要低峰 VACUUM/REINDEX 或 pg_repack；本任务不自动 VACUUM FULL
- 新增/调整保留期必须同时核对页面最大回溯窗口、帮助文案与 tests/test_pg_retention.py

#### TTs and MTTR 报表生成（`tt_mttr_report_generate`）

- 默认 cron: `20 7 * * *`　|　worker 组: **m**
- 工作流脚本: `services/tt/tt_mttr_report.py → run_tt_mttr_report`

**功能**: 从最新一份 Site Down hourly Report 生成 TTs and MTTR (Hour) 月粒度工作簿，供邮件报告页「TTs and MTTR」页签下载

**工作流与数据流**:

1. 每天 07:20 读 data/eflow/tt_reports 下最新的 hourly Report（Processed Data 页）
1. 筛出有 WO 的工单进 Raw Data，再按「告警发生→告警清除历时 < 48 小时 + Site Category 非空 + 告警月份 ≥ 2026-01」进 ZTE 页
1. Summary 页用 COUNTIFS/AVERAGEIFS 公式分月统计 P1~P4 的 TTs 与 MTTR，并插 4 张组合图（柱=TTs、青线=MTTR、红线=SLA 目标）
1. 产物文件名带时间戳，同目录只保留最新 1 份：新报告写出后自动删掉旧的

**维护要点**:

- SLA 达成一律按「告警发生 → 告警清除」的实际历时算，不看源表的 SLA Time 目标列（那是目标值不是耗时）
- 未填 Ticket Severity 的工单单列 N/A 块统计，不出图（无 SLA 目标），否则这部分工单会被静默丢掉
- MTTR 纵轴上限交给 Excel 自动缩放：超标月份（如 P1 2026-05 的 16.37h）不能被裁掉
- 口径改动前先跑一次并把 Summary 与 pandas 独立复算对拍；产物不在 _cleanup_old_tt_reports 的清理名单里，靠本任务自己的 KEEP_FILES 控制体积

#### RAN 用户身份清单（VoLTE/N78）（`gp_ran_user_sync`）

- 默认 cron: `20 13 * * *`　|　worker 组: **g**
- 工作流脚本: `services/gp_ran/gp_ran_sync.py → run_gp_ran_user_sync`

**功能**: 经 control1 两跳 SSH 到 RAN Greenplum，以 gpadmin 跑 psql，取最近 7 个完整 UTC 日的 VoLTE / N78 去重 IMSI 清单，落成 CSV 并记录计数；全程只读，数仓侧不落盘

**工作流与数据流**:

1. 每天 13:20 UTC 连 control1（10.100.29.12:22），在它上面开一条 direct-tcpip 通道转发到数据库主节点 193.168.0.6:22
1. 主节点上 sudo -S → su - gpadmin → psql（库 netmaxdb），SQL 以 base64 传输避开三层 shell 的引号嵌套
1. 窗口取 [今天-7, 今天) 的完整 UTC 日，不含仍在累积的当天；两个口径各跑一次 COPY ... TO STDOUT WITH (FORMAT csv, HEADER true)
1. CSV 原子写入 backend/data/gp_ran/（volte_起_止.csv / n78_起_止.csv），旁路 sqlite 只记计数与路径，只读守卫拒绝任何写语句与 TO PROGRAM

**维护要点**:

- 口令在「设置 → 凭据管理」的 gp_ran_control 分组；gp_ran_master 留空即自动复用同一口令，不要抄成第二份
- cron 定在 13:20 UTC 是因为实测数仓落库延迟约 10.5 小时（16:11 UTC 时最新记录才 05:44 UTC），「昨天」要到约 10:30 UTC 才完整；提前跑会静默少一天
- D023 是 IMSI（618=利比里亚 MCC，15 位）不是电话号码；要 MSISDN 必须另找关联表，别把这份清单当可拨打号码交付
- 明细里 85% 的 D023 为空，SQL 已加 D023 <> '' 排掉；现场人工语句没有这一条，照抄会多出一个空值
- 现场给的 volte 语句缺括号：C031=1 OR C032=1 OR C033=1 AND 时间窗 会被解析成时间窗只管 C033，等于全历史。本任务已补括号，**不要改回去**（VoLTE 覆盖 98% 属预期，需求方 2026-10-19 确认）
- 这套 psql 是 9.4 / Greenplum 6，不认 --csv（那是 PG 12 才有的）；CSV 必须由 COPY ... TO STDOUT 产出
- L_T216 按 D027 做 12 小时一个分区，最早分区约 62 天前，窗口天数（GP_RAN_WINDOW_DAYS，默认 7）超过就没有数据了
- 换机房只改环境变量 GP_RAN_CONTROL_HOST / GP_RAN_MASTER_HOST / GP_RAN_DB，不要改代码；主节点 IP 可在 control1 上 cat /home/gpadmin/paas_hosts_master.cc 查到
- 链路诊断：python -m backend.services.gp_ran.gp_ran_check --check（逐层打印两跳、sudo、psql、表与分区）

#### IPT 站点电源采集（`ipt_power_collect`）

- 默认 cron: `*/5 * * * *`　|　worker 组: **m**
- 工作流脚本: `services/ipt_data/ipt_power_collector.py → run_ipt_power_collect`

**功能**: 每 5 分钟从 IPT Digital Platform（RMS 能源监控平台，AWS 外网）采集：① filter-map 1 个请求刷全站（约 500 站）连接状态（该接口不含电源数值）；② /sites 分页一次性回填参考号/区域等站点属性；③ full_kpi 并发拉全站 popup 轻量 KPI（8 线程；上游健康时 32 线程实测 501 站 60s）→ **全站每 5 分钟一条快照**；④ full_shard 并发拉 diagram 完整明细分片轮采（3 线程，≤60 站/轮，约 20 分钟覆盖全站，关注站每轮必采）。供「站点电源查询」页展示与画历史曲线

**工作流与数据流**:

1. OIDC 隐式流登录（client_id=rubix-web，模拟 authorize → 登录表单 → 回调 fragment 取 access_token，缓存 1 小时自动续期，见 services/ipt_data/README.md）
1. POST /energy/sites/filter-map 全量刷新 ipt_power_sites（连接状态 online/offline；不含电源数值）
1. GET /energy/sites?query=&page=N&pageSize=100 分页回填 internal_reference / organization / cluster / priority / configuration（约 6 个请求，仅在有缺值且距上次 >1h 时执行）
1. diagram 明细池先起（后台）：关注站（watch_sites.json 的 sites）+ shard_cursor 环形游标分片站，3 线程并发
1. popup KPI 池前台跑：全站每站 GET /popup（8 线程，按 kpi_cursor 环形轮转，硬上限截断的站下轮续采），与 diagram 池同时进行；两池受整轮 240s 硬上限约束（2026-11-06 D 由 100s 放宽，*/5 周期 300s 留 60s；跑完即止，不增加瞬时压力）
1. 弹性（11-06 复盘）：cron */2 → */5 留出上游喘息窗口；整轮硬上限 100→240s 把空出的 200s 用起来，慢轮不再提前放弃尾部站；filter-map 增加 1 次短重试与「上轮站点清单」降级，瞬时抖动不再整轮判失败；连续 3 轮完全无法采集才告警，数据陈旧由 20 分钟巡检兜底
1. 弹性（11-05 复盘）：池内单请求 20s 超时（12s 会误杀「慢但会成功」的请求并形成超时风暴）+ popup 失败站在硬上限内补采一轮 + 单轮 popup 成功率 <25% 视为上游被压垮并计入退避；退避按连续失败 5/10/20 分钟（封顶 30），退避期整轮静默跳过、不发失败通知，任一轮成功自动清零
1. 合成落库：全站每轮各写一条快照（popup KPI 为底、有 diagram 的站覆盖明细列，source 记 popup/diagram；popup 行 raw 不落 JSON 控表体积，diagram 明细另存 ipt_power_site_detail 每站最新一条，已剥设备凭据）
1. 清理 3 天前旧快照（2026-12-29 由 7 天收紧到 3 天，页面时间窗同步收窄为 6h/24h/72h，已清理的历史补不回来）；运行结果写 ipt_power_meta.last_run，下一轮起点写 ipt_power_meta.shard_cursor

**维护要点**:

- ⚠ 采集范围由 backend/services/ipt_data/watch_sites.json 控制：sites = 关注站（站名 / 参考号 / site_id，每轮必采 diagram）；full_kpi = {"enabled": true, "workers": 8, "budget_s": 200} 全站 popup 层；full_shard = {"enabled": true, "max_sites": 60, "budget_s": 70} diagram 明细分片。**不要配 "*"**（旧语义 = 单轮全采 500 站 diagram，实测外推 ~185s 必然超时）
- 上游无批量电源接口（filter-map 无数值、events/recent 只有最近事件）；5 分钟全站分辨率 = 并发逐站拉 popup（2026-11-06 由 2 分钟降频，上游瞬时抖动不再判任务失败）（2026-11-04 32 线程实测 60.1s / 0 错误）；11-05 复盘确认持续高并发会把上游拖出批量超时，现降为 8 线程 + kpi_cursor 环形游标续采，以单轮覆盖率换稳定，等效每站 5~15 分钟
- 凭据：环境变量 IPT_USERNAME / IPT_PASSWORD 优先，缺省读同目录 url.txt 头部「用户名：/密码：」两行；url.txt 含明文密码，已被 gitignore（url*.txt 规则）覆盖不会入库
- 密码模式（password grant）实测被拒（unauthorized_client），只有 rubix-web 允许授权码/隐式流 → 登录走表单模拟；若登录页结构变化，任务会报「登录页结构变化」
- 单站失败只计数不阻断本轮（popup 失败下轮自然重试，diagram 失败由游标下一轮补）；改采集器代码后需重启 m 组 worker，只改 watch_sites.json 不用重启
- 快照保留 3 天（RETENTION_DAYS，2026-12-29 由 7 天收紧；页面时间窗与接口上限同步收到 72h，7d 档已下线），表按 (site_id, snap_time) 主键去重；太阳能口径：solarSets 与 rectifiers 的 solarPower 是同一份镜像值取 max，无太阳能设备 solar_available=0 显示「-」，夜间 0 W 属正常
- 消费方：?page=ipt_power（站点电源查询页，左 3/5 地图 + 右 2/5 清单表）；「立即刷新」按钮走 routers/ipt_power.py 的 /refresh 实时直查，与本任务共用登录缓存

#### RAN 网元管理表同步（`ran_element_management_sync`）

- 默认 cron: `0 23 * * *`　|　worker 组: **u**
- 工作流脚本: `services/RANElementManagement/ran_element_management_service.py → run_ran_element_management_sync`

**功能**: 每天 23:00 从 RAN UME（10.100.28.27:28001）RNM「网元管理」表格所用的唯一数据接口 GET /api/res/v1/ranmes 拉全量网元清单（实测 934 行 / 15 字段：ITBBU 812、SDR 111、MRNC 10、MEC 1），写入 PostgreSQL 的 app schema：当前全量表 + 每日快照 + 同步日志

**工作流与数据流**:

1. 取数口径来自 backend/services/RANElementManagement/url.txt 的浏览器抓包：1080 行 cURL 里只有第 852 行这条 /api/res/v1/ranmes?queryDn=model:subnetwork&operation=operation.rem.rnm.tools&includeAttr=... 是真正的表格数据接口，其余都是门户静态资源 / 登录刷新 / WebSocket
1. 鉴权走项目统一的 auth_manager.get_auth(HOST, PORT, user, pwd, probe=...) + credential_store 的 zte_ume 凭据组；probe 必须打本业务接口（不是登录首页），共享 auth_cache 会话失效才会被识别并自动重登；不硬编码抓包里的 Z-AUTH-CODE-28001 / forgerydefense 等会过期的 Cookie
1. 拿到 200 后解析 JSON 数组，按 15 个字段归一（nbiIdDn 是数组需 join，connectionState / virtualizationId 转整数），每行另存原始 raw_json
1. 低于 RAN_EM_MIN_ROWS（默认 100 行）直接判失败且不写库 —— 防止上游只返回残片时把 934 行的好数据覆盖掉；401/403 触发一次强制重登后重试
1. PG 写入在显式 BEGIN/COMMIT/ROLLBACK 事务内完成：先删当日快照再整批插入 app.ran_element_management_daily（主键 snapshot_date + ne_id，同日重跑幂等），再按 ne_id upsert 进 app.ran_element_management 当前全量表并删除 fetched_at 不等于本轮的陈旧行，最后写 app.ran_element_management_sync_log

**维护要点**:

- ⚠ 归 u 组的硬理由：与 ran_ume_daily / cm_data_sync 共用同一台 UME、同一个 zte_ume 账号、同一份 auth_cache 会话，并发登录会互踢；23:00 与组内其它任务错峰，单轮实测 <1s。新增任务必须同时在 worker_watchdog.py 的 GROUP_TASK_MAP 登记，否则队列 pending 无人认领直到超时
- ⚠ 只取 /api/res/v1/ranmes 这一个接口。抓包里另有 10 个 /api/rncmoaction/v1/rnc/<uuid> 详情请求，响应含 ommFtpPasswd / ommFtpUser / ommSecretKeyId 等设备凭据，既不是表格可见列也不应入库
- PG 的 get_raw_connection() 是 autocommit 且游标会把 ? 转成 %s，所以事务必须显式 BEGIN/COMMIT；失败时整批 ROLLBACK，不会留下半张表
- 表结构由服务内 DDL 幂等创建（CREATE TABLE IF NOT EXISTS），无需 Alembic 迁移；改字段映射 FIELDS 时要同步改 DDL 与索引
- 排障顺序：先看 app.ran_element_management_sync_log 的 status / error，再看任务执行日志；rows 突然变少查是否被执行日志里的行数下限拦住；会话问题去「系统设置 → 凭据」测 zte_ume

#### RAN KPI 15分钟同步（`ran_kpi_15mins_sync`）

- 默认 cron: `6,21,36,51 * * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran_kpi_assurance/ran_kpi_15mins_service.py → run_ran_kpi_15mins_sync`

**功能**: 每 15 分钟从 RAN UME 取 2G/3G/4G/5G 四个 NOC Platform 模板（*_NW_KPI_Monitor_NOC_Platform）的 15 分钟粒度 KPI，查询条件 Object Group = all（全网汇总，payload filterlayer="all" + grouplayer="all"）、gr=900；导出 xlsx 后解析成长表，API upsert 进远端 ran_kpi_daily.sqlite3 的 ran_kpi_15mins，供「RAN KPI 15分钟」看板四个页签做 Day0/Day1/Day7 叠画

**工作流与数据流**:

1. 登录 RAN UME（auth_manager + credential_store 的 zte_ume 共享会话）
1. 每个制式先 GET /api/pm-model/v1/templates/detail?id=<模板id> 取指标清单（不把列名写死在代码里，模板加指标下一轮自动跟随）
1. 按制式并发创建 history 查询（gr=900、filterlayer=all、grouplayer=all），轮询到完成再导出 xlsx
1. 解析成 (tech, metric_key, begin_time) 为主键的长表，DbWriterClient.write_data(mode="upsert") 写入 ran_kpi_daily.sqlite3.ran_kpi_15mins

**维护要点**:

- ⚠ 首轮/表里没有水位时回补 8 天（Day7 需要）；之后每轮从「最新数据 − 3 小时」起（RAN_KPI_15M_OVERLAP_HOURS 可调），最多回看 8 天，历史靠 upsert 累积。要强制全量回补：run_ran_kpi_15mins_sync(full_backfill=True) 或 RAN_KPI_15M_FULL=1
- ⚠ Object Group = all 不是某个 rangroup：filterlayer="group" + 空 uilocations 会被 UME 拒绝（0001610001 object information can't be empty），必须用 filterlayer="all"
- ⚠ 归 u 组：与其它 RAN UME 任务共用同一个 zte_ume 账号与会话，并发登录会互踢；15 分钟节拍，单轮实测约 4.5 分钟（4 个制式，含 5G 24 个指标）
- ⚠ 导出 0 行视为空态跳过、不计失败（与 cnn_kpi_sync_5mins 同约定）
- 页面消费方：?page=ran_kpi_15mins（routers/ran_kpi_15mins.py + services/ran_kpi_assurance/ran_kpi_15mins_service.py 读取侧）

#### RNC KPI 小时同步（`rnc_kpi_hourly_sync`）

- 默认 cron: `27 * * * *`　|　worker 组: **u**
- 工作流脚本: `services/ran_kpi_assurance/RNC_KPI_15mins_service.py → run_rnc_kpi_hourly_sync`

**功能**: 每小时 :27 从 RAN UME 取 MRNC 的 CPU / DSP / USP / EGPB 四个 NOC Platform 模板：Object Scope = ALL（filterlayer="all"），Object Group 取模板默认最细对象层（grouplayer 原样沿用），粒度 gr=3600（1 小时）。导出 xlsx 后按物理对象解析成长表，API upsert 进远端 ran_kpi_daily.sqlite3 的 rnc_kpi_hourly，供「RAN KPI 15分钟」看板的 CPU / DSP / USP / EGPB 四个页签画最近 7 天、按 BSC/RNC 分线的图

**工作流与数据流**:

1. 登录 RAN UME（auth_manager + credential_store 的 zte_ume 共享会话）
1. 每个类别先 GET /api/pm-model/v1/templates/detail?id=<模板id> 取模板指标与默认 grouplayer；模板 id：CPU 1638004472779 / DSP 1638004472780 / USP 1638004472781 / EGPB 1638004472782
1. 4 个模板并行创建 history 查询（gr=3600、filterlayer=all、grouplayer=模板默认），轮询完成后导出 xlsx
1. 按导出表头匹配模板指标，把每个物理对象每小时的多指标值解析成 (category, object_key, metric_key, begin_time) 为主键的长表；写库串行分批 upsert 到 ran_kpi_daily.sqlite3.rnc_kpi_hourly

**维护要点**:

- ⚠ 首轮/无水位回补 7 天（RNC_KPI_HOURLY_LOOKBACK_DAYS 可调）；之后每轮从「最新 end_time − 3 小时」起（RNC_KPI_HOURLY_OVERLAP_HOURS 可调），最多回看 7 天。强制全量：run_rnc_kpi_hourly_sync(full_backfill=True) 或 RNC_KPI_HOURLY_FULL=1
- ⚠ Object Group 不要改成 all：本看板要按 BSC/RNC 分线，模板默认最细对象层才能返回 CPU/DSP/单元/端口明细；实测 2026-12-24 七天导出 CPU 36,015 / DSP 85,248 / USP 13,776 / EGPB 47,642 行
- ⚠ 是 1 小时粒度（gr=3600），模块名带 15mins 只是沿用需求文件名，表名是 rnc_kpi_hourly；百分比指标 datatypeshow 7/8 的导出值是 0~1 比例
- ⚠ 归 u 组：与其它 RAN UME 任务共用 zte_ume 单账号会话，同组串行避免互踢；cron :27 错开 RAN 15 分钟与 CN 小时任务。新增任务必须同时在 worker_watchdog.py 的 GROUP_TASK_MAP 登记
- 页面消费方：?page=ran_kpi_15mins 的 CPU / DSP / USP / EGPB 页签（routers/ran_kpi_15mins.py → ran_kpi_15mins_service.py → RNC_KPI_15mins_service.py）；每张卡按 BSC/RNC 分线显示最近 7 天，同一 RNC 下多个对象按指标名 Max/Peak 取最大、其余取平均

#### NGI 工参与覆盖数据同步（`ngi_param_coverage_sync`）

- 默认 cron: `0 2 * * sun`　|　worker 组: **u**
- 工作流脚本: `services/ngi_data/ngi_sync_service.py → run_ngi_param_coverage_sync`

**功能**: 每周日 02:00 从 NGI 规划平台（10.100.29.17:28001）导出两类数据写入 PostgreSQL：LTE/NR 工参（8 227 + 101 个小区）与覆盖评估的 50 m 网格（178 370 个格点）

**工作流与数据流**:

1. 登录 NGI 规划平台：auth_manager.get_auth + credential_store 的 ngi 凭据组（与 RAN UME 的 zte_ume 是两台设备、账号不通用），登录协议同为 uportal/oauth2 的 RSA 口令 + Z-AUTH-CODE
1. 工参：GET /api/ngi-common-service-ms/v1/projectParamFiles?exportType=1,0 取 ProjectData.zip；工作簿表头是 3 行（中文说明 / 英文说明 / 字段名），丢弃前两行、第 3 行作表头，数据从第 4 行起
1. SectorID 生成：同一站点 + 同一中心频点的小区按 Azimuth 升序编号。LTE 只补空值（实测 7 054 行）、已有值原样保留；NR 工参没有这一列，按 gNodeBID + DLCenterFrequency 整列生成；sector_source 记 file / derived
1. 覆盖：GET taskmanager/gettasklogbytaskid?taskid=1647 取最新一次评估任务的 taskLogId → POST commonGis/getLayerFiles 拿图层 hash 与 legend → POST MapServerService/exportMap(CSV) → exportMapChecking 轮询 → downloadExportMapFile 下载 CSV.zip
1. 落库（显式 BEGIN/COMMIT 事务）：工参按 cell_uid upsert 进 app.ngi_lte_cell_param / app.ngi_nr_cell_param 并清理本轮未出现的旧小区；网格按 kpi 先删后插进 app.ngi_coverage_grid；两阶段各写一条 app.ngi_sync_log

**维护要点**:

- ⚠ 覆盖导出的 exportMap 必须原样回传 getLayerFiles 返回的 legend（name/showtitle/range 七段）。只给 taskID + renderType + layerName + colDes 时服务端照样返回令牌，但作业永远停在 processing（2026-11-24 实测 4 个作业 30 分钟未完成）；带上 legend 后 4 次轮询约 15 秒完成
- ⚠ 下载走 downloadExportMapFile（表单 {mapType, params: 令牌}），不是 exportMapChecking；文件名固定 CSV.zip，前端 gis3d.js 的 saveFile() 里就是这么调用的
- ⚠ 行数下限：NGI_MIN_LTE_ROWS=5000 / NGI_MIN_NR_ROWS=50 / NGI_MIN_GRID_ROWS=50000，低于下限直接判失败且不写库，避免上游残片整表覆盖上一周的好数据
- ⚠ 归 u 组：属 RAN 侧取数域，与 02:00 的 ran_ume_daily 同档排队；本任务用独立主机与独立凭据组，与 UME 会话无交集，不会互踢。新增任务必须同时在 worker_watchdog.py 的 GROUP_TASK_MAP 登记
- 表结构由服务内 DDL 幂等创建（CREATE TABLE IF NOT EXISTS），无需 Alembic；改 ngi_store.FIELDS 映射时要同步改 DDL 与索引，tests/test_ngi_param.py 会比对两边
- 排障顺序：先看 app.ngi_sync_log（status / message / detail，覆盖那条还带 task_log_id 与 run_id），再看任务执行日志；会话问题到「设置 → 凭据」测 ngi 分组

#### 综合评估（200 米）图层生成（`ngi_composite_build`）

- 默认 cron: `0 4 * * sun`　|　worker 组: **u**
- 工作流脚本: `services/ngi_data/ngi_composite.py → run_ngi_composite`

**功能**: 每周日 04:00 读 PostgreSQL 里的 NGI 覆盖网格与工参表，与预先汇总好的 HRSL 人口合成到 200 m 方格，重新生成位置页「综合评估（200 米）」图层（PNG + 元数据 + 点击弹窗用的逐格数据）

**工作流与数据流**:

1. 只读 SELECT：app.ngi_coverage_grid（kpi=LTE_RSRP 的 50 m 格点：中心经纬度 / RSRP 档位 / 样本数）与 app.ngi_lte_cell_param / ngi_nr_cell_param / ngi_2g_cells / ngi_3g_cells（站点坐标；2G/3G 表不存在就当 0 站）
1. 人口不重算：读 data/composite/pop_hrsl_200m.npz（Meta HRSL 已汇总到同一 200 m 网格，并用国界裁掉邻国；一次性离线生成，原始 2.6 GB tif 不进项目）
1. 统一落到 UTM 29N（EPSG:32629）的 200 m 方格（ix = floor(E/200)、iy = floor(N/200)）：覆盖取样本加权平均 RSRP（≥ -95 好 / -105~-95 一般 / < -105 弱），用户取样本数（p50 / p90 分位分低中高），站点取到最近站点距离（≤ 500 m 近 / ≤ 2 km 中 / 更远）与 1 km 内站点数，人口按有人格的分位分档
1. 按优先级给综合标签：无数据但有人 → 无数据（人口不高）→ 覆盖缺口 → 容量风险 → 拓展用户（促销）→ 正常；样本 < 10 的格只标「低可信」不隐藏
1. 写 composite_200m.png / composite_200m.json / composite_200m_cells.bin 到 frontend/public/layers 与 _fe_dist/layers（先写 tmp 再 os.replace 原子替换，bin 先于 png / json，写入即生效、无需 build 或重启），另落 data/composite/cells.csv.gz 明细

**维护要点**:

- ⚠ 「用户」指覆盖采样点数，不是真实用户数；图例与弹窗里都已注明
- ⚠ 守卫：有样本的格 < 5000 或人口合计 < 100 万视为数据异常，直接判失败、不覆盖现有图层，避免空数据把好图换掉
- ⚠ 归 u 组：必须排在周日 02:00 的 ngi_param_coverage_sync 之后（先同步再出图），cron 晚两小时 + 同组串行保证；不访问外部系统、不需要凭据。新增任务必须同时在 worker_watchdog.py 的 GROUP_TASK_MAP 登记
- 依赖 numpy / scipy / Pillow（requirements 已有），UTM 换算自实现（不依赖 pyproj）；人口文件缺失会直接报错而不是出一张没有人口的图
- 手动运行：cd apps/my_app && python -m backend.services.ngi_data.ngi_composite（读 PG，写同样的输出）；`--selftest` 只做 UTM 往返自检，`--source files --input-dir X --out-dir Y` 可离线复现
- 排障：先看任务执行日志里的异常信息；浏览器里图层没更新时先确认 _fe_dist/layers/composite_200m.json 的 built_at，再刷新页面（json 与 bin 按 built_at 缓存）

#### MW/IPRAN/DWDM 链路日利用率与流量日报（`transmission_link_daily_email`）

- 默认 cron: `0 8 * * *`　|　worker 组: **m**
- 工作流脚本: `services/transmission_link_report/task.py → run_transmission_link_daily_email`

**功能**: 每天早上 08:00（UTC）生成 MW / IPRAN / DWDM 指定 41 条链路最近 7 个完整自然日（截止昨天）的 UNIFIED_EXCEL_V1 报告，经统一 OWA 通道发送邮件；没有数据的链路保留整行、数值列留空（不是 0）。Excel 内所有可见文字（表名/标题/列头/状态/说明）全部为英文，不出现中文；邮件正文也是英文。

**工作流与数据流**:

1. MW：只读 app.mw_ume_bw_ultilazation（UME 日 KPI，当天最大值），按 ME/Neighbor ME 站名对匹配清单（含固定别名 Samay/Sammy、Nrokwia/Nwrokia、Gbanken/Gbaken、Gbarnga2/Gbarnga）；同一物理链路有 A→B/B→A 两条反向行，优先按 zte_mw_links 的 A→B 方向只取单向（无方向记录时取 7 天累计 TX 较大端为主发送方向）
1. IPRAN：只读 ipran_ume 的 15 分钟 KPI 表（IPRAN_ALL_me_15mins 为主，合并 Metro_ring 等重叠表），端口映射取当前 UME IPRAN 拓扑折叠边；每天 96 个采样点，峰值=当天最大、日均=当天 96 个采样算术平均；TX=源→宿，RX=宿→源；折叠边每时刻取组内最忙端口；R.I.A-Luwein 是按旧站点表 Luwein(Bokaytown) 推断的别名（待确认）
1. DWDM：当前只有收/发光功率(dBm)，没有流量/利用率 KPI；全部留空并逐条说明，不拿光功率冒充利用率
1. 输出：41 条清单全部保留在工作簿的 Utilization Overview / Traffic Overview / MW Daily Detail / IPRAN Daily Detail / Link List / Notes 六个英文 sheet（UNIFIED_EXCEL_V1 标题/副标题/表头/#2F5496 底纹/斑马纹/边框/冻结/筛选）；没有数据的数值列保持空白；**工作簿全部可见文字必须为英文，测试有 CJK 扫描守卫**
1. 发信：附件落盘 data/transmission_link_report/<截止日>/，走 email_reports/owa_mail_report.py（EWS）；收件人在 Settings → 邮件收件人 → MW/IPRAN/DWDM 链路日利用率与流量日报维护，默认主送 dong.xinmin@zte.com.cn，改后最迟 30 秒生效，无需重启

**维护要点**:

- ⚠ 清单与别名固定文件是 backend/services/transmission_link_report/catalog.py（41 条：MW 15/可从 UME KPI 出 13、IPRAN 15/可出 9（含 1 条别名待确认）、DWDM 11/全部只有光功率）；缺失项在 catalog 中 kind 以 _missing 结尾，表格自动保留空白行
- ⚠ MW 的 Gbarnga-Palala、Cocopa-Kpein2、Buchanan2-Zardun、Botota-Samay 在 MW 拓扑页因 zte_mw_links IP 清单与 KPI 行 IP 对不上会显示无 KPI；本任务直接按 UME KPI 站名对取数（原始行存在且 7 天完整），不要误删这 4 条；Nwrokia-Gbanken 不在当前物理链路清单但 KPI 有数
- ⚠ 数据为空保护：MW 可输出 0 条或 IPRAN 可输出 0 条时整轮失败、不发空表（业务偶发缺某几条时仍照常发送，缺失行留空）；pytest 中 _send_email 直接断言禁止真实发信（A0 副作用闸门）
- ⚠ 调度/分组：task_id=transmission_link_daily_email，默认 cron 0 8 * * *（服务器/UTC 08:00），归 m 组（只读库/拓扑 + EWS，不占上游采集会话）；上线后需重启后端让注册表重载，并在任务管理页确认生效 cron（task_schedule_config 可覆盖默认值）
- 手工核对：cd apps/my_app && python -m backend.services.transmission_link_report.task --end-date YYYY-MM-DD --no-send（只生成 data/transmission_link_report/<end-date>/ 附件，不发信）；发信失败按任务系统重试 + email_recovery daily 策略补发（已登记 EWS_DEFERRABLE_IDS / _TASK_DISPATCH）
- ⚠ 2026-12-15 用户明确要求：**Excel 里全部英文、不要出现中文**。sheet 名/标题/副标题/列名/状态/匹配级别/备注/说明和邮件正文都写成英文；catalog 的中文只能留在源码注释/docstring；改动后跑 tests/test_transmission_link_report.py 的 CJK 扫描守卫

### 3.4 可靠性机制（超时 / 重试 / 自愈）

| 机制 | 说明 |
| --- | --- |
| **僵尸 running 回收** | 无 per-task 超时（设计缺口）。worker 每 300s 扫描：running 超 30 分钟（STALE_RUNNING_SECONDS）且 PID 已死亡的记录按失败回收。 |
| **失败自动重试** | auto_retry_failed 每 10 分钟扫描：失败任务先判断数据缺口是否已被后续成功执行补上，未补上且未超 MAX_ATTEMPTS=2 才重投；超过 24h 硬上限直接放弃。 |
| **漏跑补投** | 时效窗口内应触发却完全没有执行记录的任务自动补投一次（MISS_GRACE_MIN=15 宽限；邮件类默认排除，由 EWS 补发机制负责）。 |
| **陈旧 pending 过期** | pending 超 6 小时无人认领（典型原因：漏登记 worker 分组）会被置 failed 并补写执行日志，释放被它占住的单飞名额，让下一次调度能正常入队（否则一条陈旧记录会挡住该任务之后的每一次调度）。 |
| **失败通知** | 任务失败经微信 + 邮件双通道告警（services/weixin_notifier.py 支持 openclaw/wecom/serverchan/pushplus）。 |
| **漏跑/停摆主动告警** | db_freshness_check 每小时算五类健康异常（未归组 / 超出周期无执行记录 / 队列滞留 / 上次成功后逾期无新成功 / 执行成功但持续零产出），由 services/task/task_health_alert.py 按「新异常通知一次、恢复通知一次、持续超 24h 再提一次」推微信+邮件，不必等看板没数据了才人工发现（2026-09-18 上线；「成功但零产出」2026-11-06 补，起因是 vmax_multi_data_sync 连续 34 天 rows=0 却每轮 success=1，旧四类全都覆盖不到）。 |
| **进程自愈** | backend_watchdog / worker_watchdog 托管进程：端口探活、崩溃退避重拉（backend 连崩 10 次降级为每 5 分钟慢速重试、不再放弃；worker 仍是连崩 10 次摘除不再拉起）；心跳 log/heartbeat_*.json 超 3 分钟未更新判定 hung 强杀重拉。 |
| **保留期** | task_queue 与 task_execution_log 保留 7 天（task_runner.py / worker.py 自动清理，可用环境变量 TASK_LOG_RETENTION_DAYS 调整），无需手工。 |

### 3.5 任务维护指南

**改排程（cron）** 「任务管理 → 排程」弹窗修改，写入主库 task_schedule_config 表，立即生效、重启不丢；无需改代码。

**改业务参数** 「系统设置 → 任务配置」页签（注意在系统设置里，不在任务管理页）。优先级：环境变量 > 配置文件 > 默认值。

**改上游账号口令** 「系统设置 → 凭据」选分组更新，点「测试连接」验证（凭据明文存于 db/app.db 的 credentials 表，缓存 30s）。

**改收件人** 「系统设置 → 邮件收件人」分组编辑，可重置默认；改完对所有 kpi_* / *_email 任务生效。

**手动执行 / 停止** 任务管理页「执行」立即投递一次、「停止」中断长任务。验证新排程/新脚本后应先手动跑一次看执行历史。

**新增一个任务** ① task_registry.py 的 TASK_SPECS 追加声明（task_id/name/cron/loader）；② worker_watchdog.py 的 GROUP_TASK_MAP 登记分组（漏了永远 pending，已四次踩坑；tests/test_worker_group_coverage.py 交叉校验 task_id 覆盖与两处组集合一致）；新建组则必须同步 GROUP_TASK_MAP 键与 start_hidden.ps1 的 MY_APP_WORKER_GROUPS、$groups 两处（restart_workers.py 的 ALL_GROUPS 自动取自 GROUP_TASK_MAP）；③ 业务函数放 backend/services/ 且抛异常不吞；④ stop.bat → start.bat 重启加载注册表（只改分组清单则 python restart_workers.py --mode watchdog --force，**要管理员权限**）；⑤ 手动执行验证并更新文档（04-task-system.md 清单与本帮助数据 helpTaskDocs.ts，改完跑 npm run docs）。

**改工作流脚本** 脚本都在 backend/services/ 下（任务清单有对应路径）。改动时注意：① 别改历史拼写名（packet_lost、battary_kpi_fetch、ultilazation 等，多处按字符串引用）；② 动态采集表不进 Alembic；③ 同步更新 task_registry.md / WORKER.md / 本帮助数据（frontend/src/pages/helpTaskDocs.ts）。

**任务卡 pending / failed 排查顺序** ① pending 不动 → 查是否漏分组；② failed → log/worker_runtime*.log（每组 worker 一个文件）找 task_id 堆栈 → 凭据「测试连接」；③ 数据停更 → db_freshness_check 的执行历史有调用链。

### 3.6 上游不可用时怎么表现

| 上游异常 | 表现 | 自愈手段 |
| --- | --- | --- |
| eFlow / 各 UME 会话被踢 | 该组任务连续 failed | auto_retry_failed 每 10 分钟重试；凭据「测试连接」验证账号 |
| Exchange (EWS) 挂了 | 邮件任务延后、报表漏发 | email_recovery 每 10 分钟探测，恢复后按各任务时效窗口自动补发（过期丢弃） |
| 远程主机不可达 | 写库/上传失败、新鲜度巡检告警 | db_freshness_check 输出调用链与检查方向；查「系统设置 → 远程主机」连通性 |
| FineBI 文件被占用 | （历史问题）取数失败 | 已改为版本化文件 + current.json 指针，被打开也不会失败 |
| CN EMS 服务端清理原始文件 | 当日 KPI 缺失 | ems_kpi_cache_sync 每 15 分钟增量缓存抢在清理前保住数据 |

---

## 4. 页面指南

所有页面可用 `?page=<key>` 直链打开，例如 `http://<host>/myapp/?page=battery`；或右键菜单项「在新标签页打开」。标注 iframe 的页面实际界面在 `frontend/public/*.html`，样式与 React 页面略有差异。

### 4.1 任务与数据

#### 任务管理（`sync`）

全站控制中心：查看所有定时同步/采集任务的状态与排程，手动执行、停止、启停、修改 cron 排程，查看执行历史与按天失败聚合。详见本页「任务管理详解」。

- 数据没更新时第一个打开这里：点统计卡即筛选，用「失败聚合」排查昨天夜里哪些任务挂了
- 单任务「排程」弹窗修改 cron（写入 task_schedule_config，持久化，重启不丢）
- 「统一开关」一键启用/禁用全部任务；**你手动关掉的任务会被跳过**，卡片上标「手动停止」，要重开请单独点它的开关
- 「全局历史」跨任务检索执行记录；任务完成后语音播报可在本页开关
- **六张状态卡、开关计数、分组数、失败横幅与「失败聚合」的数字都能悬浮问怎么算**（2026-11-05）：状态卡按同一判定给每个任务归一桶（进行中看前端轮询的 /tasks/running，成功/失败只看**最新一条**执行记录，不是窗口内累计），所以五张卡之和等于「全部」；「统一开关」的 x/N 里分母是接口返回的全部任务行数（**含豁免与手动停止的**），与开关本身的判定刻意不同口径；「失败聚合」有硬截断 —— 接口 SQL 只取最近 200 条失败记录，取满时页面常驻提示，此时「共 N 次失败」是**至少** N 次

#### 任务报告文件（`email_reports`）

汇总四类任务产物并供下载：邮件发送的最新报告附件、FineBI FTP 报表、eFlow 规则检查结果、TTs and MTTR 月粒度报表。eFlow 页签底部列出**从 eFlow 获取的全部规则表**（TT 级别矫正规则 / 告警关联规则 / 推单·配置规则）与本次检查产物（级别矫正表 / 匹配报告）。

- 顶部页签切换类别，点文件名或「下载」保存；可设每类保留最近 N 份
- eFlow 页签三个「立即…」按钮分别手动触发对应任务：立即检查（TT 规则 + 匹配矫正）、收集告警规则、收集推单规则；触发后 3 秒自动刷新一次，任务慢时需手动再刷
- eFlow 页签底部表格：蓝色标签为规则表（TT 规则随每日 04:20 检查刷新；告警/推单规则原本每 3 天 23:59 刷新，可用上面的「收集…」按钮随时刷新），灰色为本次检查产物
- 「TTs and MTTR」页签的「立即生成」投一次 `tt_mttr_report_generate`（定时为每天 07:20，要更高频在任务管理页改排程），页面按文件生成时间轮询，出现更新的文件才提示「报告已生成」；口径：有 WO + 告警发生→告警清除历时 < 48 小时 + Site Category 非空 + 告警月份 ≥ 2026-01

#### 数据上传（`upload`）

拖拽 Excel/CSV 入库，并给出数据质量评分。

- 拖文件到上传区即可；上传后先看「问题面板 / 结论面板」再决定用不用这批数据
- 历史列表可手动刷新
- **上传结果里的行数 / 列数 / 质量分 / 问题数 / 耗时都能悬浮看算法**（2026-11-05）：质量分 = 100 −（问题数 ÷ 检查项数）× 100，检查项按**每列 5 项**写死而单列最多触发 4 项（离群值 / 空值率 / 单一值列 / 分布倾斜），所以分数下限 20、保留 1 位小数；空值率 >50% 记严重、>20% 记警告（互斥）；「质量问题 (N)」的 N 是后端 issues_summary 的长度，但接口**只下发前 10 条**，多于 10 条时清单上方会常驻说明差额（差额是没下发，不是丢了）

#### 表浏览器（`tables`）

表浏览器：不写 SQL 就能翻看任意表、看字段画像、导入导出，是最常用的兜底工具。

- 表下拉选表 → 分页浏览，关键字搜索防抖；导出 xlsx / CSV
- 列显隐可保存为视图模板（同一张表常看固定几列时先存模板）
- 「画像」页签查看字段级统计；支持 Excel/CSV 导入
- **列头漏斗可按列筛数据**（2026-11-11）：包含 / 等于 / 选值（全表去重后按频次取前 200 个高频值）/ 仅空值，由服务端执行，翻页与导出都跟随；已启用的筛选在表格上方常驻成标签，可单个关掉或一键清空。搜索与「包含 / 等于」都**不区分大小写**（PG 的 LIKE 本身大小写敏感，此前搜 `totota` 找不到 `Totota`），搜索词里的 `%` / `_` 按字面量处理。列头面板还能「隐藏此列」，与「自定义列」里的列名搜索（挑显示哪些列）是两回事
- **页头行列数、分页「共 N 条」与画像四张卡都可悬浮看口径**（2026-11-05）：页头行数是 `SELECT COUNT(*)` 的**全表**数，不受下面搜索影响；分页的 N 是**带搜索条件**的 COUNT(*)。默认搜索是全列 LIKE 且**最多只看前 200 列**（宽表超出部分不参与匹配）；**`master_site_db` 例外，搜索框只匹配 site_id 与 site_name**（2026-12-02），其它列要用列头漏斗。所以「搜出 0 行」不等于数据不存在；「画像」整块是**采样**结果 —— 后端 SQL 写死 `LIMIT 10000` 且无 ORDER BY（不是随机抽样），取满 1 万行时页面常驻提示；质量分 = 100 −（问题数 ÷ 列数×5）× 100，单列最多触发 4 项，因此分数下限是 20

#### 数据总览（`overview`）

数据库体检页：库内有多少张表、每张表多少行、Top10 规模排名。

- 「行数」列可排序；页面只读——只回答「数据在不在、大不大」
- **每个数字都能悬浮看算法**（2026-11-04）：四张卡的 ⓘ 讲算法、大数字挂气泡（`StatCard.explainText`），Top10 柱图与占比饼图标题也加了 ⓘ
- 两处口径此前被文档写错、已按 `backend/routers/system.py:96-128` 更正：**表总数并不排除 `_` 前缀的内部表**（旧文案说排除了）；**「核心表数」是前端数出来的**，接口不下发这个字段
- 「总行数」是**逐表 `SELECT COUNT(*)` 实测相加**（不是 `reltuples` 估计值），含内部表与归档表；而 Top10 排除 `_` 前缀 / `analysis_archive` / `uploaded_files`，且排序、截断都在前端做 —— 所以两张图相加必然小于页头总数，这是口径不同不是丢数
- 当前实跑 PG：表名带 `app.` 这类 schema 前缀，「不以 `_` 开头」的判据几乎恒为真，于是「核心表数 = 表总数」（实测两边都是 115），这句也写进了气泡，免得被当成 bug

### 4.2 监控看板

#### 实时告警看板（`alarm`）

全网当前活跃告警的综合视图：总量、级别、站点等多维统计与趋势。

- 点任意数字弹出可搜索的下钻明细表
- 「实时」数据来自 eFlow 活动告警（eflow_active_alarm 每分钟同步），并非秒级推送
- **区域画像与各类型条数都能悬浮看算法**（2026-11-04）：「N 条告警 ↗」点开是「逐行数得到的条数 + 其中 transmission_type=MW 的行数 + 唯一 site_id 的站点数」，并写明区域码不在 15 州清单里的行不计入任何区域；「告警类型 Top」的 ⓘ 说明类型名取 alarm_title 回落 codename、后端取前 10 而图上只画前 8，**前 8 条之和不等于告警总数**

#### alarmV2（`alarmV2`）

高密度实时告警控制台 V2（?page=alarmV2，与旧 ?page=alarm 并存）：单行 KPI、多维快捷过滤、表头逐列过滤、全局搜索，支持键盘 j/k 或方向键移动焦点行、Enter 打开右侧原始记录/指标快照抽屉、Esc 关闭，以及多选后批量确认或解决。

- 数据源为 realtime_alarm 当前活动告警快照（eflow_active_alarm 定时同步）；KPI 始终反映全量快照，不受下方筛选影响。
- ACK / RESOLVED 是 alert_triage 表中的人工处置状态，不回写 eFlow，也不代表上游告警已清除或 TT 已关闭；已解决不能回退为已确认。
- 后端单次最多处置 500 条；全选超过上限时前端自动按 500 条顺序分片，后续分片失败会明确显示「已成功 N / 剩余 M」并保留未处理项为选中态。
- 严重度四档显示：Critical→CRITICAL、Major→HIGH、Minor/Warning→MEDIUM、Event/其他→LOW；抽屉保留上游原始级别和原始字段。
- 表格行高 28px；搜索按空白拆词、所有词跨列命中，逐列过滤为包含匹配，与快捷过滤全部 AND。
- 配色跟随项目深浅主题：浅色为雾蓝灰玻璃 + 深青，深色为深空蓝 + 电光青；表格、抽屉、复选框与滚动条同步适配。
- 自动刷新档位 60 秒，已登记原地刷新：只静默重拉快照，保留筛选、选中与焦点。

#### TT&WO 看板（`ttwo`）

故障工单（TT）与工作单（WO）的处理量、时效、积压趋势分析。TT 统计的三个维度（工单严重度 / SLA 状态 / 工单状态）都用数字卡片，点卡片下钻；MTTR 趋势按 Ticket Severity（P1/P2/P3/P4）拆成 4 张图，每张图是「柱 = TT 数量 + 线 = MTTR」双轴，并用页签切 日 / 周 / 月 三档粒度。默认时间窗近 30 天。

- 下拉 + 分段控件 + 日期区间组合筛选，点卡片或图上的点下钻明细；默认时间窗为近 30 天（周/月粒度在 7 天里只剩一两个桶，看不出趋势）
- 「全部归属」可切 ZTE / 3rd：WO 编号非空 = ZTE（我方派单），为空 = 3rd（第三方处理）
- 「高级过滤」按钮展开站点维度筛选（区域/省县/网络制式/站点类型/VIP/TRM/主管/FME/供电方式/供电厂商/站点等级），选项来自站点表
- TT 统计卡片上的占比，分母是**该维度自身**的合计（看这一个维度内部的构成），不是 TT 总数
- **每个数字都能悬浮看算法**（2026-11-03）：严重度 / SLA 状态两组数字卡片里，鼠标停在大数字或占比上会给出「这一格是多少 ÷ 本维度可见合计、占比是**前端按本页返回值现算**（接口不下发 pct）、当前筛选范围（时间窗 / 区域 / Owner / 高级过滤）、点下去下钻哪些行」；标题旁的「TT 总数 / WO 总数 / WO 编号(唯一)」三个徽标同样可悬浮，并写明各自取自接口的 `summary.tt_total` / `wo_total` / `wo_no_count`。**WO 编号(唯一) 是 TT 行上非空 wo_no 的去重数**，与 WO 总数（WO 表行数）不是一回事，两个数对不上是正常现象
- Unknown 不进严重度与 SLA 两个维度：空值、字面 unknown 与历史误拼 unkonw 都被后端剔除，所以各卡片之和可能**小于** TT 总数 —— 这不是丢数
- MTTR 趋势上方页签切 日/周/月：三档一次加载，切换即时；周上的 TT 数量就是该周 7 个日点的合并，可互相印证
- 每张 MTTR 图是双轴：柱子是「该时段该级别的 TT 单数」（左轴），折线是「MTTR 分钟均值」（右轴）。某时段该级别没有单时柱和线都不画，不是 0（「没有单」与「MTTR 为 0」是两回事）
- 柱高与线高不是同一量纲：柱子看「量」，折线看「快慢」。线的样本量少时均值会跳，悬停提示里会补一句「其中 N 单计入 MTTR」说明实际参与计算的有多少单
- 四张图的悬停提示与缩放（滚轮/底部滑杆）联动，拖任一张另外三张同步；日粒度点数多时会自动出现缩放条
- 点图上任意点可下钻该时段的工单明细
- 页头显示数据最近同步时间；数据来自 eFlow 每小时同步（eflow_sync）与每日全量兜底（eflow_sync_full）

#### TT&WO 看板（v1·仅上半部分）（`v1_ttwo`）

TT&WO 看板的「只保留上半部分」版：渲染到「MTTR 趋势」（含标题、日/周/月页签，每档四张「柱=TT 数量 + 线=MTTR」双轴分级图）为止，即 汇总卡（TT 总数 / WO 总数 / WO 编号唯一）+ TT 统计（工单严重度 / SLA 状态 / 工单状态，均为数字卡片）+ MTTR 趋势（P1/P2/P3/P4 × 日/周/月）；其下的领域与根因分析、工单分析、站点信息三个区块整体不出。默认时间窗近 30 天。

- 筛选条（含全部归属 ZTE/3rd 与高级过滤）、MTTR 日/周/月页签与双轴图、卡片下钻明细与导出与 TT&WO 看板完全同源（共用 /tt-wo-dashboard/overview 端点），用法一致、数字必然相同
- 直链 http://<host>/myapp/?page=v1_ttwo；完整版见 page=ttwo
- 统计卡片数字与占比的悬浮说明、标题旁汇总徽标的算法气泡与 page=ttwo 同一套（同一组件的切片），文案完全一致

#### TT 看板（`tt`）

TT&WO 看板的「只看 TT」版（数据源 eflow_tt）：汇总卡只留「TT 总数」→ 统计（严重度 / SLA 状态 / 状态，均为数字卡片，点卡下钻）→ MTTR 趋势（P1/P2/P3/P4 × 日/周/月，每张图为「柱=TT 数量 + 线=MTTR」双轴）。MTTR 趋势之下的下半部分整体不出：领域与根因分析、工单分析（按来源统计 WO / 按状态统计 WO）、站点信息；WO 总数 / WO 编号(唯一) 两张汇总卡也不出。默认时间窗近 30 天。

- 分区标题为「统计」，严重度维度标题为「严重度」（完整版 TT&WO 看板上仍叫「TT 统计」「工单严重度」）
- MTTR 趋势每张图是双轴：柱子（中兴蓝 #0072BC）是「该时段该级别的 TT 单数」，折线（橙色）是「MTTR 分钟均值」。四张图的柱/线颜色固定不变 —— 级别由图本身（P1/P2/P3/P4 四张图）区分，颜色只用来分「量」与「时长」这两个量纲。某时段该级别没有单时柱和线都不画，不是 0
- 筛选条（含全部归属 ZTE/3rd 与高级过滤）、卡片下钻明细、页面级 Excel 导出与 TT&WO 看板完全同源（共用 /tt-wo-dashboard/overview 端点），数字必然相同；导出文件名前缀为 TTWO_tt_
- 直链 http://<host>/myapp/?page=tt；完整版见 page=ttwo，只看 WO 见 page=wo（版式与本页相同，数据源换成 eflow_wo）
- 统计卡片数字与占比、汇总徽标都可悬浮看这一格的构成与当前筛选范围（与 page=ttwo 同一套文案）；本页只有「TT 总数」一枚徽标，WO 相关徽标不下发

#### WO 看板（`wo`）

TT 看板的「WO 数据源」版：版式与 page=tt 逐块一致，只是数据来自 eflow_wo。汇总卡只留「WO 总数」→ 统计（严重度 / SLA 状态 / 状态）→ MTTR 趋势（P1/P2/P3/P4 × 日/周/月双轴图）。MTTR 趋势之下的下半部分（领域与根因分析、工单分析、站点信息）与 page=tt 一样不出。默认时间窗近 30 天。

- 点统计卡片或 MTTR 图上的点，弹出可搜索的 WO 明细下钻表
- SLA 状态取自关联的 TT（eflow_wo 没有该列，SLA 属 TT 侧概念）：按 wo.tt_no = tt.tt_no 关联。**关联不上的行计入 Unknown，而 Unknown 已从该维度剔除**，所以 SLA 各卡片之和可能**小于** WO 总数（原帮助写「之和 = WO 总数」与实现不符，2026-11-03 按代码更正）
- 统计卡片的大数字与占比都可悬浮看这一格的构成（分母、现算说明、当前筛选范围），与 page=ttwo 同一套文案；严重度维度两页取的是各自表上的 ticket_severity 同名列
- MTTR 用的是 WO 自己的 alarm_occur_time / alarm_clear_time，所以本页的 MTTR 是「WO 的周转时效」，与 page=tt 的 TT 时效是两个数
- 汇总卡只留「WO 总数」一张：本页每行本身就是一个 WO，「WO 编号(唯一)」会与它一模一样；「TT 总数」算的是另一张表的行数，放在本页没有意义
- ZTE/3rd 归属下拉在本页不显示：该归属定义在「TT 的 wo_no」上，WO 表本身没有这个概念
- 筛选条（区域 / 高级过滤）、下钻明细与页面级 Excel 导出与 TT&WO 看板同源，只是数据端点用 /wo-dashboard/overview；导出文件名前缀为 TTWO_wo_
- 直链 http://<host>/myapp/?page=wo；完整版见 page=ttwo，只看 TT 见 page=tt

#### tt_state（`tt_state`）

TT 州维度统计：只看「派出了 WO 的 TT」（eflow_tt 里 wo_no 非空），按州 × 日/周/月给出「告警未清除 / WO 未关闭 / TT 未关闭 / 总数」四个数。默认时间窗近 30 天、日粒度；五张 KPI 卡与矩阵每格都能点开明细。

- 数据源与 page=tt 相同（eflow_tt），但只取 wo_no 非空的行；WO 是否关闭取 eflow_wo.status（按 wo_no 左关联），TT 是否关闭取 eflow_tt.status；关联不到 WO 的记录按未关闭计，页面顶部会常驻提示有几张
- 四格数字顺序固定为「告警未清除 / WO 未关闭 / TT 未关闭 / 总数」，与图例一致：告警未清除 = alarm_clear_time 为空；WO 未关闭 = eflow_wo.status 不以 Closed 开头；TT 未关闭 = eflow_tt.status 不以 Closed 开头；总数 = 该州该时间桶的行数
- 「WO 未关闭」与「TT 未关闭」是两个不同口径，页面同时展示便于对账：TT 要等 WO 确认后才 Closed，上游大量「WO 已关、TT 仍 Waiting」的行只进 TT 未关闭。两者是独立集合、可重叠，A+B 不一定等于总数
- 行 = 州（region_level1，空值归入「未标注州」），列 = 日/周/月时间桶；时间字段 alarm_occur_time，与 page=tt 同一字段，窗口左闭右开
- 时间窗档位与 page=tt 一致（全部时间 / 近 7·30·90·180 天 / 自定义）；粒度切日/周/月，总数不变。默认日粒度、近 30 天
- 点任意格子、行合计、列合计、五张 KPI 卡（总数 / WO 未关闭 / TT 未关闭 / 告警未清除 / 告警已清除）都能下钻；概览与下钻共用后端同一份取数，表格数字与弹窗「共 N 条」严格相等（超过 5000 行时弹窗常驻截断告警）
- 导出 Excel 两个 sheet：州×时间明细（长表，含告警未清除 / WO 未关闭 / TT 未关闭 / 总数）与按州汇总；下钻弹窗也可单独导出当前明细
- 每个数字都能悬浮看构成；整页口径收在默认收起的「数据口径说明」里
- 直链 http://<host>/myapp/?page=tt_state；同源的 TT 汇总见 page=tt

#### NUR 看板（`nur`）

网络不可用率（NUR）的日/周/月趋势、多维分析与站点达标情况。

- 切换粒度与日期区间，多维下拉筛选
- **每个数字都能悬浮看算法**（2026-11-03，与 MS Operation KPI 看板共用同一套文案）：NUR 表与 SLA 表的每个数字悬浮会先说这张表怎么算（NUR = Σ(小区数×MTTR分钟)×60 ÷ (分母小区数×期间秒)，界面按 ×100000 显示；样本只计 0<MTTR<43200 分钟且已清除的单；Global 是分子相加÷小区数相加，不是几个制式数字的平均），再说这一格是哪个指标、哪一期
- 站点维度可再按 TRM 类型 / 站点等级 / 省县 / 区域 / 星链近期迁移筛选（属性取自站点主数据，精确匹配；分子与分母同口径，NUR 仍表示这批站点的不可用率）
- 点数字下钻明细表（支持列内筛选与排序），可一键导出 Excel；下钻自动继承当前全部筛选

#### NUR 看板（仅 NUR）（`ms_nur_only`）

NUR 看板的「只保留 NUR」版：内容与 page=nur 的 NUR 部分完全一致（NUR 日/周/月 的表格 + 趋势），不再渲染 SLA 三档，适合只看 NUR 的值班位或大屏。

- 筛选条、下钻明细与导出与 NUR 看板同源，用法一致（含站点维度：TRM 类型 / 站点等级 / 省县 / 区域 / 星链近期迁移）
- 直链 http://<host>/myapp/?page=ms_nur_only；另一半内容见 page=ms_sla_only（SLA 口径，来自 MS Operation KPI 看板）

#### MS Operation KPI 看板（`ms_sla`）

MS 合同 KPI 与工单 SLA 达成情况：NUR / Network KPI / Per-Site / WO SLA（指标为行、期间为列）。

- 粒度三档「天 / 周 / 月」；Network KPIs 与 Per-Site KPIs 只有天/月两档（来自快照库），切到周档位时这两块不显示并给出提示
- 切换天/周/月会重置时间范围为该档默认窗口（天=当月至今，周=最近 12 周，月=最近 9 个自然月），横幅上会写明当前区间
- SLA 达成率（TTR / TTR_P1~P4）统一由 WOs SLA 区以「表格 + 趋势」呈现，不再另设 KPI List SLA 卡片
- 下钻明细与 NUR 页一致；数字以 nur_calc 实时计算为准（ms_sla_full 每 6 小时驱动），可能与历史快照文件不一致——以本页为准
- **每个数字都能悬浮看算法**（2026-11-03）：NUR / Network KPIs / Per-Site / WO SLA 四张表里，鼠标停在数字上会先写「哪张表怎么算」（NUR = Σ(小区数×MTTR分钟)×60 ÷ (分母小区数×期间秒)，界面按 ×100000 显示；Network 取快照原值不重算；PS_* = 阈值达标行数 ÷ 总行数，PS_NUR_2G/3G 例外改用站点 NUR<350 的站点占比；Achieve = Pass ÷ Total，Total 为 0 时无值不是 0%），再写这一格的「指标 · 期间 · 数值」。WOs SLA 卡标题的 ⓘ 说明 TTR_P1~P4 只是按严重度分组、没有 4h/8h/16h/2Days 时限判定，与「MS WOs SLA 日报」页的同名指标不可互相印证
- **颜色不代表达标**：DCR 类指标（2G_DCR / 3G_DCR / 3G_DCR_HSDPA）是越小越好，而页面按「≥95% 判绿」统一着色，这几列会恒红 —— 已知缺陷，气泡里已写明，别把红色读成未达标

#### MS KPI 看板（仅 SLA）（`ms_sla_only`）

MS Operation KPI 看板的「只保留 SLA」版：WOs SLA 区的工单 SLA 达成率（TTR / TTR_P1~P4 的 Total / Within SLA / Achieve + 趋势），不渲染 NUR、Network、Per-Site。

- 达成率 ≥95% 显示绿色、低于目标标红，与 page=ms_sla 同一口径
- 粒度三档「天 / 周 / 月」：天默认当月至今、周默认最近 12 周、月默认 2026-01 至今；切档会重置时间范围（横幅上有说明）
- 单元格与数据点可点击下钻 TT 明细，并可导出 Excel
- Total / Within SLA / Achieve 每个数字都可悬浮看算法（与 page=ms_sla 同一套文案）：Total = 该期单数、Within SLA = sla_status 为 Pass 的单数、Achieve = Pass ÷ Total（后端算好，界面只 ×100 显示）；Total 为 0 时 Achieve 无值显示「-」，不是 0%

#### ms_wo_sla（`ms_wo_sla`）

MS WOs SLA 日报：工单 SLA 达成率的每日明细矩阵（Total / Within SLA / Achieve），与每天发的「MS WOs SLA 日报」邮件读同一份文件。

- 数据源是 data/ms_sla/ZTE OLR MS WOs SLA Achievements Daily Report_<日期>.xlsx（任务 kpi_ms_wo_sla 每天落地），页面不做二次加工，解析口径见 backend/services/ms/ms_kpi_report_service.py
- 页面结构：总览卡片（月工单 / 达标 / 达成率 / 未达标指标）→ 5 个 TTR 指标卡 → 达成率日趋势（含各自目标线）→ 每日明细矩阵（与 Excel 版式一致）
- 点矩阵列头可看该指标的趋势下钻弹窗
- **每个数字都能悬浮看算法**（2026-11-03）：总览卡、指标卡的月值与「N/M 天达标」、趋势弹窗统计都可悬浮问「这个数怎么算」。要点三条 —— 月值取工作簿 Month 行**原值**（不做除法重算）；「N/M 天达标」的分母是**矩阵日行数**，不是自然月天数（缺档日不计）；总览里的 Total / Within SLA / Achieve 是三列**各自的原值**，所以 Achieve 不一定等于 Within ÷ Total
- 页面可导出 Excel，与邮件附件版式一致

#### ms_contract_kpi（`ms_contract_kpi`）

MS Contract KPIs & WOs Achievement 自动化报表：合同 KPI（Operation / Network / PerSite 三层共 27 个）与 WO SLA 达成情况的完整报表页。

- 数据源是 data/ms_sla/ZTE OLR MS Contract KPIs & WOs Achievement Auto-Reports.xlsx —— 任务 ms_sla_full（每天 05:00）就地更新的自动化报表工作簿本体
- 结构：总览卡片 → 分类达标 → 27 个 KPI 卡（按 Operation / Network / PerSite 三个页签分类，点 KPI 卡看日趋势）→ 4 个页签（KPI 矩阵 / WO SLA 矩阵 / FineBI 规划 / 自动化报表清单，后两个支持搜索 + 筛选 + 分页）
- FineBI 规划与自动化报表清单是**编制过程台账**而非运行指标，2026-09-27 起页面上不再显示入口（后端仍照常解析，数据接口保留）
- 口径与 page=ms_wo_sla 同源：WO SLA 矩阵与那页逐字同构
- **每个数字都能悬浮看算法**（2026-11-03）：总览卡、27 个 KPI 卡的月值与「N/M 天达标」、趋势弹窗统计都可悬浮问。四条要点 —— 总览那几张卡统计的是**指标个数**，且 met 为 null（没有目标值）的不计入达标也不计入未达标，所以几个数相加可能小于指标总数；月值取工作簿原值；**PerSite 类的目标 90% 是代码里写死的**（target_source=persite_ratio），不是合同报表给的目标；「最差」榜按相对目标差距排序，**没有目标或目标为 0 的指标 gap 记 0，永远不会进榜**

#### CXO 经营看板（`cxoDashboard`，iframe 页）

Service / Network / Summary 三层经营看板（源自 VMAX 实时保障看板）。

- iframe 页面内嵌一份完整数据快照：上游不可用时仍能完整渲染，代价是看到的可能不是最新数据
- 要最新数据需重跑对应同步任务；凭据在「系统设置 → 凭据 → vmax_cxo」

#### vmaxCxoDashboard（`vmaxCxoDashboard`，iframe 页）

VMAX CXO 原版看板（15 分钟粒度经营大屏）：与 page=cxoDashboard 是两套完全独立的实现，互不影响。

- 页面是 public/vmax_cxo_dashboard.html 的原版视觉复刻（iframe 壳），不是 React 组件
- 数据来自 VMAX CXO 门户会话（凭据分组 vmax_cxo），同步任务 vmax_multi_data_sync
- 改显示名要同时改 4 处：本页 i18n（zh/en）+ 该 HTML 的 <title> / #appTitle / 内联 I18N

#### vmax_topapp（`vmax_topapp`）

VMAX Top APP Traffic 流量对比：不分页签，直接平铺展示 9 个 APP 的流量图，并按 VMAX CXO Summary 的 APP 分配比例显示 D0、D1、D7 流量曲线。

- 9 个 APP（含 Facebook Social、YouTube Social）各占一张卡片、全部直接展示；卡片按 Summary 比例从高到低排列。
- 每个 APP 显示带对应品牌图标的 Traffic (GB) 折线图，图例保留 D0 / D1 / D7 三条曲线。
- 九个 APP 的 Summary 比例非互斥（Facebook Social 与 Facebook、YouTube Social 与 YouTube 重叠），合计 115.05%，不可相加；页面标题旁的口径图标点开可看详情。
- 数据直接读取 /api/vmax-cxo-dashboard/summary 的 trend_91；曲线和 APP 比例沿用 public/vmax_cxo_dashboard.html 的 Summary 实现。
- D0 / D1 / D7 分别对应 Summary 的 day-0 / day-1 / day-7；页面会随顶栏按页刷新设置原地更新。

#### vmaxCxoDashboard_Daily（`vmaxCxoDashboard_Daily`，iframe 页）

VMAX CXO 日粒度明细（Daily）：周一~周日 × 本周 / 前一周 / 前两周三条日粒度曲线。

- 数据源是任务 vmax_cxo_daily_sync 落盘的 data/vmax_cxo_daily/daily.json（VMAX 无原生日粒度，日值由 1hour 明细本地聚合）
- 上游小时明细仅保留约 8 天，早于保留地板的日期以灰空格子 + 悬浮说明呈现（不是故障）
- 改显示名要同时改 4 处：本页 i18n（zh/en）+ public/vmax_cxo_dashboard_daily.html 的 <title> / #appTitle / 内联 I18N

#### vmaxCxoDashboard_90Days（`vmaxCxoDashboard_90Days`，iframe 页）

CXO Daily Dashboard（90 Days）：面向 CEO 的 90 天经营视角大屏。

- 数据来自任务 olib_soc_vmax_report / olib_soc_kpi_daily_sync 落盘的 data/olib_soc_report/olib_soc_report.sqlite3 的 daily_kpi 表
- 接口 /api/olib-soc-dashboard/overview（只读，日/周趋势 + 昨日卡片 + 90 天极值）
- 顶部会在存在缺口日时提示「数据完整 x/y 天 · 缺 n 天」，对应明细行标「数据残缺」
- 改显示名要同时改 6 处：本页 i18n（zh/en）+ public/vmax_cxo_dashboard_90days.html 的 <title> / #appTitle / 内联 I18N（zh+en）

#### socTrendDashboard（`socTrendDashboard`，iframe 页）

SOC 多维趋势组合看板：流量 / TCP / 分业务类目（流量、视频、网页、游戏、OTT 语音、OTT 视频）的小时与天粒度趋势，按区域 + SGW 网元下钻。

- 数据由任务 soc_trend_sync 每小时 :40 直连 VMAX 数仓 GBase 只读拉取，落 data/soc_trend/soc_trend.sqlite3
- 只存原始计数器，比率在读取侧现算（口径唯一维护点是 backend/services/soc_trend/soc_trend_metrics.py）
- 「指标字典」弹窗展示告警与归因规则（与后端口径同源）
- 页面是 public/soc_trend_dashboard.html（React 壳 pages/SocTrendDashboard.tsx）

#### MW 微波拓扑（`mwUmeTopology`，iframe 页）

ZXMW 微波网络拓扑与带宽利用率 NOC 看板（日粒度）。

- 数据每天 05:15 由 mw_ume_kpi_sync 写入 mw_ume_bw_ultilazation，本页一天只变一次
- 风险榜、抽屉、趋势图均可交互

#### ipranTopo（`ipranTopo`）

UME 四层拓扑（IP RAN 光纤 / IP Core / Metro Ring / DWDM）：四层共用同一套 UME 拓扑接口，只有层 lid 与口径不同；切页签只换数据源，画布、统计卡、下钻与导出全部复用。IP RAN 光纤层实测 93 个网元、167 条物理链路折叠成 141 条边，其余三层的分层/站名/带宽口径按设备型号配置，待实测校准（下文带具体数字的说明均指 IP RAN 光纤层）。

- 顶部「拓扑层」页签有 4 张图：IP RAN 光纤（实测口径）/ IP Core / Metro Ring / DWDM。切层会清空旧层数据与聚焦态后重新取数，每层独立缓存 120 秒，自动刷新只取当前层；URL 加 &layer=ipcore 可直接打开单层
- 标签会自动避让：按重要度（聚焦节点 / 层级 / 度数 / 故障）先排，逐个尝试上下错落的位置，空间实在不够就隐藏并在画布右上角提示隐藏数量 —— 宁可不显示也不叠字。名称按层级截短，悬停可看全名
- 四种布局：默认**网管**（直接用 UME 人工布局，图标、位置与网管一致，链路颜色跟着「着色」档走），工具条默认只露这一档；其余三种收在「更多」里 —— **力导向**看环网与簇团，并把接入点往主归属的水平方向收拢；**地理**看断站影响哪个城市；**分层**看层级关系，适合导出。布局是确定性的，同一份数据每次位置一致。旧算法在真实图上扫到过 42 次边交叉，那组参数仍留在 layoutForceClassic
- 五种着色：**五档常显在工具条上**。默认档跟着布局走：网管布局默认**按流量负载**（DWDM 层默认按收光功率，那层没有端口流量），其余布局默认按在线状态；网管视图里同样可以随时换档。**告警不着色是刻意的**：实测 74/93（80%）网元都有紧急告警，按告警级填色整张图会全红；告警只做节点右上角小红点
- 第四种着色「按流量负载」把链路染成 Weathermap 的 8 档色阶（0-1% 灰白 … 85-100% 红）—— 网管视图同样生效 —— 并从中间拆成两段：前半段是源→宿、后半段是宿→源，各标一个百分比。切到这一档才去取端口流量（多读全部端口 KPI 表，当前 9 张），切走不会重新取数。利用率优先用 UME 已算好的值（交换机端口就是 UME 的 Interface 利用率），其余按「端口收发速率 ÷ 端口带宽」现算；**没有采集到的链路是灰虚线 + N/A，不是 0%** —— IP RAN 层已整层采集（94 网元，实测 138/144 条边有数），IP Core 自 2026-12-08 起接了交换机性能表、2026-12-29 又修复了带描述后缀的 ifName 匹配并接入 M6000-8S-Plus 路由器模板 `IPCORE-Routers_KPI_NEW`（实测 123/126 条边有数），页底会写明本层覆盖了多少条
- 第五种着色「按收光功率」把链路按**最差一端的收光**（Input Optical Power 日均值，取两端最小）上 5 档色（≥-6 / -6~-10 / -10~-14 / -14~-18 / <-18 dBm，红色=收光弱）。切到这一档才读光功率表（`?optical=1`，约 0.1 秒，单独缓存槽），切走不重取。**数据是自动更新的**：ipran_kpi_sync 按 `IPRAN_OPTICAL` 配置每小时从 UME 历史性能查询采集（1 天粒度、回看 48 小时），写 `IPRAN_OPTICAL_me_1day`；UME 只返回「已完成的那一天」，所以页面显示的是上一自然日的日均值，页底、详情与悬停都会标出采样时间。自动采集不可用时会退到人工导入的 OSS 报表（`ipran_optical_power`），页底常驻提示「当前用的是人工导入的光功率报表」。**DWDM 层是另一条链路**：dwdm_optical_sync 每 15 分钟从 UME 当前性能查询（保存查询 DWDM-Power-KPI，gr=900）采集 ZXONE 9700 的收/发光功率；保存查询只覆盖每个 span 的一个方向，采集端按「同 ME 同 shelf、slot±2」把伙伴板卡一起查，只留 OTS/OMS 线路端口，写 `DWDM_OPTICAL_me_15mins`；**反向方向由读端按同 shelf 伙伴板卡推断**，明细标「反向（推断）」，所以 Gbarnga↔Sanniqueline 这类单向 span 会显示 4 行（两方向各两端）。带 `(Incomplete)` 的值按无数据处理。**没有收光计数器的端口是灰虚线 + N/A，不是 0 dBm** —— 2026-12-06 数据实测覆盖 IP RAN 层 138/144 条边；点链路可看每条物理链路两端的发光 / 收光 / 衰耗（衰耗 = 本端发光 − 对端收光，负值说明端口配对或计数器口径异常，照实显示不截断）
- DWDM 层右栏另有「DWDM 链路光衰（设计值判定）」卡（2026-12-08 新增）：大数字 = 有设计值的 14 条跨站链路，徽章/页脚分开写「超设计 / 无数据」。判定规则：实测衰耗（本端发光 − 对端收光）≤ 设计值 = 正常，> 设计值 = 超设计；没有实测值记「无数据」，不当 0 dB。设计值来自 OSS 的 Optical Attenuation Report（Design Value 列），固化为 backend/services/ipran_topo/dwdm_design_values.json；报表换版后用 python -m backend.services.ipran_topo.dwdm_design <xlsx> 重新生成。只判这 14 条跨站链路（站内 self-loop 没有设计值，不参与），按 UME 链路名逐字匹配报表 Link Name（同一站点对的并行链路不能合并）。点「查看明细」打开明细抽屉（门户 DWDM 卡自 2026-12-09 起改开 ?page=dwdm 专页，右栏常驻同一张明细表）：14 条链路 × 方向，标出板卡对/站点对匹配与推断方向；Link details 的光功率明细表另有一列「设计值 dB」：按每行所属的 UME 链路名取设计值（同一链路两个方向共用），没有设计值的行显示 N/A，不是 0 dB
- 点任意一条链路 → 右侧抽屉里多一张**链路趋势面积图**：这条链路近 24 小时的收发利用率曲线（源→宿的发送 / 宿→源的接收两条），格式与 `?page=prtg_links&view=key` 的趋势图同一套。口径与上面的当前值完全同源，所以曲线最右一点就等于抽屉里那行「接收/发送利用率」；**没有采样画「无数据」，不画一条 0 线**，端口速率解析不出（`ETH:` 之类）时直接说没有可画的趋势
- 工具条右侧「Weathermap 视图」把整页切成一张流量气象图，也可直链 `?page=ipranTopo&view=weathermap&layer=ipran`：设备画成 NMS 风格图标，链路从中点拆成收发两段上 8 档色、百分比压在线上，图例与采样时刻叠在画布角上。位置复用同一份布局（两个视图位置一致），点图标或链路仍开详情抽屉；默认画全量（含接入层）保持密度，关掉「含接入层」只看骨干 22 个点；节点名默认只标核心与汇聚，接入点切「全部标签」再显示，滚轮缩放、拖动平移。工具条「编辑布局」可拖动节点、松手按层保存（仅本机或持令牌可写），「重置布局」恢复自动布局；后端未重启时先存本机并在工具条提示。工具条最右侧另有独立的「更多选项」按钮：拓扑工具条把「网管 / 按在线状态」之外的布局与着色收起后，点它即可展开切换（作用于拓扑视图，点「返回拓扑」查看）
- 带宽只体现在**线宽**（100G / 25G / 10G / 其它四档），断链是红色虚线，有告警的链路转橙色；「折叠平行链路」开关可把 ×N 展开成扇面
- 右侧栏（约 25%）上面是一行统计卡，下面是「紧急告警最多的网元」，两块同宽。数字下面的构成说明默认不显示，点数字才弹出；点卡片标题仍可下钻。左侧拓扑画布占约 75%，并吃掉工具条之下剩余的高度。点节点或点榜上的名字聚焦：其余节点变暗、只保留一跳邻居，详情从右侧滑出（概览 / 接口 / 告警 / 影响分析）。再点一次、点空白、点遮罩或按 Esc 关闭。滚轮缩放，拖空白处平移
- 影响分析给出的是**根因候选**，不是已确认根因：只有失联设备、且上游没有更靠前的失联设备才会列入；接口没有告警发生时间。流量利用率没有数据时显示 N/A，不会用端口速率去估
- 地理布局下另有一张站点地图（与 GIS 同一套 PMTiles 底图）。精确坐标与近似坐标样式不同；没有坐标的设备不落点
- 四张统计卡（网元数 / 折叠后链路 / 失联网元 / 带紧急告警网元）**都能点开**，弹窗是构成这个数的那些行，与卡上数字同一份数据
- 层外上游 7 个设备（如 89MW01/89MW02、HQ-RAN-SW5960）是链路引用到的设备，名称取自 UME 属性接口；它们只作端点，不计入「网元数」，也没有在线状态
- 地理视图的坐标来自本机 PG 的 kml_mw_links：74 个精确、3 个近似（页底常驻提示需人工确认）、16 个取不到 —— **不猜位置**，统一排在画布底部「无坐标」区。缺坐标、近似匹配、告警饱和说明和口径条都在页面最下面，不挡在工具条和画布之间
- 后端把每层 8 次 UME 调用聚合成一次响应并**按层**缓存 120 秒；「重新取数」只绕开当前层缓存。顶栏自动刷新默认关闭，本页建议 300 秒，开启后走原地刷新（画布不重建、聚焦不丢）；上游失败时显示上次成功数据并在顶部常驻告警
- 「导出 Excel」输出网元与链路两张 sheet（含告警计数、坐标来源、端口名；链路表还有接收/发送利用率、最差收光与最大衰耗四列）

#### ipcore（`ipcore`）

IP Core 专用视图，也是门户「关键服务监控 / Key Services Monitoring · IPCORE」卡片的落地面：只保留 IP CORE 层的 UME 网管拓扑（固定按流量负载着色）、六张统计卡与「紧急告警最多的网元（Top 10）」，不摆层/布局/着色切换、Weathermap、地理视图与导出。桌面端左图占页面宽度的 2/3，右栏（统计卡 + Top 10）占 1/3；窄屏上下堆叠。

- 地图默认档是固定的：IP CORE 层 + 网管（NMS）布局 + 按流量负载；首屏就带 `traffic=1` 取端口性能，不存在「先按在线状态画一次再切流量」的闪跳
- 六张统计卡与 Top 10 和 `?page=ipranTopo` 的 IP CORE 层同一份接口、同一套组件：点卡仍可下钻构成行，点榜上网元名仍可在地图上聚焦并滑出详情抽屉
- 需要切层 / 布局 / 着色，或使用 Weathermap、地理视图、导出，请打开完整页 `?page=ipranTopo`；本页刻意不重复这些入口
- 流量没覆盖到的链路画中性灰虚线 + N/A，页底常驻提示本层覆盖了多少条（m/n），不静默也不冒充 0%
- 自动刷新建议 300 秒；已登记原地刷新，到点只重拉数据，画布不重建、聚焦与详情不丢

#### dwdm（`dwdm`）

DWDM 光功率状态专页（门户「关键服务监控 · DWDM」卡的落点）：左边一张 DWDM 的网管（NMS）拓扑，右边常驻「DWDM 链路光衰明细（设计值判定）」表。层固定 DWDM、不能切层；页面上只有这张地图和这张表，没有布局/着色切换，固定为 DWDM — 网管 — 按收光功率。桌面端左图占 2/3、右栏占 1/3，窄屏上下堆叠。拓扑固定两行五列：上排 Orange → Kakata → Gbarnga → Sanniquellie → Danane，下排 ODC → RIA → Buchanan → Botota → Tokadeh；每排同 Y、五列等距，按容器居中。图标 46px、站名 13px、链路 2.5–3px，保留既有收光色阶和缺数据灰虚线；全部节点/连接（含可点击的自环与 +N）保留，跨行边绕开站名。窄屏可在图内横向滚动，不改站位或缩小字号。初始、窗口变化和 Fit 都按全部节点重新居中，Refetch / 放大 / 缩小 / 适应画布 / 全屏均可使用。不改写完整拓扑页共用的布局缓存。

- 只取一次 /api/ipran-topo/graph?layer=dwdm&optical=1：同一份响应既给地图上色（按最差一端收光上 5 档色），也给右栏的设计值判定，和 ?page=ipranTopo&layer=dwdm 看到的是同一份数据，本页不重算
- 布局 / 着色没有切换控件，固定「网管」+「按收光功率」，与门户 DWDM 卡同一口径；直链仍认 layout / color（非法值回落默认档）
- 右栏与 IP Core 页右栏同占页宽的 1/3，表格用紧凑列宽：每行只显示站点对，方向明细（板卡对 / 站点对匹配、反向是否推断）点开行看；五列都不需要横向滚动
- 右栏是 14 条有设计值的跨站链路：实测衰耗（本端发光 − 对端收光）≤ 设计值 = 正常，> 设计值 = 超设计；没有实测值记「无数据」，不当 0 dB
- 站内 self-loop 没有设计值，不参与判定 —— 所以表是 14 行，不是拓扑折叠后的 23 条边。判定口径的唯一真相源是后端 backend/services/ipran_topo/dwdm_design.py，门户那张卡读的也是它
- 点节点 / 链路仍打开右侧详情抽屉（概览 / 接口 / 告警 / 影响分析；链路抽屉里还有这条边的设计值对照）。顶栏自动刷新默认关闭，本页建议 300 秒，开启后原地重取、画布不重建
- 地图标题栏的 Refetch 重新取数，+ / − 缩放，准星图标适应画布，四角图标进入全屏；全屏结束后自动回到原分栏并重新适应

#### olibTopo（`olibTopo`）

OLIB MW 拓扑（静态参考页）：把 Orange Liberia 网络拓扑 PDF 第 1 页物理图、20260901 版单页逻辑图原样嵌入，并在物理图上叠加 667 个提取站点、在逻辑图上叠加 108 个能匹配到站名的标签点位。支持缩放 / 平移 / 站点搜索 / 骨干核心与 5G·ISP 筛选，点站点可看区域、原图相对位置和类型，并可全图定位或放大看周边链路。

- 三个视图：「原图 · 物理拓扑」（叠加站点点位）/「原图 · 逻辑拓扑」（20260901 版逻辑图，叠加能匹配到站名的 108 个标签点位）/「骨干示意」（按 202503 版逻辑图梳理的 9 个核心节点与链路）
- 物理图点位：灰=普通、红=5G、蓝=ISP、紫=骨干核心；半径随缩放反向补偿，放大后仍是细小圆点。滚轮缩放、拖动平移，右下角缩略图可点击跳转，工具条可重置 / 全屏 / 隐藏点位
- 右侧站点查询是模糊搜索：忽略大小写和标点，可以按站名或区域里的词匹配，打错一个字母或少写一两个字母也能找到；另有区域下拉与「全部 / 5G / ISP / 骨干核心」快捷筛选。结果超过 300 条时只渲染前 300 条并明确提示，不会静默截断。点一条结果会放大到该站
- 点站点后详情卡显示区域、原图相对位置（近似值，不是 GPS）与类型；「全图定位」「放大看周边链路」两个按钮与参考页一致
- 数据口径与来源（PDF 出处、坐标换算、骨干核心与链路、已知限制）在**页面最下面**：右下角只有一个问号，点开才展开，不占首屏也没有常驻说明条
- 本页是**纯静态参考页**：数据来自 PDF 一次性提取，存于 networkTopology/topologyData.ts，原图在 public/topology/；不连后端、不写库，自动刷新建议 1800 秒且内容不会变化

#### olibTopo_v2（`olibTopo_v2`）

OLIB 光纤网络的**地理版拓扑**（页面显示名 2026-12-09 起为 IP GIS Map）：把 PDF 里的 667 个站点按 master_site_db 的真实 GPS 落到 Liberia 地图上（自托管 PMTiles 底图 + 县界），默认就是地理视图；PDF 的物理/逻辑/骨干原图保留为参考视图。右栏可搜索站点、查看 GPS 匹配来源与相连骨干链路。

- 四种视图：地理地图（默认）/ 物理拓扑 / 逻辑拓扑 / 骨干核心。**地理视图下不显示这排切换按钮**（2026-12-09 用户要求，这页默认就是一张地图）；后三种仍可用 ?view=physical|logical|core 打开，进入后切换器才出现。后三种复用 v1 的 PDF 原图查看器，v1 页面本身没有改动
- 地图上站点按类型区分：紫环=骨干核心、蓝菱形=ISP、红点=5G、灰点=普通；已定位站点一律单独画点（2026-12-09 起不再做像素聚合），只有选中站点有脉冲光环
- 站名只在放大后分级出现：骨干核心始终显示，ISP/5G 从 z11 起、全部站名从 z13 起；同一屏内互相遮挡的站名只保留一个（避免标签糊住站点圆点），更低倍率悬浮即可看站名、类型与县。县界为虚线，放大后显示县名
- 工具条「只看有流量的链路」**默认打开**：只保留有 IPRAN 流量的链路，并且**只显示这些链路的端点站点**，其余站点不上图；关掉即恢复全量站点。点链路可看同站点对的 IPRAN 实时流量，有匹配的线按 max(RX, TX) 分级着色并加粗，没匹配的淡显
- 定位口径：站名规范化后唯一命中主数据 → 精确匹配；拼写差异走人工别名表；同名多坐标或无同名站点一律标「未定位」不上图。实测 541/667 已定位，未定位名单从右栏「未定位 N」逐条查看原因
- 链路分两层：粗线是 PDF 第 2 页梳理的骨干链路中两端都有 GPS 的 11 条（共 18 条）；细线是**PDF 第 1 页链路数字化图层**（592 条站点对边，涉及 411 个已定位站点），可在工具条用「PDF 链路」开关显隐
- PDF 链路图层按原图颜色分组：40G 光缆、10G 光缆、IPRAN/DWDM、P26A–D 项目、在建/规划、基础链路（原图黑色细线）；虚线表示规划中。端点是把 PDF 坐标用薄板样条投到经纬度后吸附到最近站点，**位置误差约 1–10 km**，密集区可能吸到邻站；它只表示「原图上画了这条链路」，不代表光缆走向、容量或时延
- 点站点看详情：PDF 区域、GPS、主数据站点与 ID、县/Region、匹配方式和核验状态；「地图定位」「放大」会把地图飞到该站
- **静态数据页**：GPS 映射表是 public/olib/olib-site-geo.json（由 scripts/gen-olib-site-geo.mjs 生成），页面不直连 GIS 接口；自动刷新建议 1800 秒，内容不会变化

#### NOC 网络拓扑中心（`nocTopology`）

NOC 统一网络拓扑中心（1.0）：把 IPRAN、MW 微波、OLIB FO 三个来源收进**同一套数据模型与视觉语言**，提供全网总览 / 逻辑拓扑 / 流量视图 / 地理视图四个视图。它不是三个专页的替代品 —— IPRAN、MW、OLIB 原页面继续负责各自的深度分析，本页负责统一态势、跨域浏览与统一入口。

- 顶部两个维度独立切换：**视图**（全网总览 / 逻辑拓扑 / 流量视图 / 地理视图）与**来源**（全部 / IPRAN / MW / OLIB FO）。可只看 MW 的地理分布，也可看全部来源的流量视图；URL 支持深链接 `?page=nocTopology&view=traffic&source=mw&layer=ipran&gran=rt`
- **设备身份 = 来源 + 原生 ID**（如 `ipran:<UME uuid>`、`mw:<IP>`、`olib:<站点下标>`）。三个来源之间**不做自动合并**：站名相似、坐标接近都不算关联依据；IPRAN 的站点名来自 UME 且含近似匹配，不能当主数据 siteId 用
- 流量口径：**TX = 源设备→宿设备，RX = 宿设备→源设备**，两个方向分别取原生值、不平均。8 档 Weathermap 色阶与 IPRAN 专页同一套；MW 自己的 healthy / minor / major / critical 四级（60 / 70 / 80 阈值）原样保留，8 档色只表达负载，不重新定义故障严重度
- **没有流量采样显示 N/A，不显示 0%**：IPRAN 实测 138/144 条链路有端口流量（IP RAN 层已整层采集，94 网元）；IP Core 实测 123/126（2026-12-08 起接入 UME 的交换机 Interface 性能表，利用率由 UME 直接给；2026-12-29 起 M6000-8S-Plus 路由器侧走 UME 模板 IPCORE-Routers_KPI_NEW，并修复带描述后缀的 ifName 匹配）；MW 有 20 条物理链路当期无 KPI，OLIB 全部没有实时流量。这些链路画中性灰虚线，图例与详情都写明原因
- OLIB 的线与部分骨干连接是**示意连接**（PDF 第 1 页数字化 592 条 / 覆盖 411 站，第 2 页骨干 17 条），不是实际光缆路由，也没有实时利用率；适配层给所有 OLIB 边打 `schematic=true`，永远不参与流量着色
- 链路详情里 MW 有历史趋势（日粒度全部日期 / 实时最近 96 个 15 分钟槽）；IPRAN 的 `topo_traffic.py` 只读最新 KPI 快照，**没有历史接口，不画曲线**（不拼伪历史）
- 来源健康面板逐源显示 Connected / Partial / Stale / Unavailable / Static。取数是三个独立请求（`Promise.allSettled` 语义），一个来源失败只标红那一行，另外两个照常显示；总览卡与风险榜跟随来源筛选，不跟随搜索词
- 画布交互：滚轮缩放、拖动平移、双击回全景；点设备聚焦一跳邻居并开详情，点链路看两端、带宽、端口明细与历史；搜索框回车定位（只在主动搜索时移动视口）
- 自动刷新按来源节流：IPRAN 300 秒、MW 900 秒（15 分钟采集）、OLIB 1800 秒（静态资产）。顶栏右上角头像菜单里「自动刷新」建议 300 秒，本页已登记为**原地刷新**（收到 `myapp-refresh` 只静默重取，不重建地图与画布）
- 1.0 明确不做：跨系统设备/链路的自动关联、自动故障传播推理、给 OLIB 编造实时利用率、给 IPRAN 编造历史曲线

#### MW 微波实时（`mwRealTime`，iframe 页）

与微波拓扑同构的 15 分钟粒度实时版（拓扑骨架、风险榜、抽屉、趋势完全一致）。

- 默认只展示最新一个 15 分钟槽位，滑杆可回看最近 2 小时窗口
- 自动刷新默认关闭，可在顶栏按页开启（本页建议 900 秒）；开启后走「软刷新」（不重载 iframe、不闪屏）

#### 告警管理看板（`alarmManagement`，iframe 页）

宕站（Site Outage）监控看板：以「站点是否宕」为视角，ERA / Regular / ALL 三个视图。

- 每天 01:00 site_outage_screenshot 自动对本页截图，03:00 whatsapp_send 发送到 WhatsApp 群
- 注意：改动此页面 DOM 会连带影响自动截图任务，改前先确认截图选择器仍有效

#### fme_ranking（`fme_ranking`）

FME 排名看板：按 FME 统计站点可用率、工单量与 SLA 达成率，并排名。

- 两张条形图与排名表可点击下钻该 FME 的站点级可用率与 WO 明细
- 两张条形图分别看可用率「Top 10」与「尾部 10 个」：横向条形按名次自上而下排列，条端直接标出可用率数值；柱子用组内真实值域（而非固定 0~100），否则同一组都在 99% 以上时柱子会一样长、看不出差异
- 条形图里的 WO 数量（蓝线）与 SLA 达成率（橙虚线）只在**该组内确实存在差异**时才出现；若全组数值相同则不画，避免一条贴地直线占满图例被误读成趋势
- 点条形图的任一条可下钻到该 FME 的站点明细；下钻弹窗内还可切换到 WO 维度
- **每个数字都能悬浮看算法**（2026-11-05）：六张概览统计卡与三个名次列头都挂了说明；同时修掉 `|| 0` —— 取不到显示 `—`，因为「真 0」与「接口没数据」在这一页含义不同
- 口径要点：**SLA 达成率 = (Pass + Within SLA) ÷ (Pass + Failed)**，`sla_status` 为空或其它值的记录两边都不进分母 —— 所以分母不是「本月全部工单」，卡上那行 `x/y` 的 y 才是真分母；工单时间窗是「月初 ≤ t < 次月初」左闭右开、时间字段由后端自动识别，归属优先 `site_id`、缺失时退回规范化站名（折叠空白 + 小写），**换个月份这些数会整批变，不是累计**
- **名次一律用后端 rank**：可用率降序（并列时先比 SLA 达成率、再比名字）、`wo_rank` **升序、#1 = 名下工单最少**、`sla_rank` 降序且分母不足 5 条的 FME 不参与名次；排名表直接采用后端字段，前端不自行重排
- 「未关闭」是全站三套判据之一（本页按行状态字段判），与备件报表（按单号去重 + 全词表）、仓库看板（精确等值）的同名指标不可互相对账

#### site_avail（`site_avail`）

站点可用率看板：站点级可用率排名与达标情况。

- 点站点名下钻该站的可用率明细
- 可用率按站点统计口径计算，与 FME 排名页同源
- **每个数字都能悬浮看算法**（2026-11-03）：顶部六项统计与表内「月均 / 最低 / 未达标天 / 周」列头各有一个 ⓘ，数字本身悬浮列出这一格的构成（有值几天、其中几天低于阈值、最低值与最低日、日值是 UME 原始读数还是 TDD 折算）。原先只有原生 title 提示，不可复制，已换成统一气泡
- **顶部三个数跟着搜索框变**：「月均 / 有数据站点 / 未达标站点」是按**搜索过滤后**的站点集现算的，不是后端全量汇总 —— 想看全网值请把搜索框清空。「站点数」斜杠前是过滤后的行数、斜杠后才是本月纳入统计的总数
- 阈值（默认 99.65%）是页面输入框，改了即时重算「未达标」结果，不重新查询；所以「未达标天」不是后端固定值
- 本页是**站点级**口径，与「小区可用率排名」（小区级）、「可用率多维矩阵」（站点-日加权）三套数字不可互相对账

#### avail_ms（`avail_ms`）

MS Availability（可用率多维矩阵）：把全网可用率按「区域 / 制式 / 站点类型」三个维度呈现，日 / 周 / 月用页签切换粒度。数据来自本机派生库 avail_recon.sqlite3（任务 avail_recon_sync 每天 06:10 重建，口径为站点级加权可用率 SUM(分子)/SUM(分母)）。

- 每张矩阵上方有该维度的趋势曲线（日 30 期 / 周 12 期 / 月 12 期，随页签变化）：一条线一个维度取值，所有点都按 SUM(分子)/SUM(分母) 加权，与表格数字严格一致
- 曲线上的点也能点开下钻，打开的是**那个点自己的周期**（例如月档停在 2026-09 时点 2026-08 的点，弹窗就是 2026-08 的明细）
- 区域那张曲线不含「未匹配主数据」（量级太低会把纵轴压扁），图下有一行说明，它的数据在表格末行
- 点任意可用率数字下钻：弹窗内含近 30 期趋势、按日明细与「按调度组」的构成分解，第二个页签可看该组合相关的 TT 工单
- **每个数字都能悬浮看算法**（2026-11-03）：三张矩阵的卡标题与各 KPI 卡标题有 ⓘ，讲这一列怎么算（SUM(分子)/SUM(分母)、数据源是哪张表、ALL 卡含未匹配站点）；把鼠标停在矩阵的可用率数字上，气泡会列出**这一格**的分子与分母、分母的含义（本期「站点-日」观测数，每天每个有值站点计 1）、因此是站点-日加权而非各站简单平均、环比与下钻提示。气泡可复制；原先只有一个原生 title 提示（两个裸数字、不可复制），已换成统一组件
- 阈值输入框（默认 99.65%）决定「未达标」判定：低于阈值显示为红色，会实时重算，不改变数字本身
- 区域维度的 ALL 行含「未匹配主数据」的站点，因此 ALL 不等于各区域相加；末行单列该桶，点它只能看可用率明细、不能下钻 TT（派生库里没有那批站点的名单）
- 4G 的 NERA 属未映射调度组：计入制式 4G 总量，在站点类型维度单列「其它」，只出现在 2025-12 ~ 2026-01 的月份；此时页面会出现黄色口径提示条
- 取不到数据显示「—」而不是 0；页面顶部显示「数据截至」，派生库停更时能一眼看出来

#### avail_flm（`avail_flm`）

FLM 可用率：行是区域、列分别是制式（2G/3G/4G）与站点类型（Regular / Cooli / ERA，列名用数据原值，需求表写作 Cool.i）；日 / 周 / 月用页签切换粒度。区域不是写死的，取自站点主数据（master_site_db）的 region 列 —— 主数据里有哪些区域，页面就展示哪些区域，改名或新增区域都不用改代码。数据与「可用率多维矩阵」同源（本机派生库 avail_recon.sqlite3，口径 SUM(分子)/SUM(分母)），另外把「影响可用率的 TT 列表」直接列在页面上。

- 两张表上方各有一条曲线：上面那条是各区域的可用率走势（一个区域一条线），下面那条是三种站点类型的走势；日 30 期 / 周 12 期 / 月 12 期，随页签变化
- 曲线上的点也能点开下钻，打开的是**那个点自己的周期**；阈值虚线（默认 99.65%）与表格的红色判定同一个值
- 点任意可用率数字下钻：弹窗内含近 30 期趋势、按日明细与「按调度组」的构成分解，第二个页签是该切片的全部 TT 工单
- 每个区域各有一张 KPI 卡（该区域全部制式合计），点卡片同样能下钻
- **每个数字都能悬浮看算法**（2026-11-03，与「可用率多维矩阵」同一套文案）：两张表的卡标题与三张区域 KPI 卡有 ⓘ，矩阵每个可用率数字悬浮列出该格的分子/分母、分母含义（本期「站点-日」观测数）、站点-日加权与环比。区域卡的措辞与多维矩阵的制式卡**不同**：区域卡是该区域全部制式、全部站点类型合计的 SUM(分子)/SUM(分母)，不是几个制式数字再平均，且本页没有 ALL 行、未匹配站点不在任何区域卡里
- 站点类型不做范围限制：每个区域都会显示 Regular / Cooli / ERA 三列（列名用数据原值）。需求里写的「某区域只有 Regular/Cool.i」与两个数据源都不符（该区域有 123 个 ERA 站点、派生库里它的 ERA 分母 6.5 万），硬留空反而会让人以为该区域没有 ERA 站点
- 末行「未匹配主数据」是站点名匹配失败的部分：它不属于任何区域，也不画进曲线（量级大会压扁纵轴），单列出来只为对账，点它只能看可用率明细、不能下钻 TT
- 页面级「影响可用率的 TT 列表」列出**本期全部工单**，不做「是否影响业务」的判定（判定字段与 site_outage 在本期数据上完全一致，取其一都会让口径看起来比实际精确）；每行给出 2G/3G/4G 断站数与 MTTR，由使用者自己判断相关性
- TT 列表可按区域筛选（全部 / 各区域）；月档工单数可达 3600+ 条，超过展示上限时页面会显示黄色提示，只有明细条数受影响、可用率数字不受影响
- 点工单号可反查该工单所属「区域 × 站点类型」的可用率与同期全部工单
- 4G 的 NERA 属未映射调度组：计入制式 4G 总量，但本页站点类型列只有三种，此时 4G 行会大于三列相加，页面会出现黄色口径提示条
- 取不到数据显示「—」而不是 0；页面顶部显示「数据截至」，派生库停更时能一眼看出来

#### avail_county（`avail_county`）

县维度可用率：按站点主数据 eflow_site 的 province_county（**县**，利比里亚 15 个县）看本月可用率，行 = 县、列 = 2G / 3G / 4G 可用率，日 / 周用页签切粒度。数据来自 UME MS SLA **站点级日表**（2G=TCH in service rate、3G=Cell Validity Rate、4G=[FDD]Cell Availability），站点与主数据按**站点名**关联（site_id 对不上：实测重合率 0~15%）。

- **口径与「可用率多维矩阵」「FLM 可用率」不同**：那两页是 SUM(分子)/SUM(分母)，本页是 UME 直接给的站点级比率，只能**站点等权平均**（先按站点在期内有值日期取算术平均，再按县内站点等权平均）。口径说明在顶部「口径说明」里，**默认收起、点标题展开**（2026-11-02 起），两页数字**不可互相印证**
- 顶部筛选：月份（日 / 周两个档位各自记住上一次选的期，互不干扰）、日 / 周页签、阈值（默认 99.65%，决定数字变红）、曲线的县（下拉选具体县或全网）、刷新、导出 Excel
- 默认打开的是该月**最后一个有数据的日子**（不是日历最后一天）：UME 同步有滞后，当月可能只有 1~2 天有数据，页面用「数据截至」与「本月 N/M 天有数据」两个标签把这件事显式说出来
- 三个 KPI 卡（全网 2G / 3G / 4G）显示本期全网可用率与「N/M 个县未达标」，点卡片可下钻到全网该制式的站点明细
- **数字都能悬浮看算法**（2026-11-03 加）：三个 KPI 卡标题、主表 2G/3G/4G 列头、下钻弹窗的「可用率 / 有值天数 / 逐日」列头各有一个 ⓘ，讲**这一列**怎么算（含该制式在 UME 里的指标项原名 TCH in service rate / Cell Validity Rate / [FDD]Cell Availability）；主表里每个可用率数字本身悬浮会列出**这一格**的构成——几个有值站点等权平均、其中几个未达标、样本站点-日数、站点区间、上一期与环比。气泡带复制按钮，点 ⓘ 不会顺带打开下钻弹窗。全网卡是 15 个县值的算术平均（**县等权**，不含「未归属站点」行），所以它等于主表那一列的平均，不是站点加权
- 主表 16 行（15 个县 + 末行「未归属站点」）：每格显示可用率、站点数与环比（百分点）。点任意可用率数字下钻，弹窗有三个页签——站点明细 / 逐日明细 / 相关 TT 工单
- 「未归属站点」是 PG 里匹配不上 eflow_site 的那批站点（实测约 9%），单列在末行只为对账，**不计入任何一个县**；页面有橙色标签提示
- 下钻链路：县 × 制式 → 站点明细（按可用率升序，最差的排前面）→ 点某个站点 → 该站点的逐日明细（2G/3G/4G 三列）；第三个页签是该县的 TT 工单（含断站数与根因），按 **site_id 精确匹配** eflow_site 取县归属
- 曲线上每个点也能点开下钻，打开的是**那个点自己那一期**的明细；曲线跟随「趋势对象」下拉切换县 / 全网
- 可用率超纲（>1.5）的脏值会被丢弃；取不到数据显示「—」而不是 0
- 导出 Excel 导出当前页（汇总 + 县矩阵 + 走势三张表），下钻弹窗内也能单独导出当前页签

#### bm_speedtest（`bm_speedtest`）

Speedtest 基准报告：把两家运营商（Orange 与 MTN）的网速实测数据并排比较，回答「谁更快 / 谁时延更低 / 领先多少 / 优势在扩大还是在缩小」。数据来自 speedtest_data（Speedtest.xlsx 导入，854 行，2025-07-16 ~ 2026-09-24，全国 cellular 中位数口径）。页面分五块：综合竞争力评分 → 关键指标汇总卡（下载/上传/时延/抖动，各含均值与 P50/P90）→ 趋势对比图（可切指标、可设滚动均值窗口）→ 逐日胜负统计 → 月度对比表与逐日对决明细表。

- 顶部快捷区间（近 30 / 90 / 180 天 / 近一年 / 全部区间）配合日期选择器；时间窗是**左闭右开**，界面显示的是闭区间
- 「综合竞争力评分」是**两家的相对分**：每项指标领先方 100 分、另一方按比例得分，再按下载 35% / 上传 20% / 时延 30% / 抖动 15% 加权。它只回答「这两家谁更强、强多少」，不评价绝对水平好不好；某项指标任一方缺数据时该指标不参与、权重分给其余指标
- 关键指标卡里每个数字都可点：点品牌数字看该品牌该指标的全部明细；点「胜率」看**该指标胜出的那些天**（行数与胜场天数严格相等，都是同一份配对比较算出来的）
- 趋势图用分段控件切下载/上传/时延/抖动，右侧下拉设滚动均值窗口（3/7/14/30 天）。实线是逐日原始值、虚线是滚动均值；速率「越高越好」、时延「越低越好」，图下方有文字提示
- 「逐日胜负统计」给出每项指标两家各赢多少天与胜率，同样可点开下钻
- 点明细表里的日期可下钻那天两家各自的原始行
- 区间内只有一家有测试数据的日子**不计入胜负**（页面顶部有蓝色提示条说明有几天）：「那天没测」不等于「那天输了」
- 逐日曲线超过 400 天时图上只画最近 400 天，页面会有黄色提示条，完整逐日数据看下方表格或导出 Excel
- 数据里 location / device / 制式 / 聚合方式都只有一个有效取值（全国 / cellular / median），所以**这四个维度没有筛选器**，不是漏做
- 取不到数据显示「—」而不是 0；导出统一走页面右上角与各卡片的「导出 Excel」
- **每个数字都能悬浮看算法**（2026-11-04）：评分卡的 ⓘ 写明归一与加权公式（速率类 自家÷较大者、时延类 较小者÷自家，权重 0.35/0.20/0.30/0.15 写死在后端 caliber），大数字、单项分标签、胜率、P50/P90 全部挂气泡；**分位数是 `PERCENTILE_CONT` 在样本内插值**，不是数频数
- 两处最容易核对不上的地方写在气泡里：均值是**各行的等权平均，不按测试次数加权**；页头「共 N 行」是 **speedtest_data 全表行数**（接口原值），不是本区间过滤后的行数
- 「测试次数 / 设备数」两张卡改成区间无记录时显示 —（此前是 `?? 0`，会把没测显示成 0）；设备数是**逐行累加的设备-日量级**，同一台设备跨天会被重复计数，不等于独立设备数

#### bm_meta（`bm_meta`）

Meta 基准报告：基于 meta_data（meta_data.xlsx 导入，661 行，2025-01-18 ~ 2026-11-11）回答两件事——①「Orange 与 MTN 谁的速率更高、领先多少、优势在扩大还是缩小」；②「同时段网络侧的 BP / FDD 下行吞吐 / 上下行 PRB 利用率 / 流量 / RRC 用户数是什么水平」。这两件事**刻意分开**：只有「速率」是两家的直接对比，其余 6 项是网络侧 KPI，不属于任何一家。页面分两大层：两家 PK 层（综合评分 → 速率汇总卡 → 双线趋势 → 逐日胜负 → 月度对比与逐日明细）+ 网络侧 KPI 层（汇总卡 + 单线趋势）。

- 顶部快捷区间（近 30 / 90 / 180 / 365 天 / 全部）配合日期选择器；时间窗是**左闭右开**，界面显示的是闭区间。打开时默认看**近 30 天**（右端对齐数据实际最大日，与点「近 30 天」得到的区间完全一致，2026-11-16 由 365 天收窄）；要看季节性/长期趋势再切 90 / 180 / 365 天或全部
- 「综合竞争力评分」是**两家的相对分**：领先方 100 分、另一方按比例得分。它只回答「这两家谁更强、强多少」，不评价绝对水平好不好
- **为什么网络侧 KPI 不参与评分**：把「Orange 比 MTN 快多少」和「全网 PRB 利用率多高」混进同一个评分，等于把两件不同的事算成同一件事的两个选手，结论是假的。所以网络侧 6 项只做趋势与汇总，没有胜负、没有评分
- 「速率」是两家的下载速率对比值（库中 orange_liberia / mtn_liberia 两个固定列），每天一行；两家相同时记为「持平」，**不计入任何一方胜场**（页面顶部有提示条说明有几天）
- 页面上每个数字都可点开下钻：点品牌数字或「领先 N / M 天」看**该品牌领先的那些天**（行数与胜场天数严格相等，同一份比较逻辑算出来的）；点逐日/月度表里的任意格看当天原始明细
- 趋势图右侧分段控件切 7 个指标（速率 + 6 项网络侧 KPI），下拉设滚动均值窗口（3/7/14/30/60 天）。切到网络侧 KPI 时图变单线且**不出现运营商图例**——因为它不属于任何一家
- BP 与上下行 PRB 利用率在库里是**小数比率**（如 0.1956），页面统一换算成百分数显示（19.56%）；胜负与评分用原始比率算，不受显示换算影响
- 流量（GB）与 RRC 用户数带千分位显示；取不到数据显示「—」而不是 0
- 导出 Excel 含三张 sheet（汇总 / 月度对比 / 逐日明细），汇总 sheet 里两家 PK 与网络侧 KPI 分组列示，避免被读成同一件事
- **每个数字都能悬浮看算法**（2026-11-04）：结论/评分/速率/区间/网络侧六组数字全部接入 ⓘ 与气泡，网络卡的**原生 `title=` 已删**（不可复制、不受主题管）
- 一条被写反的口径已更正：BP 比率原先在 `bmm.hint.bp` 里写成「越大越好」，而 caliber 判据是 `kind: lower`（BP 是劣化小区占比，越小越好）中文与英文两份字典都已改，这条文字同时出现在趋势下方与导出表头
- 两张卡说明了本页与 Speedtest 页的三点不同：**评分只由速率一项决定**（`SCORE_WEIGHTS = {speed: 1.0}`，网络侧 KPI 不参与 PK）；**配对天数把平局排除在分母外**（Speedtest 页把平局留在分母）；`days` 是整表在区间内的行数（两家同一个数），不是该家自己的有数据天数
- 下钻「先按 3000 行上限取数、再在 Python 里筛胜者」（`bm_meta_service.py:419-423`）：区间行数不超过上限时行数与卡片相等，超过才会偏少，气泡按这一条如实写明

#### noc_analyst（`noc_analyst`）

NOC 操作人分析：基于 eflow_tt.last_processer 量化每位 NOC 的根因错位率、平均处理时长、夜班单占比与 SLA 通过率，并给出红旗告警。页面按「能下钻尽下钻」设计——从人一路下钻到 TT，再下钻到告警链路。

- 口径：按告警发生时间（alarm_occur_time）归属月份，而非最后修改时间；夜班 = Accept 操作时间落在 22:00–06:00
- 错位率 = 错位单数 / 已填报根因单数（**分母不是全部单**，没填根因的人不进平均）；错位判定拿 NOC 填报的 root_cause 与系统侧原因比对，系统侧取 eflow_tt.alarm_reason_type，该列为空时退回按告警码查静态语义表（原帮助写「以 history_alarm.reason_type 为权威」与代码不符，2026-11-03 更正）
- **概览六张卡与 Top3/Bottom3 卡片的数字都能悬浮看算法**（2026-11-03）：气泡里写清这一格是多少、分母是谁、月份窗口与扫描行数、承接方与姓名筛选范围。三张卡的口径**并不相同，不能放在一起比**：根因错位率与平均处理时长是**各人均值的算术平均（每人一票）**，而 SLA 通过率是**合并口径** ΣPass ÷ Σ(Pass+Failed)（按单量加权）；红旗人数则是命中任一阈值（错位 ≥30% 或 平均处理 ≥12h 或 SLA Fail ≥50%）的**人数**，一人多因只计一次
- 一个**已知实现缺陷**已写进界面而不是藏起来：错位判定本意豁免 Auto-recovery / Uknown / Force Majeure / Planned work，但豁免元组是混合大小写而填报值被 upper() 归一，**实际从未命中** —— 这几类单目前仍被计进错位，错位率因此系统性偏高。改它等于改业务口径，未擅自修改，待业务确认
- 第 1 层下钻：概览数字卡、Top3/Bottom3 卡片、ECharts 柱状图、排名表每一列与红旗告警里的人名，全部可点
- 第 2 层下钻：弹窗内按「全部 / 根因错位 / 夜班单 / SLA Fail / 慢单（≥12h）」五种切片切换，行数与该 NOC 的对应指标严格一致
- 第 3 层下钻：切到「异常站点」页签按站点聚合（错位 / SLA Fail / 慢单 / 夜班），点站点名再看该站的全部 TT
- 第 4 层下钻：点任意 TT 单号打开单 TT 复盘报告——按「时间归因 / 里程碑时间轴 / 应做·实做 / 偏离清单 / 告警链路」五个页签展开，与 EflowQa 页的程序化复盘报告同源同口径
- 时间归因区「时间都花哪了」：把整月工单逐单解析后聚合，回答时间浪费在哪个环节。含 6 张可点数字卡、各环节占时比例饼图、偏离类型分布、分段表（合计/平均/P90/最长/超阈值单数）、里程碑耗时分布表
- 「应派未派 WO 明细」：高等级断站（P1/P2、VIP、Hub）却没派现场工单的单子，按总历时降序，点 TT 号直接进该单的复盘报告「偏离清单」页签
- 鼠标悬浮看名字：告警码（如 99933）悬浮显示官方告警名（SITE DOWN DUE TO POWER OFF）；「派单分类」（如 rule_stopped）悬浮显示成因说明与命中的推单规则名及状态（ACTIVE/STOP），一眼看出"为什么这单没建 WO"
- 顶部「承接方」三档切换（ZTE 自派 / IPT 第三方 / 全部，默认 ZTE）：排给第三方（IPT）的单本来就不建 WO，若与自派单混在一起看，会把「应派未派 WO」抬高近 4 倍（实测 1140 → 修正后 296）。切换到「IPT 第三方」可单独复盘第三方的履约情况（该档「应派未派 WO」恒为 0，属正常）
- 现场处置及时性「全月 WO 各跳耗时分布」：把现场工单的生命周期拆成 工单建单→FE 接单→出发→到场→处理完成→关单 各跳，看哪一跳最卡。实测最慢的是「工单建单 → FE 接单」（中位数约 11 小时），而接单之后的动作都只要几分钟
- 「NOC / 人工动作及时性」：每个该由人完成的动作（FO Accept 接单、FO Process 填报、现场作业）等了多久、是否超过契约时限、超时限占比是多少
- 单 TT 复盘「时间归因」页签里，分段表带「阶段」列可直接看出该单时间压在哪一类；下方还有该单的「现场处置时间轴（WO 生命周期）」逐跳明细（含操作人）；未派 WO 的单会明确提示"本单无 WO"，不会空白
- 「阶段归并：时间压在谁手里」：把细分段按阶段合并（建单时延/接单等待/现场响应等待/现场作业/告警清除/提交关单/关单确认），便于比较 NOC、现场、系统各占多久。实测全月现场响应等待占 15.2%（中位数 6.4 小时）
- 时间归因首次计算要逐单复盘全月工单（实测约 150 秒），结果按月份落盘缓存，之后打开是毫秒级；需要强制重算时点右上角「重新计算」
- 弹窗内每个表格都可全字段搜索、列筛选与排序，并可导出 Excel（导出的是当前切片、当前搜索结果）

#### repeat_site_down（`repeat_site_down`）

重复宕站看板：识别在统计窗口内反复宕站的站点，用于定位「修不好的站」。

- 按日粒度统计站点宕站次数，点数字下钻该日宕站明细
- 数据来自 eflow_tt 与 eflow_site，与告警看板口径互补
- **每个数字都能悬浮看算法**（2026-11-03）：四张汇总卡的标题挂 ⓘ 讲这一项怎么算，大数字挂气泡讲这一格的构成（窗口、行数、被丢弃行数、峰值当天的站点数与逐日序列长度）；排名表「中断次数 / 断站天数」两列的列头与每个数字同样可悬浮；下钻弹窗里的 Events / Sites / Repeat days 三个标签也是。整页口径收在默认收起的「站点中断统计口径」条里
- 四个数的真实口径：**中断次数 = 一行 TT 计一次**（同一站点同一天开三张单计三次），**受影响站点**按「站点 ID 优先、缺失时用规范化站名」去重，站号站名都取不到的行合并成**一个** Unknown 站点，**重复断站** = 有中断的自然日数 > 1（**不要求连续**），**中断最多的一天**并列时取最早的那天
- 与告警看板的「受影响站点」**不是同一口径**：那边只按 site_id 去重，这边 ID 缺失时会回落到站名，两页的站点数不可直接对账
- 站名 / ID 输入框是**包含匹配**（ILIKE），而下钻弹窗用**精确等值**；选了区域时按站点表的区域列精确匹配，**关联不上站点表的行会被排除** —— 这时卡片数会比库里少
- 发生时间不是 YYYY-MM-DD 开头的行会被后端丢掉，页面顶部会**常驻**一条告警写明丢了几行（这属「算不全」，不藏进收起的说明里）

#### cr_analysis（`cr_analysis`）

CR 变更分析：既看「现在卡在哪」（状态分布、审批流程滞留），也看「过去做得怎样」（计划达成、按时、关闭率），回答「还有多少没走完、卡在哪一步、谁那边最慢」。

- 数据来自 eflow_cr（eFlow 同步），默认区间取全表实际时间范围
- 类别与子类别显示名由同步时按 eFlow CMDB 选项字典（ChangeCategory / ChangeSubCategory）转换，不再显示 1022xxx 数字编码；旧数据已回填，未知编码保留原值并告警
- 第 3、4 行（八张 KPI 计数卡 + 三张核心比率卡）默认收起：刷新后仍收起，下面的图表、审批流程、月度趋势、类别与子类别表保持可见。浏览器页内查找命中收起内容时会自动展开；Export Excel 右侧的「显示汇总」按钮点击后也可展开这两行，再点「收起汇总」隐藏；展开后卡片可正常下钻与悬浮看口径
- 最上面是 **Workflow 卡片式步骤条**（与 TT/WO 页同款样式），顺序与 eFlow 的 Workflow History 完全一致：创建 → BO/FO 负责人审批 → 域技术总监审批 → 变更经理审批 → 开始实施 → 结果反馈 → 已关闭。每张阶段卡显示序号/图标、大数字「等待中」（当前卡在该节点）及占比（等待中 ÷ 在途总数，在途为 0 时显示「—」）、底部「已完成 / 走过」明细、进度条与最久已等待天数；「等待中」最大的非终态节点标为**瓶颈**。点卡片或主数字看当前滞留明细，点「已完成」看走过该节点的明细；「已关闭」卡看已关闭明细
- 里程碑按流程节点归并：驳回到 BO/FO 的「Waiting for Update」并入 BO/FO 审批节点，不单独成环。若要看 7 个原始状态的精确分布，看下方「状态分布」环形图
- 状态名是上游原值，不做翻译；「Waiting for Implement」表示审批已全部通过、正在等实施，不是「等待审批」
- （展开后的 KPI 卡）四个核心计数：「已排期」= 有计划开始时间；「已执行」= 有实际开始时间；「未执行」= 排了期但没动；「按时/延期」= 实际开始早于 / 晚于计划开始
- （展开后）**每个数字都能悬浮看算法**（2026-11-04）：八个桶的判据都在后端 SQL（**「按时」是文本字典序比较**，依赖上游时间格式一致，代码注释自己承认这是假设）；⚠ **已排期 ≠ 已执行 + 未执行** —— 有实际开始却没计划开始的单只进「已执行」一侧
- 类别筛选已交给后端：勾了类别时页面把类别作为 `categories` 参数发给接口，由后端在**同一条 SQL** 里按类别收窄（值走占位符），概览、比率、类别表、状态分布、月度与子类别因此都出自**同一个集合**；前端不再自己相加、也不再复制比率公式（2026-11-04）。⚠ **三个比率分母各不相同**（÷已排期 / ÷已执行 / ÷总量），横向比这三个百分数没有意义；只有 80/50 的染色阈值在前端
- （展开后的三张比率卡）分母写在数字下方：计划达成率 = 已执行 ÷ 已排期，按时执行率 = 按时 ÷ 已执行，关闭率 = 已关闭 ÷ 总量。分母为 0 时显示「—」而不是 0
- 「审批流程与停留耗时」解析源表的步骤记录：到达数 = 走过该步的 CR 数；平均/最长停留 = 该步用了多久；当前滞留 = 还停在该步的 CR 数；最久已等待 = 其中等得最长的那张已等多少天。步骤按**实际流程顺序**（创建 → BO/FO 审批 → 域技术总监审批 → 变更经理审批 → 实施 → 结果反馈），不是源表列名字母序
- 「当前滞留」的数字往往就是最该看的：某一步滞留多、等待久，说明该审批环节是瓶颈
- 页面上的可点数字都可下钻：展开后的 KPI 卡与比率卡、状态卡、环形图扇区、类别表格、图表柱子、流程步骤、月度趋势、子类别表格都能落到明细，明细行数与卡片数字严格一致
- 图表区为「各变更类别的计划执行情况」与「状态分布」两张并排（原独立的按时占比卡已移除）；按时数、按时率 KPI、比率卡与类别表数据保持不变
- 子类别 / 设备类型分布表按「变更类别 + 子类别 + 申请人（eflow_cr.creator）」分行并展示「申请人 / Applicant」列；空申请人归一为「(未指定)」。申请人列按本机人员目录（person）把 creator 工号映射成自然姓名展示，目录查不到时回退显示 creator 原值；分组与下钻过滤仍用 creator 原值，点该行数字下钻时同时带这三个维度，明细行数与该行数字一致
- 下钻明细被截断时会显示黄色告警条，提示缩小时间范围——不要忽略它

#### pm_analysis（`pm_analysis`）

PM 执行分析：按 PM 计划号（pmp_no）看预防性维护工单（PMT）的完成与超期情况，回答「计划执行到哪一步、多少超期、卡在谁那里」。

- 数据来自 eflow_pm（eFlow 同步），默认区间取全表实际时间范围
- 四个核心计数：「已完成」= 状态为 Closed；「未完成」= 尚未 Closed；「已超期」= 源表 pmt_overdue 为 Yes（直接用上游判定，不自己按日期算）；「未开始」= 已完成条目数为 0
- 两个细分口径：「完成但超期」= 事后补录/迟交；「未完成且超期」= 真正压着没做完的，优先看这个
- 三个比率的分母写在数字下方：工单关闭率 = 已完成 ÷ 工单总量，超期率 = 已超期 ÷ 工单总量（越低越好），已启动率 = 条目完成数 > 0 的占比。分母为 0 时显示「—」而不是 0
- 「导出 Excel」旁边的「分析明细」按钮控制全部统计与分析的显隐：默认隐藏第三行的 8 张计数卡、3 张比率卡及其后的图表、月度趋势、流程推进/超期站点图、PM 计划执行明细、底部超期站点明细。默认只显示筛选条、Workflow 里程碑条和两张站点 PM 表；点击按钮展开分析，再点收起，刷新页面恢复默认隐藏；导出内容不受显隐影响
- 页面顶部的「审批流程里程碑」为与 TT/WO 页同款的卡片式步骤条，严格按 eFlow 的 Workflow History 排列：创建 → 排期 → 受理 → 处理 → PM 经理审批 → FLM 领导审批 → 已关闭。每张阶段卡显示序号/图标、主数字「当前滞留」（正卡在该节点等下一环节）及占比（当前滞留 ÷ 在途总数，在途为 0 时显示「—」）、底部「已完成 / 走过」明细、进度条与最久已等待 / 平均停留天数；滞留最多的非终态节点加「瓶颈」标记。点卡片或主数字看当前滞留明细，点「已完成」看走过该节点的明细；「已关闭」卡看已关闭明细
- ⚠️ 源表字段名有误导性：last_process_time 记录的是「进入处理」的时刻，早于 PM 经理审批时间，不要按字段名猜顺序
- 在计划号筛选里只选 1 个计划号时，里程碑同步按该计划过滤；选多个时里程碑按全部计划统计（页面会给出提示），与下方表格小计可能不同
- 页面上每个数字都可点：KPI 卡、比率卡、图表柱子、月度趋势、站点条形图、计划表格都能下钻到明细，明细行数与卡片数字严格一致
- 下钻明细被截断时会显示黄色告警条，提示缩小时间范围——不要忽略它
- **每个数字都能悬浮看算法**（2026-11-04）：8 张计数卡的标题 ⓘ 讲这个字段在 SQL 里的判据，数字气泡写明「本数 = 接口 summary 的该字段」以及它是后端在一条 SQL 里用 SUM(CASE WHEN …) 数出来的；3 张比率卡的气泡强调分母（关闭率、超期率都除以总量，开工率 =（总量 − 未开始）÷ 总量），并注明**分母为 0 时后端返回 null → 界面显示 —，不是 0%**
- 两处最容易被误读的口径写在 ⓘ 里：**「已超期」直接采用源表 pmt_overdue 自己的判定，页面不按计划日期/实际日期推算** —— 上游没填这一列时这里恒为 0，不代表真的没有超期；status 在动态建表的 eflow_pm 里有大小写两种写法，判据一律先 UPPER(TRIM(…)) 归一再比
- 「分析明细」之外常驻两张站点表：**Site PM Snag Tracker** 的列表、搜索、列过滤与导出都读取本机 `pm_site_snags` 表；该表由 `pm_site_snag_sync` 每 10 分钟从 eFlow Punchlist 按 `lastModifiedTime` 增量同步，首次和每 24 小时全量对账一次。Snags Description 每个检查项统一为“检查项ID · 检查项名称: 规整后的问题描述”（折叠连续空白、去掉开头项目符号/编号、首字母大写、结尾统一句号，多个检查项各占一行）；Result 取 `relationEntities.result`（1→Pass (1)、2→Fail (2)，未知编码原样显示，多个检查项去重合并，不把 `processResult` 当作 Result）。每张 Punchlist 一行，支持计划/日期筛选与服务端分页。照片字节仍按需从 eFlow 代取。API 未返回的备件、审核人和整改备注显示「—」。Snag 表的待补/占位说明不占内容行，只显示在**标题文字右侧的警告图标**里，点击图标或用键盘激活才展开完整口径。指派/处理人列优先显示姓名：候选处理人与 Process 操作人先查同单名单，再按本机人员目录（`person.objectid` → `name`）还原工号，仍查不到才保留原对象标识，系统账号 `admin`/`auto_robot` 不计入。Snag 表顶部的搜索框对**当前条件下的全部本地命中工单**做模糊搜索（忽略大小写/重音，多词全部命中），列头漏斗做逐列包含过滤；条件先于总数/分页/序号生效，改条件回第 1 页。**“导出全部 Excel”导出当前日期/计划/搜索/列过滤条件下的全部命中行，不受分页限制**；导出列只在全部命中行都没有值时才省略。当前页整列为空的数据列不渲染、不占宽度。实际指派/处理人姓名、照片数量与 Process 操作备注不参与搜索或列过滤，只有带漏斗的列可过滤。本地同步未完成、超过 1 小时未同步或上次有明细读取失败时，页面常驻显示告警
- **Site PM Progress** 只读本机 PG 的 eflow_pm，asset_id/site_name 对应上游 assetId/assetName。先按 PMT 单号保留 last_modified_time 最新版本，再从全表计划选择实际最大季度：标题明确季度优先（如 PM Task for Q4, 2026），无标签时用 PMPyyyymmddnnnn 计划号日期或显式 YYYYQn；同一计划标题季度冲突会报错。此表独立于页面顶部日期/计划筛选；2027 年无更晚季度计划时仍显示 2026Q4。实现出处：backend/services/pm/pm_site_progress.py 的 aggregate_progress / plan_quarter
- 县归属只按 asset_id 精确关联 eflow_site.site_id 取 province_county，避免重名站点放大计数；无法唯一匹配的 PMT 保留「未归属」行并常驻 warning。planned = 该季度去重后的 PMT 单号数，closed = 归一化状态为 Closed 的单数，progress = Closed / PMT × 100；分母为 0 时返回 null、显示 —。这里表示**工单关闭进度**，不宣称所有检查项已完成
- 周完成按已核实的实际关单时间归入带 ISO 周年的 YYYY-Wnn：优先用 last_close_time；为空时，仅当 flm_leader_approve_detail 的最后一次审批动作为 FLM Leader Approve / Approve to Close / Closed，且动作时间与 last_flm_leader_approve_time 一致，才采用该最终关单审批时间。先驳回后批准取最终关单动作；不使用 last_modified_time、last_process_time 或其他流程时间代替。仍无法核实时间的 Closed 会使该县各周显示 —（null）并常驻异常；没有 Closed 的县各周为有效的 0。跨季关闭仍归原计划季度，同时追加实际完成周
- 县表默认每页 15 行；周列表头只显示年周（如 2026-W48），默认取不晚于本周的最近 7 周并倒序、最新周在最前，可切换「全部周」。表格置顶显示后端全季度汇总行（含每周合计），不随县过滤重算。点县级或汇总行数值可下钻对应 PMT，查看 PMT 单号、Site ID/Name、计划、状态与关闭时间；下钻与汇总来自同次接口的全量受控投影。搜索、逐列过滤按 AND 组合，前端全量过滤后分页，改条件回第 1 页；汇总与详情均只导出当前筛选后的当前页及可见列，空数据列隐藏且导出跟随可见列。口径说明默认收起，真实异常常驻；GET /api/pm-analysis/site-progress 读取失败返回 HTTP 502 并显示错误，不回 0。出处：frontend/src/pages/pmAnalysis/PmSiteProgress.tsx、pmSiteProgressData.ts；backend/routers/pm_analysis.py 的 site_progress

#### bp_report（`bp_report`）

BP Cells Report：umlaut 口径的 Bad Performance 小区统计，支持按日/周/月查看并下钻到小区明细。

- 口径（忙时三值）：取「活跃用户最大的那个小时」的 PRB / DL 吞吐 / 活跃用户数判三条件 —— DL PRB 利用率 > 80% 且 DL 吞吐 < 3 Mbps 且活跃用户数 > 2.5；周 = 一周 4/7 天为 BP；月 = 一个月 3/4 个完整周为 BP
- 该忙时口径经 Excel 标定：与 umlaut 明细逐小区一致（Jaccard=1.00）；日均值口径会漏判约 97% 的 BP 小区
- ⚠️ 「平均活跃用户数」只在 RAN_UME 的小时粒度可用，日粒度查询会静默丢弃该列，故走独立通道按小时取数；取不到时该日记「不可判定」，绝不当 0
- 每个数字都能点开下钻：BP 小区数、明细行数、不可判定数、趋势图柱子、四张数字卡、分区图、分层表的 BP 数，行数与展示数字严格一致（同一查询条件）
- 下钻明细表含「站点 ID」（即 ManagedElement ID / 网元 ID）与「站点名」两列，便于把小区落到具体站点；站点名按网元 ID 关联站点库得到，覆盖约 98%，个别查不到的显示 —
- 「全网小区数」列仅 RAN_UME 来源的期可下钻（分母即明细行数）；Excel 来源的期未提供名单，置灰并给出提示
- 「明细行数」列显示 Excel BP Cells List 里该期实际有多少行，括号内是与展示值的差额——上游 Excel 各 sheet 本身就不一致，差异如实展示
- 2023 年与 2024 年部分日期在 Excel 的 BP Cells List 里没有明细，这些期的下钻入口会置灰
- 「最新一期 BP 小区数」卡显示该期 BP 小区数及其占评估总数的比例；「最新一期判定」卡周/月给出是/否，不可判定时会说明成因 —— 本周没过完（等待即可）与本月完整周数不足（如 2026-09 只有 3 个完整周 < 口径要求 4 个，该月永远判不出来，是口径与日历错配而非缺数据）
- 分区（Cluster1~6 / Rural / ERA）只能在 Excel 里维护，RAN_UME 没有这套维度；新增小区若不在字典内会归为 Unknown
- 趋势支持按日/周/月三种粒度切换；切到周或月时若只看到空图，先确认日期范围是否覆盖了有数据的周期
- ⚠️ 下钻明细里的 PRB 利用率 / DL 吞吐 / 活跃用户(忙时) / DL 流量 四列只有 2026-07-22 之后才有：BP Report.xlsx 本身只存日期/网元/小区/分区/频层，从不含这四个指标，只能从上游重新取；而上游对 2026-07-01~07-21 这 21 天没有留存（UME 侧同样只到 07-02 起），故该区间显示 — 且无法补
- 2026-07-22~09-21 的四个指标已从上游补回，这些天的行数因而是「全网小区」而非「umlaut 报告过的小区」，BP 数与该期 Excel 原值相比低约 13~14%，占比分母口径也随之不同
- 数据由 bp_report_sync 任务每天 06:20 从 RAN_UME 增量更新
- **每个数字都能悬浮看算法**（2026-11-04）：「占比」列头的 ⓘ 说明它是汇总表里**该期自己的 bp_ratio 原值**（页面不拿 BP 数 ÷ 全网数再除一遍），每个占比单元格的气泡列出该期分子、分母与明细行数的差额；「最新一期 BP 小区数」「期数」「平均 BP 占比」三张卡标题挂 ⓘ、数字本身挂气泡
- 「平均 BP 占比」这张卡最容易读错，气泡把两个数一起给出对照：它 = **各期占比的算术平均（每期一票，AVG(bp_ratio)）**，**不是** ΣBP ÷ Σ全网；两者不等是口径不同，不是算错。小区数很少的期在这里与很大的期一样重
- 「期数」= 所选区间在该粒度下**实际有数据的周期个数**（一行一个周期），不是自然周期数；切粒度后这个数会变，先核对日期范围是否覆盖了有数据的周期

#### ran_cells_kpi（`ran_cells_kpi`）

RAN 小区 KPI：按制式（2G/3G/4G）看小区的逐日可用率矩阵与月度达标情况。

- 逐日矩阵是「指标为行、日期为列」的布局，页面只展示有数据的日期列
- 制式筛选决定渲染哪几张表，阈值决定达标/未达标判定（默认 99.65%，与后端一致）
- 页面级导出含 `Summary`（每制式一行：月均可用率 / 小区名册 / 有数据天数 / 小区总数 / 达标数 / 未达标数 / 两向占比）+ 每制式一张 `<制式>_Cells_KPI` 逐日矩阵
- Sheet1 刻意叫 `Summary` 而不是 `<制式>_Cells_KPI`，否则会撞名被改写成 `Summary_2`，用户会看到两张像"汇总"的表
- 百分比以数值写出（如 `99.65`）而非字符串 `99.65%`，Excel 里可直接计算
- 下钻弹窗内另有导出按钮（导下钻明细），与页面级入口是两回事
- **每个数字都能悬浮看算法**（2026-11-04）：月度汇总卡的 ⓘ 讲算法、数字气泡讲这一格（几个有效日等权平均、小区-日观测数、名册大小、阈值、**实际数据源** —— 读物化库还是现算原始库由接口 meta.source 说了算）；逐日矩阵 7 个指标各行头挂 ⓘ、每个数字挂气泡（达标多少、未达标多少、多少小区当天无数据）
- 两处最容易读错的地方已写进气泡：**月均是「各日可用率的算术平均」（日等权，不按当天小区数加权）** —— 只有 3 个小区的那天与有 300 个小区的那天一样重；**达标/未达标占比的分母是「当天有值小区数」，不含无数据小区** —— 大面积缺上报时这个比例会虚高
- 本页是**小区级**可用率（2G = 可用信道 ÷（可用+不可用），3G/4G = 服务时长 ÷ 86400），与「站点可用率」页的站点级 UME 原值**不是同一口径**，两处数字不可直接比

#### ran_inventory（`ran_inventory`）

RAN 资产台账：把 RAN UME 的硬件单元、软件包、光模块三类资产按网元整理成一本可查、可导出的登记册（2026-11-18 新增；2026-12-21 起不再写死只统计在线）。后端返回**全部网元**，工具栏第一行的站点状态可选 全部 / Online / Disconnect（默认全部，不过滤）。

- 顶部「数据口径说明」**默认收起**，点开可看到站点状态口径、资产与网元的关联键、硬件分组、机龄算法、没有字典的枚举字段与数据源
- **站点状态筛选在工具栏第一行**：全部（默认，不过滤）/ Online（connectionState = 1）/ Disconnect（其余，上游实测只有 0/1）。卡片与五张图按所选状态切换；台账表、按设备表与导出还会叠加搜索、类型、机龄条件
- 六张卡：网元 / 在册站点 / 硬件资产 / 软件包 / 光模块 / 平均设备机龄。标题的 ⓘ 讲这一张怎么算，鼠标停在数字上给出这一格的构成（当前范围多少个网元、全网在线 / 离线各多少、其中多少条库存状态非 1）
- 五张图：网元类型构成（按所选状态）、硬件资产构成（按单元数）、设备制造年份（按硬件单元）、光模块厂商份额、板卡型号 Top 10
- 台账表可搜索站点 / IP / NE ID，按网元类型筛选，或只留机龄 ≥ 8 年的网元；**状态列**用标签显示 Online / Disconnect；点列头排序；点任意一行打开该网元的硬件 / 光模块 / 软件包明细
- **型号统计**（2026-11-18 补充）：切到「型号透视」，每个型号一列，列头按 板卡 / 射频 / 天馈 分组，组头带该组总量，组内首列是「合计」；可按类别收窄、可调每组列数（6/8/10/12）—— 型号列只取当前筛选结果（含状态筛选）里最多的前 N 个，其余并入「其他」，所以筛到 SDR 不会留一排全 0 的板卡列
- 汇总视图里也带三列型号构成（板卡型号 / 射频型号 / 天馈型号），单元格形如「VBP 2 · VSW 1 · VFC 1」，其余用 +N，悬停气泡给出该网元该类的全部型号与台数
- 型号口径：板卡与射频取 packfunction（VBP / VFC / R9242E 这类可采购型号），天馈取 vendorunittypename —— 天线记录的 packfunction 全是 RETC（电调控制器类），拿它做型号列没有区分度
- **按设备**（台账表下面另有一张「资产台账明细（按设备）」）：在站点汇总的同一批列之后加一列「站点 ID」（网元 nbiId，与显示名括号里的数字相同），再往右是 **Site Type**（`eflow_site.site_information`）与 **2G / 3G / 4G / 5G Capacity** 五列 —— 容量按站点名关联 NGI 四张小区表，按 `antenna_azimuth` 升序把每个扇区压成一个数（2G 累加 `trxnumber`，P=900、D=1800；3G/4G/5G 数 `cellname` 个数），多个频段用 `;` 连接，无数据写 `-`。「板卡型号 / 射频型号 / 天馈型号」三列各按 vendorunittypename 拆成一列一个细型号，列名到 VBPe3p / R9242E M8090 这一级；不按采购族分组，也不并入「其他」。当前筛选里出现过的型号全部单列，单元格只放该网元这一型号的台数，· 表示没有这台设备。**BP** 只收细型号名含 BP 的板卡（如 `1*VBPe1p+1*VBPe3p`），其余板卡（风扇、电源、主控等）在 **BBU Other**，射频仍在 **RRU**，三列都是「数量*型号+…」，方便整行复制。这张表自己有导出，Excel 里的 0 对应屏幕上的 ·
- 「导出 Excel」导出**当前视图 + 当前状态 / 搜索 / 类型 / 机龄筛选结果**：汇总视图出一张台账（含「状态」列与三列型号构成文本），型号透视出两层表头的型号表（板卡/射频/天馈 分组 + 组内合计），都是全站统一的 UNIFIED_EXCEL_V1 格式；明细弹窗里另有导出，按硬件 / 光模块 / 软件包三个 sheet 输出该网元
- 资产表每天约 04:00 由网管刷新一次，服务端缓存 600 秒；点「重新取数」跳过缓存立刻重抓（约 8 秒），不要连点
- ⚠ 上游没有给出 inventorystatus / swstatus / maintainStatus 的取值字典，页面只原样保留、不推断「1 是在网、2 是退网」这类语义；网元明细里只提示「库存状态非 1」的记录条数
- ⚠ 机龄取该网元**最早一台设备**的制造日期，所以「平均设备机龄」说的是设备账龄，不是站点服役年限；「8 年以上」同理按各自最早设备算
- ⚠ 「在册站点」按网元 userlabel 去重，少于网元数是因为个别站点有 2 个网元（如 2G/3G 与 4G 分设），不是漏数
- ℹ 04:30 的「RAN 资产台账按设备邮件」仍固定只发 Online 网元（与页面同源，但不随状态筛选变化）；Excel 与截图同页面导出列，含「状态」列（均为 Online）

#### 丢包看板（`packet_loss`）

LTE 丢包看板（RAN UME SDR / IPRAN IPPD）：最近 7 个完整自然日、小时粒度，当天没过完不展示。

- 口径与 Packet_Loss 自动化 Excel 报告完全一致；Popover 可查看口径说明
- Switch 控制是否包含 OK 站点；支持下钻明细与拓扑叠加
- 桌面布局（2026-11-11 按线框图重排）：左 2/3 是丢包地图卡，右 1/3 竖排状态饼图 / 每日趋势 / 区域分布三图，底部全宽 Top 站点表；窄屏纵向堆叠
- 地图带县底色（不透明度 0.2，即 80% 透明）与县名标签（仅宽屏显示），道路与地名默认关闭；**点站点圆点下钻**：统一弹窗展示该站最近 7 个完整日的每日 Max / 中位丢包图与最后一个完整日的逐小时明细表，可搜索、可导出 Excel
- **每个数字都能悬浮看算法**（2026-11-04）：六张状态卡的 ⓘ 与数字气泡同源（判据在采集层落的 FinalStatus：STATUS≠OK 且 Last 1 day Max PL ≥5 / [1,5) / [0.5,1) / [0.1,0.5) 分别是 Critical/Major/Minor/Warning，STATUS=OK 强制归一为 No Packet loss），页头 Affected Sites / 粒度标签也挂了气泡
- 三处最容易核对不上的地方直接写进气泡：**状态饼图含无坐标站点、区域柱图只统计非 OK（含 Minor/Warning）、顶部 Affected Sites 只是 Critical + Major** —— 三个集合不同，数字不该互相对账
- 每日趋势的中位数**只取当天 >0 的读数**（逐小时丢包约 59% 是 0，全量取中位会被压成 0 失去意义）；而 Top 站点用的是**含 0 的每站点中位**（否则「半天全断」与「整天全断」同为 100，失去区分度）—— 同名「中位数」两种口径，气泡各写各的
- 本页原先有两份自写气泡（复制按钮、主题色、强调渲染各自一套），已删除并统一走 `components/MetricExplain`；下钻「共 N 行」气泡写明它是搜索框筛过的行数、接口按上限截断
- **站点类型过滤（2026-11-17）**：Packet Loss Status 横幅右侧的下拉按主数据站点类型（ERA / COOL / NORMAL，取 `eflow_site.site_type`；口述的 `COOLI` 在库里就是 `COOL`）筛选，**整页数字一起变** —— 站点总数、Affected Sites、六张状态卡、饼图、区域分布、每日趋势、Top 站点、地图圆点与图例、点击下钻的明细全部换成选中档位。**默认档位是 NORMAL**（用户口径），需要看全网时切到 `All`。下拉里的两个数是「被丢包监控的站点数 / 主数据站点总数」，恒为全量分布（切档不变），实测 ERA `197/216`、NORMAL `520/600`、COOL `0/64`。**COOLI 的分子是 0 不是漏做**：64 个 COOL 站在 UME 网元清单里都在，但丢包数据只来自 `SDR_IPPD` / `ITRAN_IPPD` 两个 IP 承载模板，这些站在源表 `packet_loss_data` 里一条读数都没有（按编码、按站名模糊查均为 0），下拉里因此置灰；在 eflow_site 里按编码和名称都找不到的站点归入「未匹配主数据」（4 个），保证 197 + 0 + 520 + 4 = 721 与「全部」对得上

#### prtg_links（`prtg_links`）

PRTG 核心链路健康度看板：只读 PRTG（GRAPHER-ISP）25 个传感器（24 个 SNMP Traffic 64bit + 1 个 Ping），按所选时间窗看链路状态、流量、错误 / 丢弃、可用率与容量利用率；点任意链路查看传感器信息、站点映射、最近状态事件与 In/Out/Total 时序。

- 顶部 KPI 是时点快照：传感器总数 / Up / Unusual / Down、平均可用率（仅有可用率样本的传感器算术平均）、异常链路数；数据新鲜度取采集器最近一次成功时间，超过 5 分钟会常驻提示「已过期」
- 时间范围切 5 分钟 / 24 小时 / 7 天 / 30 天：5 分钟读 60 秒原始采样，24 小时读 5 分钟聚合，7/30 天读小时聚合；范围只影响趋势与详情时序，KPI 不随时间窗变化
- In / Out / Total 为 Mbps（后端由原始 byte/s 换算）；Errors / Discards / Unicast 是 PRTG 给的区间速率（#/s），不是累计计数器，不需要前端差分
- 容量来自 snmp_ifspeed / manual，缺失时显示「待补全」；利用率按 max(In/Cin, Out/Cout) 计算，不用 Total/容量，容量缺失时利用率显示「—」
- **每个列头都有 ⓘ 讲这一列怎么算，数字悬浮给出这一格的接口字段与采样时间**（2026-11-24）；取不到的字段显示「—」，不补 0；所有时间为 UTC
- 按页刷新建议间隔 60 秒（与 PRTG 采集节拍一致），可在顶栏自行开启 / 关闭
- **PRTG 日志与异常原因**（2026-11-26）：状态列悬停直接给 PRTG 的原因（Unusual 时是「1 天平均 213 Mbps，低于同星期几常态」这类基线判定，标签带 ↑ / ↓）；「24h Down / ICMP 超时 · MTTR」列来自 PRTG 日志——PRTG 自身只留约 30 天，后端每 5 分钟增量采集并长期保留（默认 730 天）；点链路的详情里有「PRTG 日志」，可按 ICMP 超时 / SNMP 无响应 / 异常偏低 / 偏高筛选
- **Key Link 页签**（2026-12-02，2026-12-05 改为 7 天）：读 PRTG 地图 control1（id 2389，View Map）上的流量图。默认「跟地图」：每张图用 PRTG 那张图自己的时间窗（多数 Live Graph 2 小时，TOTAL TRAFFIC ON AAA eth12 是 24 小时；24 小时图用 5 分钟平均，避免 1 分钟空格子被画成 0）。「7 天」读本机已保存的 5 分钟曲线（后台增量补数，打开时不再向 PRTG 拉 7 天），横轴带日期。青色面积是 Traffic In，粉色线是 Traffic Out，单位 kbit/s；Min/Max 只标 In。地址可用 `?page=prtg_links&view=key`。图题取自地图 SVG 标题。**图表按图名倒序排列**（2026-12-06 起按名字排，2026-12-07 改倒序）：忽略地图对象名前的 `(00N)` / `to` 编号前缀，`YAKRO_LAG` / `YAKRO-3` / `YAKRO-2` / `YAKRO-1` 这类同一站点的图排在一起、整体 Z → A（标题仍显示原始图名）
- **设备事件**：同一设备 120 秒内相继 Down 的传感器合并为一条（例：一台交换机 16 个端口传感器依次 Down 只算 1 次），分「设备不可达 / SNMP 管理面 / 单链路」三类，展开看每个传感器的 Down / 恢复时间；未结束事件显示「未结束」而不是 0；与「异常链路数」口径不同，两者不对账

#### site5g（`site5g`）

5G 站点告警与指标：左侧地图显示 NGI 5G 工参里的**全部 5G 小区**（与位置页「工参 → 5G 小区」同一份数据，65° 扇面 + 频点配色），右侧是 5G 站点当前告警（`realtime_alarm`，按站点命中 5G 工参）与**全网 5G 指标**（`ran_kpi_15mins` 的 5G 页签，Object Group=all，即全部 5G 站点汇总）。点地图上的扇面或站点圆点，弹窗按扇区展示该站点的**全部 9 项指标**——数据实时取自 RAN UME，不落库。

- **默认视图**：地图画全部 5G 站点，右侧直接给出「全部指标（ALL）」的 9 张全网曲线卡，不需要先选站点。每张卡画今天（Day0）/ 昨天（Day1）/ 7 天前（Day7）三条 15 分钟曲线，卡头标签给出今日与昨日同时段的环比
- **告警口径**：右栏告警取 `realtime_alarm` 当前未清除告警，按 `site_id` / 站点名命中 5G 工参站点后聚合；**不按告警看板的 tech 字段筛**——该字段由 type / restypename 推断，5G 消息常常没有 type，会被落到 OTHER / 4G。右栏只留四张统计卡（当前告警 / 受影响站点 / 严重+主要 / 5G 站点数），不画站点条形图。点卡片上的数字下钻：告警数打开告警明细，站点数打开站点清单，行数与卡片数字一致；点明细里的站点名可继续打开该站的扇区指标
- **点站点**：点扇面或站点圆点打开弹窗，走 `POST /api/site-kpi-rt/query`（tech=5G）实时查 RAN UME，按扇区分页展示全部指标；默认近 2 天，可改 1/2/3/7/8 天。窗口越大取数越慢（UME 不支持单站过滤时按天切片拉全网再本地过滤）
- **指标单位**：PRB 利用率原始值是 0~1 的比例，图上 ×100；业务量原始单位 MByte，图上 ÷1024 换成 GB。全网卡与站点弹窗使用同一份指标清单与同一套图表构造，曲线名 / 载波配色一致
- **地图操作**：滚轮缩放、拖动平移；工参频点图例在右下角，可逐个勾选显隐；站点圆点颜色表示当前告警等级（红 = Critical/Major，黄 = 其他等级，绿 = 无告警）
- **按页刷新**：建议间隔 60 秒（告警随 eFlow 分钟级同步），已登记为原地刷新——到点只重取告警与指标，不重建地图、不把视野打回全国

#### 电池看板（`battery`）

站点电池健康度 / SOC / 充放电状态与告警明细。

- 第一维度是「数据新鲜度」：默认只统计 24 小时内的新鲜读数（battery_kpi_sync 每小时 :05），关闭「仅新鲜」会混入旧数据导致失真
- 点站点名下钻电池明细与历史读数；支持导出 Excel

#### ume_in_kpi（`ume_in_kpi`）

客户业务 KPI 看板：从 UME 门户（172.17.208.1:28808）抓取 Dong customer 周度业务指标，覆盖 IVR / P4M / VC / USSD / PPS / CPU / Memory 共 7 个模板（1 天粒度）。除业务量与成功率外，本页把失败按「系统侧 / 用户侧」归因——只有系统侧失败率与资源利用率会触发告警，因此像 PPS 的「余额不足」、USSD 的「用户失败」这类业务正常结果不会被误报为故障。

- 顶部「立即同步」手动触发一次抓取（约 10~60 秒）；日常由 ume_in_kpi_sync 任务每天 05:45 自动同步
- 「近 7 / 14 / 30 天」切换趋势回看窗口；表头可排序、可按状态筛选
- 业务 KPI 表点行首展开，查看每个 SERVICE 的业务量、成功率、系统侧/用户侧失败与失败原因标签
- 「失败率构成」按归因堆叠显示各 KPI 的失败率；「成功率多日趋势」看逐日变化
- 资源利用率以「日均」判定（≥80% 关注、≥90% 异常），峰值仅作参考——瞬时打满属正常尖峰
- 「导出 Excel」输出 6 个 sheet：KPI 汇总 / 服务明细 / 失败分解 / 资源 / 趋势 / 告警
- **概览七张卡与资源行的数字都能悬浮看算法**（2026-11-04）：最要紧的一句是**每张 KPI 卡只聚合「最新一天」**，概览里的总业务量 / 总失败 / 系统侧 / 用户侧是**把这些最新一天的值相加**，**不是所选天数窗口的累计** —— 上方写着「近 30 天」也别读成 30 天总量（气泡第一行就写这个数出自哪一天）。资源「日均 / 峰值」同样是最新一天各 SERVICE 行的平均与最大值
- 判色**只看系统侧**：有失败原因列的 KPI 用「系统侧失败 ÷ 请求数」判，没有的用成功率判，非告警类恒为 info。用户侧失败再多也不会染红，只在 info 里提示 —— 别把「没有红」读成「用户侧没问题」
- 阈值以接口下发为准（默认成功率 99%、系统侧失败率 0.1%、资源 80%，可用 UME_IN_* 环境变量覆盖）；「告警数」是前端从告警列表里剔掉 info 级后的条数
- **每个数字都能悬浮看算法**（2026-11-05）：八张 KPI 卡的角标 ⓘ 与大数字共用一份文案（鼠标停在数字上也问得到）；三枚告警徽标、四张分布图标题也各挂了说明
- 这八张卡**确实是前端算的**，而且是刻意保留的（已与用户确认）：接口 `/api/battery-dashboard/all` 的 `kpi` 是**不带任何筛选的全量值**，而页内六个筛选器要求卡片即时联动。2026-11-05 逐值对拍写进气泡：`新鲜数 / 新鲜率 / 放电中 / SOC 危急 / 劣化 / 过期` 与五种分布两边**逐桶相等**，均值只差小数位数（前端 1 位、接口 2 位）；**只有「电池数」与「站点数」是两套语义** —— 仅新鲜开着时卡上 352 / 48，接口全量是 1532 / 208。不等通常是筛选正在生效，不是数据错
- 两处「同名不同源」写在分布图的 ⓘ 里：**SOC 分桶边界写死在前端（20 / 50 / 80），不跟可配阈值 `soc_critical` 联动**（同一页两个「20%」来源不同，改配置只有卡片跟着变）；**健康度分桶跟阈值走、但桶标签文字写死**（`80-90%` / `90-95%`），改了阈值标签就会与区间不符，以 ⓘ 里的判据为准
- 三枚告警徽标数的是「筛选后站点集合」上的告警条数，接口另有不随筛选变化的 `alarm_summary`；告警列表有 2000 条上限，命中时这里的计数偏小

#### cn_kpi（`cn_kpi`）

CN KPI 看板：原 FineBI「CN KPI」看板的原生重建，23 个组件（VLR / Voice / Data 用户数、呼入 / 呼出应答率、国际 MOU、MGW32 资源利用率与资源占用、USSD 成功率、位置更新成功率、USPP / MSC / xGW 利用率、FDD / TDD 流量、RG-6/11/12/30 等）。数据经远端只读 SQL API 读 db_ps_cs_cn，不依赖 my-finebi 进程。⚠ 本页数据来自两条彼此独立的流水线：人工导出的 _EMS 表（会停摆，且**粒度随导出区间变化**）与自动同步的 _UME 表；因此取数会逐级降级，并在卡片与页头**显式标注粒度**。呼入 / 呼出应答率、国际 MOU、MGW32 两张卡（2026-11-20 新增）只有人工导出的 _EMS 表，**既没有 _UME 孪生表也没有 1month_* 月表**，停止导出时会直接空掉（不换源、不填 0）；MGW32 是小时粒度、图上按天取算术平均（不是峰值），且不含今天（今天只有已完成的若干小时）。

- 默认为「近 31 天」；改时间区间后点查询，月粒度组件会自动改用近 13 个月窗口
- 卡片右上角橙色「月粒度」标签表示该点代表一个月，**不是某一天**；金色「已切源」表示原表停更、已改用自动同步的同名数据源
- 页头橙色告警条会列出所有降级组件及成因，看到它请先确认是否有人需要重新跑一次网管导出
- 「导出 Excel」输出各组件数据与执行口径（SQL），便于与网管侧对账
- **每个数字都能悬浮看算法**（2026-11-04）：组件卡标题的 ⓘ 与页头「数据最新日期」那排数字的气泡都写明「图上的点是后端 SQL 返回原值，本页不做二次计算（不补点、不平滑、不换算单位）」，并列出**返回行数、实际粒度、是否降级（降级时给出原表名）、以及后端实际执行的那条 SQL 原文（可一键复制去核对）**
- 粒度是**由返回数据的日期间隔推断**的、不是写死的：月表那一级直接记为 month。所以看到 1~2 个点要先看气泡里的粒度行，别按「最近两天」读
- 页头统计点开的三件事：数据源是远端只读 HTTP API（不是本机库）、组件总数与耗时是否缓存命中、失败数**只算三级数据源全部报错的组件**（空态不算）

#### cn_kpi_5mins（`cn_kpi_5mins`）

CN KPI 5 分钟看板：把「今天（Day0）」「昨天（Day1）」「7 天前（Day7，与今天同一个星期几）」叠在同一张图上，对比同一时刻的核心网 KPI 走势。数据由任务 cnn_kpi_sync_5mins 每 15 分钟采集一次（窗口为昨天 00:00 至现在），写入 db_ps_cs_cn 的 5mins_* 新表，与按天/月的 CN KPI 看板互不影响。⚠ 本页是**混合粒度**：Voice / VLR / Data / 4G FDD / Free Rating 为 5 分钟粒度；xGW License、xGW CPU、3G FDD 因原模板无 5 分钟档，走上游 2026-10-19 补建的 15 分钟档模板。

- 每张图最多三条线：Day0 今天、Day1 昨天、Day7 七天前（同一个星期几，用来看「这周比上周同一天的同一时刻是涨了还是跌了」，比单纯跟昨天比更不容易被周中/周末的差异误导）；横轴为时刻（HH:MM），同一个横坐标即同一时刻
- Day7 依赖库里已攒下的历史：采集窗口只取「昨天 → 现在」，但写库是 upsert 且不清理，所以每个日子在其次日被采到后就永久留下 —— 库里攒够 8 天才画得出 Day7，不足时页头只列已有那几天并明说，需要更早的历史得做回补
- 页面无需选日期：窗口固定为「今天 + 昨天 + 7 天前」，每 15 分钟随任务自动更新一次（可在顶栏设置自动刷新）
- xGW License / xGW CPU / 3G FDD 三张卡片的点是 15 分钟间隔（比其他图稀疏 3 倍），这是上游模板档位决定的，不是数据缺失；页头蓝条会提示
- **每张组件卡的标题都能悬浮看这一格怎么算**（2026-11-04）：ⓘ 里按组件逐条写清聚合式 —— VLR / Voice / Data / 4G·3G·RG 系列是 **SUM**（RG-6/11/12/30 是同表按「Measurement Object」拆开，四张卡互不重叠；字节列已在 SQL 里 /1e9 换算成 GB），而 **xGW License 与 xGW CPU 是 AVG，即百分比的算术平均，不是加权也不是峰值**。三条线的日切与横轴都取 End Time（不是 Begin Time），窗口只有**今天 / 昨天 / 7 天前这三个日子**，不是连续 7 天
- 「vs 昨日 ±%」点开后先说明它是**前端**算的（接口不下发 pct）：今天 00:00→此刻的均值 对比 昨天截到同一时刻的均值，±10% 以内为灰、超出标橙；今天或昨天在该时段没有点、或昨天均值为 0 时直接不显示
- 页头的「N/N 个组件有数据」「耗时 / 缓存」「失败 N」三枚标签也都能悬浮：空态与失败都**不计入**「有数据」，失败只算查询报错的组件
- 「导出 Excel」每个组件一张表，按时刻展开 Day0 / Day1 / Day7 列（只出该组件实际有数据的日子），便于对账

#### cn_hourly_kpi（`cn_hourly_kpi`）

CN 小时 KPI 看板：xGW 会话/吞吐容量与 MGW/MRFP 资源利用率的**小时粒度**视图，可按日期区间（默认最近 7 天、上限 31 天）回看。数据源是 UME 网管「KPI 模板管理」导出件 KPI Template.xlsx（2026-11-17 新建模板批）解析出的 4 个模板，另有 1 个模板来自 xlsx 之外（DNS_SUCCESS_RATIO_OSS_updated），共 5 个模板，由任务 cn_hourly_kpi_sync 每小时 :05 以 gr=3600 并行拉取（5 个模板，约 3 分钟），写入 db_ps_cs_cn 的 <模板名>_UME 五张表。口径（2026-11-18 定，Capacity 于 2026-11-20 加入）：Resource_Utilization 与 Resource_Capacity 两族模板各自内部重复，每族只保留一张承载表（CS_MRFP96），两族都覆盖全部网元；Object Scope=ALL，数据覆盖全部网元。

- 页面 7 张组件卡：xGW PFCP 会话用量、xGW 会话占用率(%)、xGW 吞吐用量(Mbps)、xGW 吞吐占用率(%)、MGW/MRFP 的 TONE/TC/RTP 利用率(%)；前四张的线是 xGWU22/xGWU122 两个网元（占用率为全 NE 合并的 ALL 线），后三张的线是 MGW_91/MGW_92/MRFP_96 三个网元
- 日期区间用右上角区间选择器改（含端点），改完立即重新取数；上限 31 天（与回补窗口同档）
- **每张组件卡的标题都能悬浮看这一格怎么算**：ⓘ 按组件写清聚合式 —— 会话/吞吐用量是按网元小时的 SUM，占用率是 SUM(已用)×100÷SUM(授权) 的全网元加权，资源利用率是上游复合 KPI 直接返回的原值（公式如 100*C408230024/(Gr*C408230021)，Gr=3600 秒），页面不做二次换算
- 首次上线的一个月历史由回补命令生成：python -m backend.services.cn_kpl.cn_hourly_kpi_service --days 31；此后每小时 :05 增量（5 个模板并行，默认 2 天窗口）自动补新
- 页头标签「N/N 个组件有数据」「日期区间」「失败 N」都可悬浮：空态与失败不计入「有数据」
- 「数据口径说明」默认收起（点标题展开）：模板来源、Utilization/Capacity 取舍、Object Scope=ALL 与利用率公式都在里面
- 「导出 Excel」每个组件一张表，按小时展开各网元列，便于对账

#### international_traffic_by_trunk（`international_traffic_by_trunk`）

International Traffic by Trunk：按两个页签展示国际中继小时流量——by MO（按指标，每个 MO Location 一条线）和 by KPI（每个 MO Location 一张图，每条线一个指标）。数据来自本机 PG 的 cn_kpi.International_Traffic 表，由外部脚本 international_traffic_hourly.py 从 OSS 导出的 International_Traffic CSV 写入；只保留所有指标列均不为 0 的行。

- by MO 页签：7 张面积图分别对应 7 个指标（Outgoing/Incoming/Total MOU、呼叫尝试次数、应答时长、应答次数等），每张图里每个 MO Location 一条线
- by KPI 页签：每个 MO Location 一张面积图，每条线是一个指标的趋势；缺失小时显示为空白，不强行连线
- 日期筛选右侧可按 MO Location 与指标多选过滤，清空选择等同全部；过滤同时作用于 by MO 与 by KPI，图表配色保持不变
- 顶部日期区间默认取表内最新数据往前 7 天，上限 31 天；鼠标悬停可看到同一时刻各 MO Location（by MO）或各指标（by KPI）的取值
- 每日图表邮件采用 by KPI 视图（每个 MO Location 一张图，每条线一个指标）
- 口径说明默认收起（点 ⓘ 展开）；数据更新频率取决于外部脚本运行，建议刷新间隔 5 分钟

#### cs_cn_kpi（`cs_cn_kpi`）

CS CN KPI 分组看板（语音域）：把 CS 侧的 CN KPI 按**数据来源**分成 EMS（人工导出）与 UME（自动同步）两段，逐项一张图。EMS 段 12 张：Voice / VLR / USSD 成功率 / 位置更新成功率 / License 占用 / MTN MOU / 呼出通话保持时长（CHT）/ 呼入·呼出应答率 / 国际 MOU / MGW32 资源利用率 / MGW32 资源占用；UME 段 8 张：MRFP96·MGW92·MGW91 三个网元的资源利用率与资源容量、VLR 用户数、Voice 流量。数据经远端只读 SQL API 读 db_ps_cs_cn，**不换源**：EMS 段只读 *_EMS 表、UME 段只读 *_UME 表，表缺了就空态并写明表名，不拿另一条流水线顶替、不填 0。

- 页面按 EMS / UME 两段排列，每段标题右侧写明这一段的写入链路与该段空态数量；空态卡片会直接点名缺哪张表
- 日期区间作用于所有日/小时/15 分钟组件；**月粒度组件固定近 13 个月**，卡片标题旁有「月粒度」角标
- 卡头 ⓘ 写明数据表、实际粒度、返回行数与**后端实际执行的 SQL**（可复制核对）；本页不做二次计算
- MGW91 / MGW92 / MRFP96 三个网元的 Utilization 与 Capacity 分别共用一张 UME 表（三张模板参数相同、Object Scope=ALL），页面按 NE 过滤得到各自视图；Capacity 卡画 used 三条线（可用量在同表且基本恒定，不叠画；used/available 的百分比看同组利用率卡）
- 时间键取统计区间**左端点**（EMS 用 Start Time、UME 用 Begin Time），与原 CN KPI 页的 End Time 口径不同，详见「数据口径说明」
- 「数据口径说明」默认收起（点标题展开）；「导出 Excel」总览 + 每个组件一张宽表，便于对账

#### ps_cn_kpi（`ps_cn_kpi`）

PS CN KPI 分组看板（分组域）：把 PS 侧的 CN KPI 按**数据来源**分成 EMS（人工导出）与 UME（自动同步）两段。EMS 段：TDD 流量（GB）；UME 段 12 张：xGW 吞吐容量、xGW 会话容量、xGW CPU（15 分钟与日两个粒度）、xGW License 占用（15 分钟与日两个粒度）、数据用户（2G/3G/4G/5G）、DNS 成功率、RG-6/11/12/30 流量（日与月两个粒度）、4G FDD、3G FDD。数据经远端只读 SQL API 读 db_ps_cs_cn，**不换源**：EMS 段只读 *_EMS 表、UME 段只读 *_UME 表，表缺了就空态并写明表名。

- DNS Success Ratio 卡片自 2026-11-20 起有数：按 UME 请求体补上了 DNS_SUCCESS_RATIO_OSS_updated 的同步配置（templateid 1649220598196 / motid 4927 / items cn.xgw.49270004，gr=3600），由 cn_hourly_kpi_sync 每小时写入 DNS_SUCCESS_RATIO_OSS_UME；图上按小时对 xGWU22 / xGWU122 取算术平均，区间内约有 700+ 个小时点
- xGW CPU / License 各有 15 分钟与日两个粒度：15 分钟卡保留原始时间点看毛刺，日卡是对小时表按天取平均的概览；月粒度 RG 卡固定近 13 个月
- xGW 吞吐/会话容量卡同时画 used 与 authorized 两条线，差值即余量；RG-6/11/12/30 按 Measurement Object 拆成四条线（与 CN KPI 页的四张 RG 卡同源同口径，这里合成一张）
- 卡头 ⓘ 写明数据表、实际粒度、返回行数与后端实际执行的 SQL；本页不做二次计算
- 「数据口径说明」默认收起（点标题展开）；「导出 Excel」总览 + 每个组件一张宽表，便于对账

#### cs_cn_kpi_15mins（`cs_cn_kpi_15mins`）

CS CN KPI 15 分钟看板：**只取 UME**，把今天（D0）/昨天（D1）/7 天前（D7，同一星期几）三条曲线叠在同一张图上，横轴为 15 分钟桶（00:00 / 00:15 / …）。指标与 ?page=cs_cn_kpi 的 UME 段一一对应：MRFP96 / MGW92 / MGW91 的资源利用率与容量、VLR 用户数、Voice 流量。数据经远端只读 SQL API 读 db_ps_cs_cn 的 *_UME 表，不出现 EMS；窗口固定，不随页面日期变化。

- 每张卡只画**一个指标**（TONE、TC、RTP、used 各自一张卡），固定三条线：D0 今天、D1 昨天、D7 七天前；颜色与线型都区分日子（D0 绿实线 / D1 蓝虚线 / D7 青点线）。横轴是时刻，同一个横坐标即同一时刻
- 源粒度以卡头角标为准：MGW/MRFP 的资源卡是**小时源**（只在整点有点，不做前向填充）；VLR / Voice 是 5 分钟档按 15 分钟桶聚合；上游原生 15 分钟档的资源卡在 PS 页
- D0 只到最近一次采集时刻，末端比 D1/D7 短是采集时延、不是缺数；D7 能否画出取决于库里已攒几天，缺哪天就少哪条线，不补零
- 页头三枚日期标签就是本次窗口的 D0/D1/D7 日期；「导出 Excel」按时刻展开，每个组件一张表
- 「数据口径说明」默认收起（点标题展开）：只取 UME、日切取 Begin Time（左端点）、比率取平均而流量取 SUM、三种源粒度的差别都写在里面

#### ps_cn_kpi_15mins（`ps_cn_kpi_15mins`）

PS CN KPI 15 分钟看板：**只取 UME**，D0/D1/D7 三条曲线叠画，横轴为 15 分钟桶。指标与 ?page=ps_cn_kpi 的 UME 段一一对应：xGW 吞吐容量、xGW 会话容量、xGW CPU（Current/Mean/Peak）、xGW License 占用（PFCP 会话 + 吞吐）、数据用户（2G/3G/4G/5G）、DNS 成功率、RG-6/11/12/30 流量、4G / 3G FDD。参考页的三张日/月重复视角（License 日、CPU 日、RG 月）不搬过来 —— 在 15 分钟页上是恒定直线，仍在 ps_cn_kpi 看。

- 每张卡只画**一个指标**（Used/Authorized、2G/3G/4G/5G、RG 组各自一张卡），固定三条线：D0 今天、D1 昨天、D7 七天前；颜色与线型都区分日子（D0 绿实线 / D1 蓝虚线 / D7 青点线）
- 源粒度以卡头角标为准：xGW CPU、xGW License、3G FDD 是**原生 15 分钟**；Data Subscribers、4G FDD、RG 是 5 分钟档按 15 分钟桶聚合；xGW 吞吐/会话容量与 DNS 是**小时源**（只在整点有点）
- 比率/百分比取桶内算术平均（不是加权、不是峰值）；流量字节按桶 SUM 后 /1e9 换算 GB；用户数这类 gauge 先按时刻把网元加起来再对桶内采样取平均，不重复相加
- 流量卡（RG-6/11/12/30、4G FDD）要求 15 分钟桶**采满 3 个 5 分钟采样**才画：上游约滞后半小时，最新那个桶常只有 2/3 个采样，照原样画会像「最后一点掉了三分之一」（2026-11-23 实测 RG-6 1.357 vs 满桶约 2.0）；没采满的桶整桶不画，下一轮采满后自动出现，所以这两类卡的 D0 末端比均值卡早一格属正常
- D0 只到最近一次采集时刻，末端比 D1/D7 短是采集时延、不是缺数；D7 能否画出取决于库里已攒几天
- 「数据口径说明」默认收起（点标题展开）；「导出 Excel」按时刻展开，每个组件一张表

#### ran_kpi_15mins（`ran_kpi_15mins`）

RAN KPI 15 分钟看板：只有 2G / 3G / 4G / 5G 四个页签，按模板指标铺卡片，每张卡把**今天（D0）/ 昨天（D1）/ 7 天前（D7，同一星期几）**三条曲线叠在同一张图上，横轴为 15 分钟时刻；数据由任务 ran_kpi_15mins_sync 每 15 分钟从 RAN UME 取 4 个 NOC Platform 模板（*_NW_KPI_Monitor_NOC_Platform），Object Group = all（全网汇总）、gr=900，写远端 ran_kpi_daily.sqlite3 的 ran_kpi_15mins 长表。2026-12-24 起另设门户 **no=96「MRNC KPI 1Hour」入口**（?page=ran_kpi_15mins&tab=CPU）：只显示 **CPU / DSP / USP / EGPB 四个 RNC 小时页签**，不显示 2G/3G/4G/5G；任务 rnc_kpi_hourly_sync 每小时 :27 从 RAN UME 取 MRNC 的 4 个 NOC Platform 模板，Object Scope=ALL、Object Group 取模板默认最细对象层、gr=3600（1 小时），写 rnc_kpi_hourly 长表；每张卡画最近 7 天，**每条线是一个 BSC/RNC**，同一 RNC 下多个物理对象按 Max/Peak 取最大、其余取平均。

- 页签按制式切换（2G / 3G / 4G / 5G）；切到哪个制式才取哪个制式的数，来回切不重复拉，刷新与自动刷新只重取当前页签
- 每张卡固定三条线：Day0 今天、Day1 昨天、Day7 七天前；颜色即日子（绿 / 蓝 / 青），横轴是时刻，同一横坐标即同一时刻
- D0 只到最近一次采集时刻，末端比 D1/D7 短是采集时延、不是缺数；D7 能否画出取决于表里已攒几天（首轮回补 8 天），缺 Day7 时页头会明说，不补零
- 比率型指标（成功率、掉线率、利用率、可用率等，模板 datatypeshow=7）上游给 0~1 比例，页面 ×100 显示为百分比；其余指标按模板单位原样展示
- 卡头 ⓘ 写明指标原名、粒度、Object Group 与源表；卡头「较昨日同时段」由前端按接口原始行现算（昨天截到今天最后时刻，同时长比较）
- 「数据口径说明」默认收起（点标题展开）；「导出 Excel」总览 + 每个指标一张宽表（时刻 × D0/D1/D7），百分比列已 ×100
- MRNC KPI 1Hour 入口（门户 no=96）：只有 RNC 四个页签（CPU / DSP / USP / EGPB），1 小时粒度、最近 7 天滚动窗口，每条线是一个 BSC/RNC（不是 Day0/Day1/Day7 三条线）；切换页签才取数，支持刷新、导出 Excel；no=90 入口仍只有 2G/3G/4G/5G
- RNC 卡头角标标明「取对象最大值 / 取对象平均」：Max/Peak 指标取同一 RNC 下对象最大值（如最忙 CPU 的小时峰值），Mean/Utilization 指标取对象算术平均；缺数据留空不补 0

#### UME iMonitor 大屏（`imonitor`，iframe 页）

UME iMonitor 大屏（guard-imonitor-iui，screen_id=1）：把 UME 门户（172.17.208.1:28808）的原版监控大屏原样嵌进 myapp，保留其全部图表与交互。页面经 nginx 8088 反代到上游（门户独立端口方案），首次进入会由注入脚本自动完成 em-portal 登录（账号取自 Settings → 凭据的「UME 客户业务 KPI 门户」，即 ume_in），无需手工输入；登录页的 frame-bust 已在反代里中和、iframe 另加 sandbox，保证登录过程不会把 myapp 外壳冲掉。

- 首次进入约 3~6 秒完成自动登录后出图；会话有效期内再次进入直接秒开
- 会话过期时大屏 SPA 会自己跳登录页，注入脚本自动重新登录并把 iframe 拉回 screen_id=1，全程无需干预
- 工具条「重新登录」强制重走一次门户登录（换账号 / 门户把会话顶掉时用）；「刷新」只重载大屏页面
- 「新窗口打开」在独立标签页里看这块大屏（与页内共用同一份浏览器会话，Cookie 按主机共享、不分端口）
- 自动刷新（顶栏）到点后由本页在 iframe 内原地重载，不会整页闪白；该页已登记在 AR_SOFT_REFRESH_PAGES
- 上游把 Content-Security-Policy: frame-ancestors 设为 self，故必须走反代（nginx/portal_ume_in_8088.conf）而不能直连；反代端口 8088 与 nginx 配置、PROXY_PREFIXES 三处需保持一致

#### GIS地图（`gis`）

站点地图：告警/工单在地图上的分布、拓扑线、区域面与多维筛选（历史/工单口径）。

- 区域下拉 + 图层 Tag 开关筛选；图例点击可隐藏该类图层；时间支持分段切换与自定义区间
- 地图左上角「图层」只留人员（默认关：现场登记位置，不是实时定位）。地名和道路不在开关里：放大到 10 级起出现道路和村镇名，12 级起出现更小的地名；缩回全国视图会自动消失
- 地图右上角有一张「站点类别」卡片（2026-11-30 起，与人员位置地图同一位置、同一张卡、同一份数据）：列出维护分类 / VIP 站点 / HUB 站点 / 传输类型四组（取值和站点数都来自数据库），**默认一项都不选**；点某一类就在地图上把这些站点圈出来（组内并集、组间交集），再点取消，「清除」回到一个都不显示。点卡片标题可折叠；左上角的图层开关、区域排名与左下角图例位置都不受影响
- 类别圈只描外框、填充几乎透明，**不会盖掉站点本身的告警颜色**，也不影响点站点开抽屉（点击穿透到站点圆点）
- 「高级筛选」面板第一格是「站点名称」输入框：按名称片段模糊匹配（不区分大小写），其余是区域/等级/站型/FME 等下拉；
- 筛选后统计同步变化：站点总数与 ERA/COOL/NORMAL 分档、地图图例、县块颜色与县名标注、右上角「MAINTENANCE ALERTS」区域排名条都按筛选后的站点重新统计，不再显示全量数字；
- 点站点打开右侧抽屉，四个页签明细可搜索、可导出 Excel
- 抽屉「基本信息」含 **电源状态**（与 ?page=ipt_power 同源）：连接状态每 5 分钟刷新全站，SOC / 电压 / 负载等取最新快照（每轮全站采集 popup KPI，上游承压时按环形游标轮转续采，等效每站 5~15 分钟）；站点名匹配不到 IPT 站时显示 —；口径见标签 ⓘ 说明
- 「链路利用率」开关（默认开）：把 MW 微波实时页同一 15 分钟槽位的链路利用率叠加到地图链路线上，按 4 级着色（>80% 紧急 / ≥70% 重要 / ≥60% 次要 / <60% 正常），线越粗表示利用率越高
- 点链路线可看该链路的最高/发送/接收利用率与匹配到的 MW 站点；显示「无 KPI 数据」的链路表示未匹配到实时指标（保持 KML 原线色），不是 0%
- 叠加口径见图例下方说明：844 条 KML 链路中约 360 条能匹配到实时指标，其余仍在 MW 微波实时页查看
- 「2G KPI / 3G KPI / 4G KPI」页签各有**两张图**：网络质量（可用率、接通率、切换成功率等比率，共用一根 % 轴）与**业务量趋势**（话务 Erl、数据流量 GB、吞吐 Mbps、4G 在线用户数、中断分钟 —— **一种量纲一根轴**）。两张图各带自己的指标多选，业务量默认已画出 3 条，不必再去下拉里找
- 业务量与抽屉顶部「统计范围」联动（2026-11-04 起）。此前 KPI 序列固定 60 天，切 7/30/90/180 档位不跟着变，已修
- 同一站点挂在多套 BSC/RNC 下时，上游按 ID 各写一行：接口按自然日把**业务量相加**成站点总量、**比率取均值**。图标题 ⓘ、日明细的列头与每个数字都可悬浮看口径，内容取自接口字段，前端不重算

#### vip_gis（`vip_gis`）

VIP 站点地图：与「GIS 地图」（?page=gis）同一套组件，但站点集合固定在 VIP 上 —— 只显示 master_site_db.vip_site 为 Y / Yes / 1 / TRUE 的站点。入口是门户「关键业务」行的「VIP 站点的告警」卡（2026-11-30 起从 ?page=gis 的全网地图改为本页）。

- 本页是**只保留一个地图**的极简视图（2026-12-03 起）：顶部工具栏、口径说明、高级筛选、图层开关、图例与站点类别面板全部不显示；地图上也不再出现 LAYERS / LEGEND / SITE CLASSES
- MAINTENANCE ALERTS 按州（县）显示「**VIP 告警条数 / VIP 站点总数**」；告警为 0 显示绿色，大于 0 显示红色，0 不再补成 00
- 县块颜色与县名告警数、站点下钻抽屉里的统计，全部只按 VIP 这一批站点重算，不是全网数字
- 地图圆点：**无实时告警**的 VIP 站点显示为深绿色（2026-12-05 用户要求）；有实时告警时仍按告警色（红）绘制。GIS 地图 / 位置页 / 人员页保持原来的紫色 VIP 档，本页单独定色是因为本页不渲染图例
- 地图默认**不画 MW 链路**（2026-12-05 用户要求）：本页站点已固定在 VIP，而链路是全网 844 条、且本页没有图层开关可关闭它们，故直接不加载（也不再请求 /gis/topology）；需要看链路请回 `?page=gis`
- 高级筛选里**没有**「VIP 站点」这一档（范围已固定）；本页不提供筛选入口，需要按条件查看请回 `?page=gis`
- 一条 VIP 站都取不到时页面顶部会常驻一条黄色提示（多为 vip_site 列缺失或取值域变化），不会伪装成「没有 VIP 站」

#### location（`location`）

位置分析：以经纬度为中心看周围最近的一圈站点、最近的 MW / 光纤链路，并可输入订阅者号码查看其网络轨迹与 VMAX 诊断。

- 打开页面**默认不选位置**（2026-11-30）：地图取景全国、只画 15 个县（州）界，不显示位置点与半径圈，列表也不会凭空给出「附近的站点」。用 URL、手工输入、浏览器定位或问答助手给出坐标后，才进入以该点为中心的视图
- 坐标有四个入口：URL 的 lat / lon（问答助手答案里的链接直接可达）、手动输入、浏览器定位（需 https）、以及「问问答助手」——向 /api/portal-qa/ask 提问后从答案文字里解析坐标
- 底图与 ?page=gis 共用本机自托管的 PMTiles 离线瓦片（/tiles/liberia.pmtiles），不依赖公网。地名注记与道路不在「图层」里：10 级起出现道路和村镇名，12 级起出现更小的地名，缩回全国视图自动消失，避免 1.7 万个地名糊住画面。右下角 © OpenStreetMap 是瓦片数据的署名要求，不是在线请求
- 地图上先铺一层**县（州）界底衬**（/gis/county-boundaries，与 GIS / 人员 / 丢包页同一份）：淡填充托出国土轮廓、细虚线画县界，放大到 7.5 级以上才显示县名（门户地图较矮，全国取景大约 8.1 级，也要能看到县名）。这一层在最下面，不盖住覆盖、用户分布、小区、站点和链路。底图没有 earth 图层，没有这层时深色主题下陆地与海洋同色，地图看起来像没渲染出来
- 地图在**左侧**并占满整页高度。站点列表、链路、订阅者轨迹表和口径说明都在**右侧**，右侧内容多时自己滚动；窗口窄到放不下时，这些改到地图下面。右侧栏最上方是单独的「查询订阅者」卡片，紧接着是经纬度 / 位置搜索（应用坐标、浏览器定位、问答助手），再往下才是「最近一圈站点」。查询订阅者默认查**最近 3 小时**，卡片里可改起止时间（最多回看 24 小时），点「查询」生效。地图右下角原来的坐标搜索窗已去掉（2026-11-25）
- 地图左上角（缩放控件右侧）的**统一搜索框**在完整页与门户 CCH 的 Location 页签都显示：一个输入框同时支持**电话 / 站点 ID / 站名**，可随时清空。输入后防抖查询站点（`/gis/sites/search`，无论关键字是不是纯数字都会查），结果按「站点」与「号码」分组；号码形态（6–24 位数字，可带 `+` 或空格 / 连字符）会额外给出「查询号码 N 的驻留小区」候选项，点选该候选项、或在号码形态下直接按回车（方向键把高亮移到站点候选时回车仍选中该站点），才触发订阅者查询（与侧栏「查询订阅者」走同一套 VMAX 诊断 / CCA）。输入法组合确认中只阻止下拉 / 地图收到 Enter、**不取消默认行为**（不阻断 IME 上屏，也不触发查询）；查询中与按键重复不会重复提交。选中站点即把地图定位到该站；选中号码即画出驻留小区并自动取景，浮层下方显示查询中 / 成功小区数 / 无结果 / 失败状态。`?page=coverage` / `?maponly=1` 的纯地图画布不加搜索框
- 完整页**不显示左上角「图层」浮层与左下角站点图例**（2026-12-03 用户要求）：地图只留底图、县界、站点、MW / 光纤链路与订阅者轨迹；覆盖 RSRP / 用户分布 / 人口密度 / 评估四类数据图层的开关在 Coverage&User 页（`?page=coverage`）。右上角「工参」仍保留：2G / 3G / LTE / 5G NR 小区四项**默认关闭、勾选后才下载**，不影响页面打开速度；各自的色阶图例在地图右下角，点标题可折叠
- （Coverage&User 页）「覆盖 RSRP」：NGI 覆盖评估的 50 m 网格（约 17.8 万格点），按 RSRP 分 7 档着色（绿 = 好、红 = 差，按每档实测均值排序）；放大到 13 级以上能看清单个格点，点格点看 RSRP、好点率、采样点、覆盖小区与 PCI；图例里「定位到覆盖区」一键缩放到覆盖范围
- （Coverage&User 页）「用户分布」：把同一份覆盖评估里的**采样点总数**（total_sample_points）按 **200 m 见方**聚合（源网格是 50 m，4×4 合并），画成一张 **200×200 的栅格图**——每个 200 m 格一个色块、只填色不描格线，蓝 = 稀疏、红 = 密集，色阶按 log 拉伸、以上 99% 分位封顶，避免少数热点把其余区域压成一片。图例给出网格数、采样点总数与同步日期，「定位到覆盖区」一键缩放到覆盖范围
- 「2G / 3G / LTE / 5G NR 小区」：按 NGI 工参在站点位置画 **65° 扇面**，朝向即方位角；**不同频点不同颜色**，同站低频扇面大、高频扇面小，叠在一起几层都看得见；室分或缺方位角的小区画成小圆点。扇面大小**按站间距自适应**：站密的城区画得小、郊区画得大，任何缩放级别下相邻站都不会压在一起；缩到全国视图时仍保留一个看得见的最小尺寸
- 鼠标悬停在扇面上显示站点名、站点 ID、扇区与本扇区全部载波（频点 / Band / PCI / 小区名）。LTE / 5G NR 点击扇面从右侧打开抽屉，默认只画该扇区的 PRB（下行和上行）；抽屉里有「打开完整站点 KPI」链接，在新标签页打开 ?page=site_kpi_rt，搜索框自动填站名并开始查询全部指标。2G / 3G 没有对应的 PRB 数据源，点击扇面只弹详情气泡、不跳页。图例里每个频点可单独勾选显示 / 隐藏，也可「全选 / 全不选」
- 5G NR 用另一组颜色 + **虚线描边**，画在 LTE 之上，扇面比同站 LTE 小一圈；2G / 3G 各用一组颜色，画在 LTE 之下。两层同时打开时，重叠处悬停 / 点击只认 prio 高的那一层；打开小区图层时点扇面打开右侧 PRB 抽屉（仅 LTE / NR）、点空白处才弹覆盖格点
- LTE / 5G NR 的数据来自每周日 02:00 的 NGI 同步任务（ngi_param_coverage_sync）；2G / 3G 的 Excel 由 ngi_legacy_import 人工导入。同一周内浏览器只下载一次；同步 / 导入后刷新页面即可看到
- 「最近的一圈站点」按所选半径筛站点、按距离升序取前 N 个；半径内不足 3 个时自动扩到第 3 个最近站点，地图虚线圈与列表同步改用扩后半径，并在控制条下方提示
- 站点颜色与 ?page=gis 完全同一套规则与色值（实时告警 / 历史 / VIP / 普通）；点站点打开的是 GIS 页同一个下钻抽屉（基本信息 + KPI 图表 + 明细页签）
- MW 链路取 GIS 页同一份 KML 链路并按点到线段距离排序，最近一条加粗；点链路打开「链路详情」抽屉，字段与 ?page=mwRealTime 点链路一致（容量 / Node IP / 接口 / TX-RX 吞吐与利用率 / 24H 趋势 / 端口明细）
- 两套 MW 数据（KML 与实时 KPI）只部分重合：匹配不上时抽屉如实写「无 KPI 明细」并保留 GIS 侧结构信息，不冒充一条别的链路，也不把「不知道」画成绿色
- 光纤链路来自 OLIB 拓扑 PDF 第 1 页数字化的站点对，是连接关系示意、没有实时指标；点链路只显示端点、类型与距离
- 输入订阅者号码 → 调用与 ?page=vmax_user_query 相同的 VMAX 诊断；地图按 CCA usertrack 的返回顺序画出有坐标的驻留小区。usertrack 没有时间，**人形符号标在诊断记录里时间最晚的那一格**（列表同一格标 👤），不是列表第 1 条；拿到轨迹后地图自动缩放到这些点；卡片顶部显示查询时间窗，表格「最新出现」列来自 VMAX 1100/1300/1301 的 start_time，匹配不到显示 —；点小区或列表行打开右侧抽屉：Subscriber Info / Terminal Info / User Track Cells / Evidence timeline / Fault analysis / Root cause & recommendations
- 顶栏「按页刷新」在本页是原地刷新：不重挂载地图，只静默重取站点、MW、光纤与订阅者数据

#### coverage（`coverage`）

Coverage&User：位置分析页的只留地图形态（?page=coverage）。不进侧栏，门户 GIS Map 的 Coverage&User 页签和直链使用。

- 页面只铺满一张地图。左上角「图层」是覆盖 RSRP / 用户分布 / 人口密度 / 评估 四项，**覆盖 RSRP 默认打开**（打开页面即显示）；右上角「工参」是 2G / 3G / LTE / 5G NR 小区。地名和道路不在开关里：10 级起道路和村镇名，12 级起更小地名。没有「查询订阅者」，也没有左下角站点图例
- 覆盖 RSRP 与用户分布打开后，自己的色阶图例出现在右下角，用来读颜色；这不是站点图例。评估的图例标题旁有一个「?」，点开才显示低可信说明、RSRP 分档规则、生成日期、点击提示与数据署名，不点则只留标签颜色与格数
- 右下角还有一张「按州统计」表，随已打开的图层出现对应页签（覆盖 / 用户 / 站点 / 人口 / 综合）；它**默认折叠**，点标题条展开，展开后可点列头排序，表格在自身区域内滚动，不把上方图例顶出地图
- 列表、控制条、轨迹表和查询订阅者都在完整页 ?page=location
- 顶栏刷新与位置页一样是原地刷新，不重挂载地图

#### 实时告警地图（`realtime_alarm`）

GIS 地图的实时模式：当前活跃告警站点的地图分布（带红色「实时」标识），含根因聚合分析。

- 地图上不显示图例（2026-12-09 起）：有活动告警的站点统一画成红色圆点，不再区分「超时 / 未超时」，也不再用颜色区分关联工单和站点等级（这些明细仍在点站点的弹窗里）。没有 LAYERS 开关：放大到 10 级起自动显示道路和村镇名，12 级起显示更小的地名；全国默认视野（约 8 级）两者都不画
- 地图在左，站点统计、优先级和根因聚合在右；右侧内容超出时自己滚动，不把地图顶出屏幕
- 数据来自 eFlow 活动告警（eflow_active_alarm），每分钟同步一次
- 「根因聚合分析」卡片：把当前高级筛选范围内的断站聚成簇 —— 拓扑根因（上游站断，其传输链下挂站跟着断）/ 同因聚集（无链路站按告警问题 + 10 分钟时间窗聚集），并给出根因类型、受影响站数与置信度；点条目可看成员明细与证据（链路路径、时间窗、eFlow 影响面），成员站名可点开下钻抽屉
- 标题括号里的「已归因/总」与 Site Stats 同为**站数**单位：已归因 = 进入共享根因簇的站数；其余是孤立故障（上游没告警、没有同窗同伴，根因就是它自己）—— 点脚注可打开未归因**告警明细**（与点击 Site Stats 条目打开的是同一张项目默认明细表：站点/TT/优先级/告警时间/时长/超时），对地图逐点核验
- 根因站可能落在高级筛选范围之外（标「范围外」）—— 断站原因往往在当前视野之外，属正常且有价值的输出
- 「AI 解读」按钮：用自备 LLM Key 生成自然语言结论（Key 仅存本机浏览器）；AI 不可用时自动降级为本地规则结论并标注，不影响簇列表本身

#### person（`person`）

人员位置地图：现场人员的登记位置（地图针）+ 每个人员实际处理过工单的站点分布，以及按人员的 WO / TT 统计与未关闭 PMT 数。

- 左右分栏：左 = 地图，右 = KPI 2×2 + 两张统计图；`?maponly=1` 只留地图单列
- 点人员 → 选中并从右侧滑出下钻抽屉；点地图空白处或页面其他位置取消选中（抽屉里的搜索/翻页/切页签不会误关）
- 地图左上角搜索框同时搜人员与站点：选中人员后地图只保留该人员（其余人员隐藏），选中站点则自动居中定位、其他站点照常显示
- 人员针的姓名/电话徽标默认隐藏，鼠标悬浮在针上才显示（两行：第一行姓名 + 电话，第二行「负责站点数 | 未关闭 WO 数 | 未关闭 PMT 数」）；人员图标默认较小，点中后放大以便看清当前选中了谁
- 电话原样显示（不脱敏）；部分人的号码上游入库时已打成 `231****7417`，后端按「人名一致 + 尾 4 位一致」从站点主数据唯一补回，补不回的按星号原样显示 —— 那是数据事实
- 站点显色与 `?page=realtime_alarm` 同源（同一套色值真相源 `LEGEND_COLORS` 与分档），但本页仍按「超时 / 未超时」两档着色；实时告警页 2026-12-09 起改为「有活动告警就统一红色」并不再显示图例，两页看的是同一批站点、同一份快照
- PMT 取不到时显示 `—` 而不是 0；各人徽标求和 ≠ 全量（口径见筛选条 ⓘ 说明）
- 表格行与地图选中双向联动，仅有坐标的行可点；无坐标的人走「查看工单」按钮
- **四张 KPI 卡与表格四个人数列都能悬浮看算法**（2026-11-05）：People 卡的分子分母都取接口 coverage 的 **FE 口径**（person.isfe=Yes 的人数 / 其中有有效坐标的人数），刻意不用 with_coords / total_all 那一对全表值（那是地图针数与表行数，含不属于 FE 的人）；未清除 / 未关闭 / 总数三张卡是**把当前表格里每个人的接口字段相加**，逐人的数由后端一次扫描算出（未清除 = alarm_clear_time 为空**且**状态未关闭，与「未关闭工单」是两个概念）；站点卡未选中个人时刻意显示 —（全量人员涉及站点的去重数接口没下发）；TT 列是**带 tt_no 的工单行数**，按行计、不是去重单号

#### 事件总览（`incident_overview`，iframe 页）

OLR 事件（Incident）总览看板：卡片、矩阵、SLA 图表、分页明细与地图。

- 数据每小时第 20 分钟由 incident_overview_sync 从 FineBI FTP 取最新 incident_overview.xlsx（版本化落盘，上游文件被占用也不会取数失败；排在这个分钟是因为 FineBI 每小时 :53 会先删掉上一轮输出目录、新副本约 :02–:05 才落盘）

#### 仓库看板（`warehouse`，iframe 页）

备件/耗材库存看板（Spare Management），与原工具看板完全一致。

- 数据来自 sp_data_sync（每天 07:00 从 SFTP 拉取的 5 份备件报表）
- 按仓库/备件类型查看库存与明细

#### sp_material（`sp_material`）

备件物料统计汇总：按专业域/物料看入库、出库与库存的汇总分布。

- 数据来自 sp_data_sync 拉取的备件报表
- 点任意汇总数字可下钻到对应物料明细
- **每个数字都能悬浮看算法**（2026-11-04）：列头 ⓘ 讲整组列的分桶规则（状态为 damage 的进「待修」，否则按 Material Type 含 spare / consum 分流；分组归属由仓库名精确或前缀匹配决定，未命中落 Others），单元格气泡给出这一格的构成（期初/当前快照原值、消耗 = 期初 − 当前、合计里含不含待修），并提醒**这些数都是 SUM(Stock Qty) 的数量，不是物料种类数**
- 两条容易踩的口径写在气泡里：**「报修出库」来自另一张表（出库明细）且统计窗口与库存快照不同，不能拿它去减库存列**；**消耗为负数是合法的** —— 期间有入库或调拨回补时库存不降反升，消耗口径只做「期初 − 当前」、不扣回补（出现负值时页面另有一条常驻提示点名具体分组）
- 下钻弹窗底部的「合计」是前端在**当前搜索框筛过的行**上即时求和（接口不下发这个合计），气泡里同时写明本次下钻返回的总行数 —— 清空搜索框时两者相等

#### sp_details（`sp_details`）

SP 备件明细报表：与邮件任务发出的合并工作簿是同一份文件，含 Inventory / Inbound / Outbound / Transfer 四张表。

- 分页 + 筛选 + 排序；「未关闭」= Status 不含 Closed 的行
- 表格只展示常用列，点任意一行查看该表全部列
- 导出为当前筛选结果（最多 5000 行）
- **八张卡每个数字都能悬浮看算法**（2026-11-04）：记录数 = 各表**行数相加、跨表不去重**；「物料数」是 Material No. **并集去重**（与备件报表那张同名的「行数」不同构）；「仓库数」里调拨表同时取**原仓库 + 目标仓库**两侧，所以比实际存放点多是设计如此；「未关闭单」判据是 status 里不含 closed
- ⚠ 本页读的是**任何过滤之前**的 *_source.xlsx 快照，而备件/耗材汇总页读过滤后的工作簿 —— 同一个同名指标本页系统性偏大，两页对不上是口径不同、不是丢数
- ⚠ 全站「未关闭单」有三套判据（本页按行子串包含 / 备件报表按单号去重 + 全词表 / 仓库看板精确等值），三个页面上这个数不该互相对账
- 本页的 `Material Name` 同样按物料主数据 `sp_material` 归一（**只改值、不动行**，2026-11-06 起），所以与备件/耗材汇总页、与 07:05 合并邮件、与 10:05 分文件邮件附件看到的是同一个名字；行数仍与 SFTP 上游逐行一致
- 本页是**读取时**实时解析主数据（合并工作簿本身仍是 07:05 那份快照）：物料在 07:05 之后改名，这里当天就跟上，而备件/耗材汇总页要等次日报表重新生成 —— 因为那两页的 `Summary-Current` 是按物料名聚合的，实时改名会让同一页出现两套写法，本页没有按名聚合的汇总，所以不会

#### sp_report（`sp_report`）

备件 Inbound & Outbound & Inventory 汇总报表：与邮件/WhatsApp 发出去的是同一份工作簿（每天 05:15 由 sp_report_generate 产出），含 Summary-Current / Summary-Changed / Inbound / Outbound / Inventory 五张表。

- 顶部卡片只展示标题与数字，算法与构成收进悬停说明；点补库告警卡即可筛选
- 「当月变动状态」独立卡片常驻展示 Summary-Changed 的「天 × 仓库」矩阵，位于「明细数据」上方；明细页签只列 Summary / Inbound / Outbound / Inventory
- 「显示列」可按分表自定义并本地记住；行详情弹窗始终显示全列
- **卡片悬浮看算法**（2026-12-15 改版）：顶部卡片只展示标题与数字，鼠标悬停整张卡片才显示口径与构成（不再常驻小字或 ⓘ）。顶部八卡依次为物料种类 / 入库总量 / 出库总量 / 库存总量 / 进出差异 / 安全库存 / 建议补库量 / **Unclosed SPMS**；前七张取自汇总工作簿 Summary-Current 的 Total 行（列缺失或非数值时后端按 0.0 返回），「物料种类」是**行数不是去重物料号**
- **Unclosed SPMS 卡**（原顶部 Urgent replenish 卡）：取实时数据库 inband_details + outband_details 的未关闭单据总数（按单据号去重，入库 + 出库），与统一门户 Daily Operation 的 SPMS 大数字同源同口径；取不到时显示 —，不拿 Excel 快照或 0 冒充。其余统计仍按 Excel 快照。**Per-sheet statistics（分表统计）整块已隐藏**，各明细分表仍可在下方「明细数据」页签查看
- **`Material Name` 取物料主数据 `sp_material` 的最新名**（2026-11-06 起）：上游明细里这一列是**单据导出那一刻**的快照名，物料在 eFlow 改名后历史单据不回写，同一物料会在 Summary-Current 里裂成两行、入库/出库/库存被拆开；生成端 Step 0 先从 eFlow 刷新主数据，Step 2.5 再按 `Material No.` 覆盖五份明细与五份原始快照（实现 `backend/services/sp/sp_material_name.py`）。代价：当天 05:15 之后发生的改名次日才进报表 —— 页面读的就是这份报表，所以同页不会出现两套名字

#### com_report（`com_report`）

耗材 Inbound & Outbound & Inventory 汇总报表：与备件页版式一致，只是数据源换成耗材工作簿。

- 口径与备件页完全相同，见页面底部「报表口径说明」
- 页面与 Excel 数字不一致时先看口径说明，不要在页面层改口径
- **每个数字都能悬浮看算法**（2026-11-04，与备件页同一套文案）
- 「未关闭单」这一项耗材页与备件页**来源不同**：实时库覆盖只针对备件，耗材的表由别的同步任务落库、不臆测表名，所以保留 Excel 快照口径（2026-11-04 修正，此前耗材被错误地覆盖成了**备件库表**的数字）

#### warehouse_summary（`warehouse_summary`）

仓库汇总报表：按仓库汇总报表（WarehouseSummaryReport.xlsx）复刻，页签对应该文件的两个 sheet——Spars Parts / Consumables。每个页签含两段：WH/DOP 库存与消耗汇总（当前库存 / 累计 / 本月 / 本周消耗），以及高频消耗物料（每页 10 行，可翻完全部物料）。

- 页签切换备件/耗材；两段表的每个数字都可点击下钻到明细
- 高频物料按消耗量降序分页显示全部，Total 行是全量合计且不随翻页变化
- 消耗口径是 Outbound Site Qty（站点出库），段②标题右侧有标签提示
- **六张 KPI 卡都能悬浮看算法**（2026-11-04）：仓库集合取 Outbound 与 Inventory 的**并集**，只在一边出现的仓库也出行、缺失侧计 0；月/周窗口的时间列按优先级**动态回落**（列名以接口下发为准，页面不猜），周从**周一**起算，窗口起点按本机时钟（即 UTC）算
- ⚠ 时间解析不出来的行**不进月/周窗口但仍计入总消耗**，所以「本月 + 往月 ≠ 总消耗」是正常现象
- 「需补货」取接口字段 `overview.urgent`（后端在 Summary-Current **全表**上按 Alert Level 等值计数），与备件报表顶部那张同名卡**同一字段同一口径**，两边应当相等；不等就是两份页面读到的工作簿不是同一次生成（看页头文件名与生成时刻）。2026-11-04 之前这张卡是前端在高频行上 reduce 出来的，已改

### 4.3 分析与工具

#### eFlow 知识库（`eflow_qa`）

eFlow TT 判定规则知识库：规则/案例文档全文检索，并内置 TT 快速分析与 TT 批量核查。

- 空格分隔多关键词检索，或从左侧目录选择文章
- 输入 TT 单号一键分析：派单归属、时间差、根因分布与结论要点
- 结论卡片与下方「规则命中证据」都由本地规则引擎程序化算出（与 Email Reports → eFlow TT Rules Check 页签同源）：命中规则名称与 ID、逐条条件匹配详情、规则来源文件 eflow_TT_rules.xlsx（可下载）、规则维护人与工单处理人
- 判定不调用任何模型（2026-10-19 起）：毫秒级返回，级别判定、命中规则、规则来源与处置建议全部由本地规则引擎按 eFlow「TT Update Severity Rule」推出，与每天 04:20 的 eflow_tt_rules_check 定时任务逐字一致
- 「规则命中证据」另给推单规则（TT Push Order Rule，触发步骤 FO Accept）：Rule Name / Rule Type / Rule Trigger Step / Push Order Path / *Auto Operator / Target Handler，说明这单会不会自动推 WO、推给谁、谁自动处理（来源 eflow_push_rules.xlsx，可下载）
- TT 批量核查：上传 xlsx/csv/txt 单号清单或直接粘贴，逐单判定工单级别是否正常（正常/需调整/无法判定），可导出 Excel
- TT 批量核查支持「下载模板 → 填写 → 上传核查」闭环：点「下载模板」得到带表头的 xlsx，填好单号后把同一个文件传回来即可
- **页面各处的计数都能悬浮问怎么算**（2026-11-05）：UME 历史告警的「命中 N」取接口 history.total（UME 的 totalcount），而这一项按**同站点 + 告警发生时刻 ±2 分钟**查询、**单次最多回传 30 条**，所以表格行数常常少于 N（取不到时显示 —，不冒充 0）；批量核查的六枚汇总全部取接口 summary / input 字段（有效单号旁接口还有 invalid、duplicated、truncated 三个数，页面上没显示）；规则条数来自后端读 eflow_TT_rules.xlsx；同站小区数与检索命中数是前端取数组长度，其中小区标签**最多只画 60 个**

#### eflow_flow（`eflow_flow`）

eFlow 全流程查询：输入告警（告警 ID / 告警码）或 TT 单号，画出该单在 eFlow 里的全流程图 —— 规则驱动的完整状态机 + 该单实际走过的路径高亮。

- 输入框支持三种输入：TT 单号（TT202609230060）、告警 ID（告警表的 id/aid）、告警码（如 99933）；按告警码查询会列出该码最近的 TT 供切换
- 底图是规则驱动的状态机：告警发生 → TT 建单 → 自动派单 → FO/BO 接单 → FO/BO 处理 → 第三方接单/处理 → 确认 → 关单，节点下方的「生效/总数」是该步骤绑定的规则条数
- 绿色节点 = 该单实际走过的步骤，黄色节点 = 当前所处步骤（来自 operation_type 字段），灰色 = 未涉及；粗青色连线 = 实际路径
- 点击图中任意节点，下方「规则明细」表即切到该步骤绑定的规则；**默认只显示与本单相关的规则**（条件对本单求值为 True，含空条件兜底规则），「仅相关 / 全部」切换可看全量挂载，「全部节点」可一次看所有节点的规则
- **点击规则名打开详情**（2026-11-10）：弹窗给出规则基础信息（ID / 级别 / 创建人 / 更新人）、条件原文、逐条件 ✓/✗ 证据与本单取值帧（告警码 / VIP / HUB / 站点类型 / 断站数等）；判定与「eFlow 知识库」「指派归因」同源，不另造一套判定；条件引用本地取不到字段的规则标「无法判定」，不算未命中
- **多条件模拟**（2026-11-10）：查询卡切到「多条件模拟」后不查具体单子，直接给一组条件（告警码 / 工单级别 / VIP / HUB / 站点子类型 / 站点类型 / 网络制式 / 当前断站数 / 下挂站点总数 / 根因 / 告警描述）看全部规则会怎么判 —— 判定与按单查询同引擎同归一化（YES→1/0），**留空字段按「无值」参与判定**，引用它的条件不成立；例如「HUB site P1」同时要求当前断站数 ≥ 5，不填它就不命中，规则详情的证据列会写明差在哪。模拟没有单据，TT 信息 / 实际路径 / 关联告警区块不显示
- 「实际流程路径」表按时间列出该单真实走过的里程碑、操作人与说明；「TT 工单信息」表给出级别、当前处理人、SLA、根因等字段
- TT 若已派生现场工单，另有「WO 现场子流程」区块：WO 的 接单 → 处理 → 确认 → 关单 独立一条流水线，并列出各环节处理明细（来自 eflow_wo 的 *Detail 字段）
- 「关联告警」表列出触发该 TT 的告警（realtime_alarm / history_alarm 的 tt_id 或 alarm_id 关联），含告警码、站点、网元、级别与发生时间
- 判定口径与「NOC 操作人分析」「单 TT 复盘报告」同源：规则统一读 ocrule_details，因此不会出现「流程图说 A、复盘说 B」
- 规则表由 eflow_push_rules_collect / eflow_alarm_rules_collect 定时采集（每 3 天 23:59），规则更新后流程图自动反映
- **每个数字都能悬浮看算法**（2026-11-03）：「已走步骤」「流程规则」两张卡的数字、节点规则卡头的「生效 N / 共 N」两个标签都可悬浮；图上节点的气泡也补了一句挂载/生效判据。整页口径进默认收起的「eFlow 全流程图的统计口径」条
- 读这三个数要知道的三件事：① 「流程规则」= **ocrule_details 全表行数**，不带任何过滤，是当前快照，不是「本单走过的规则数」；② 节点上「共 N 条」是按（规则名+类型+触发步骤）**去重后的挂载数**，同一条规则可挂多个节点、各节点分别计，把各节点相加会超过全库条数；③ 「生效 N 条」要求 status **严格等于 ACTIVE**（区分大小写），上游写成 Active 会算进总数但不算进生效数
- 「已走步骤」只数 **TT 主流程节点**（告警发生与 TT 建单是无条件打点，所以起点就是 2 步），WO 现场子流程另有一条泳道、不计进这个数；「本单命中 N 条」统计**全部节点**里条件对本单求值为 True（含空条件兜底）的规则，按（规则名,节点）去重，与「仅相关」同一口径，不随当前步骤变化
- 规则表是**当前快照**：一张在流程里走了几个月的单，图上用的是**今天**的规则，未必是它当时实际被哪条规则路由 —— 排查历史单的归因时要留意

#### 分析仪表盘（`dashboard`）

分析仪表盘：选一张表自动生成多维图表与结论，可归档保存。

- 选表 → 修改分析名称 → 生成分析 → 归档
- 开启「联动筛选」后点饼图/柱图即设置筛选，再点取消
- **每张图都有 ⓘ 讲它怎么算**（2026-11-04）：饼 = `value_counts().head(10)`（第 11 名及以后不进分母，所以 100% 不等于「该列全部行数」）；柱 = 按类别 `groupby().mean()` 后 `head(15)`（是均值不是和，且不加权）；折线 = 按日期 `groupby().size()` 后 `tail(60)`（纵轴是行数计数，不是任何指标的和）；雷达 = `100 − 空值率 − min(问题数×10, 50)` 的**启发式质量分**，不是业务达标率；热力 = `crosstab().head(15)` 的组合行数
- 最重要的一条写在页头 ⓘ 里：**所有图都算在最多 10000 行的样本上**（后端 `SELECT * FROM 表 LIMIT 10000`，无 ORDER BY，即按存储顺序取前 1 万行，`routers/analysis.py:60`）。下拉框里的「N rows」却是全表 `COUNT(*)` —— 大表上两者对不上是样本口径，不是丢数
- 「联动筛选」是**前端本地高亮**，点完不重新取数，看到的数字仍是全样本口径；柱图与热力的 0 有两种来源：后端把 NaN 落成 0（`analysis.py:280`/`:331`），所以 0 可能是「真 0」也可能是「没数值可算」

#### 分析归档（`archive`）

分析归档：历史分析结果的检索、详情查看与删除，与分析仪表盘配套。

- 关键字搜索 + 分页浏览；详情含结论文字与图表快照
- 删除需二次确认，谨慎操作

#### IP 链路探测（`ip_trace`，iframe 页）

IP 链路探测：从服务器侧探测到目标站点的链路连通性与路径节点。

- 输入目标开始探测，结果表格/地图实时刷新
- 探测是可中断的长任务，卡住时可手动停止

#### vmax_user_cca（`vmax_user_cca`）

VMAX 智能诊断工作台（Intelligent Diagnosis Workspace）：投诉驱动的单页叙事——先给结论，再沿证据深入。区域 1 诊断结论卡（结论 + 四维分悬浮口径说明 + 数据源行数与截断标记 + 导出 Excel/PDF + 人工覆写）、区域 2 故障分析（terminal→RAN→传输→核心网→OTT 链路 + 可解释指标：观测常驻、解释收进 ⓘ，每行可直达证据抽屉 + 小区交叉验证：CCA 指向的小区 vs 32 实际驻留小区）、区域 3 根因与处理建议（CCA 关联证据 + 模板建议 + 证据库；CCA 查询失败常驻红条，不与「无根因」混淆）。四个源**逐源返回**：链路与指标随源到达逐步补齐，结论要等四源到齐才出。

- 必须用 231 开头的完整号码（如 231777777322），纯数字；本地 9 位格式上游查不到
- 投诉类型默认「全部投诉」，切换只换判据权重、不重取数；具体类型只重排/强调、不隐藏跨模块证据
- 区域 2 顶部有「数据通话被电路域来电打断」：同用户查询页，用已取回的 1100/1300/32 配出每次离开 4G 到下一次 TAU 的时间线，并带上 CCA 里非 4G 驻留小区和 OTT 小区质差。点「复制结论」得到这段文字
- 链路条状态取五段指标的最差值：无数据写「无数据可判」，绝不写「正常」
- 每个指标回答五段：为什么重要 / 观测到什么 / 何时发生 / 可能影响 / 需要验证
- 原始 XDR / 无线原始 / TCP 只在点「查看证据」时加载，点前无明细请求
- 结论由确定性规则生成（buildVerdict），CCA 只作关联证据，不参与结论
- **根因假设排序（2026-11-08）**：结论之下区域 3 顶部有一张假设表，按证据强度排序（账务/订阅 > 接入拒绝 > 无线分型 > 传输/时延 > OTT 文本），每行带支持证据、待补证据与建议排查方；「待补证据」是显式列出的**未查项**（如账务未查、邻区缺失、DNS 未查），不是沉默跳过
- 欠费等常规原因走 1100 的 `fail_cause` 分型（强关键词才判账务，EPS 数字码拒绝不等于欠费）；WhatsApp 发消息走 OTT 文本判据（只到 TCP 层，DNS/TLS/送达 ack 不在 XDR 内）；弱覆盖内部再分「切换不及时（有好邻区未切）/ 断站嫌疑（阶跃消失）/ 真弱覆盖 / 干扰」，邻区取 UEMR 的 `neighbor_*` 列
- 区域 2 另有**终端画像卡**（IMSI/IMEI/机型/制式/APN/主 QCI，只证明身份，不证明载波聚合/MIMO 能力）与**限速推断卡**（1300 `throughput_max` 的观测天花板，样本不足时显式写无法推断；Gx/Gy 授权带宽本部署未采，读不到直接值）
- **取数是一源一源返回的**：先到的是用户面话单（1300，最慢约 12s），无线侧（32）最后；区域 2 会边取边补，区域 3 在四源到齐前显示「取数 x/4」而**不下结论**——半份数据先给「没问题」是投诉场景里最危险的误读
- 区域 2 的**小区交叉验证**回答「问题是不是落在这个小区」：对比 CCA 根因/驻留的小区与 32 的实际驻留小区，判定一致 / 不一致 / 无法判定；**不一致本身是有价值的排障线索**（需核对时间窗与制式），无法判定会常驻写明原因，不会写成「正常」
- 人工覆写会连同**当时的完整诊断快照**一起存档（结论、四维分、各源状态；不含原始话单与号码明文），在覆写弹窗里默认收起、点开可审计，导出工单里也会带一行摘要
- 号码写在 ccaMsisdn 参数，与旧查询页 msisdn 互不干扰
- 完整支持中英双语

#### vmax_selftest（`vmax_selftest`）

XDR 查询自检（入口：网络 → XDR 查询自检（地址 ?page=vmax_selftest））：输入号码后串行检查 RAN 分表清单、合并表 1100/1300/1301/32、分表 32 UEMR / 1300 FLOW / 1100 S1MME 共 8 项，时间窗为最近 3 小时；每项显示通过、无数据、无 IMSI 映射或失败，并附耗时和原始错误。只读查询，会写查询审计。

- 入口：网络 → XDR 查询自检（也可直接打开 ?page=vmax_selftest）
- 输入号码后串行跑 8 项检查（RAN 分表清单 → 合并表 1100/1300/1301/32 → 分表 32 UEMR / 1300 FLOW / 1100 S1MME）
- 时间窗固定为最近 3 小时
- 每项结果：通过 / 无数据 / 无 IMSI 映射 / 失败，附耗时与原始错误原文
- 只读查询，不改上游数据；查询会写入审计日志

#### ipt_power（`ipt_power`）

站点电源查询：对接 IPT Digital Platform（RMS 能源监控平台），看全网约 500 个站点的连接状态与电源数据（电池 SOC/电压、负载、太阳能、柴油、油机、活动告警）。采集任务 ipt_power_collect 每 5 分钟自动入库——每轮并发拉全站 popup 轻量 KPI（上游承压时按 kpi_cursor 轮转续采，等效每站 5~15 分钟），diagram 完整明细分片轮采，本页只读库不打扰上游平台。

- 页面布局：左侧 **3/5 站点地图**（Leaflet + 自托管 PMTiles 底图，与 GIS 地图同源），**点击站点圆点从右侧滑出「电源详情」抽屉**；右侧 **2/5 站点清单表**，点行内「详情」打开同一个抽屉。抽屉只压住表格那一列，地图与刚点中的站点仍在眼前
- 地图圆点颜色：绿=在线正常，橙=有活动告警（悬停表格「告警」列可看告警名），红=离线
- 地图卡标题右侧的「县底色」下拉有三档：**按县分色（默认）** = 15 个县各一种类别色 + 县名与站点数标签，色表与人员地图页（?page=person）共用同一份，颜色只表示「这是哪个县」、不带数值含义；**平均 SOC** = 该县「有 SOC 快照的站点」的平均 SOC，≥80% 绿 / 60~80% 黄 / <60% 红，参与平均不足 3 站归灰；**不填充** = 素底图。鼠标停在县块上看该县站点数与平均 SOC，完整口径见「数据口径说明」第 4 段
- 主表 = 全站清单 + 每站**最新一条**电源快照；「连接状态」来自平台的 filter-map（每 5 分钟刷新一次），online/offline 直接反映站点网关的可达性
- ⚡ 图标 = 关注站点：watch_sites.json 的 sites 内站点每轮必采 diagram 完整明细；其余站点的明细由 full_shard 分片轮采覆盖（约 20 分钟一轮），KPI 快照（SOC/负载/太阳能/柴油/告警）每轮全站尽力采集，上游承压时由 kpi_cursor 环形续采（等效每站 5~15 分钟）。配置在 backend/services/ipt_data/watch_sites.json，**不要在 sites 里配 "*"**
- 单站详情是**右侧通高抽屉**（形态同 MW 微波实时点链路、GIS 地图点站点：贴右滑入 + 遮罩 + 与 GIS 抽屉同宽、桌面约 810px + 内容区自己滚动），标题栏带「立即刷新」与 ×，Esc / 点遮罩 / × 均可关闭；抽屉顶部有站点属性条（参考号/区域/Cluster/优先级/供电配置/连接状态/快照时间/连接状态更新），下面依次是六张数字卡（一行 3 张）+ **设备明细卡**（一行 2 张：发电机 R/S/T 相电压相电流与运行模式 / 电池组容量与今日电压 / 油箱油位 / 主源状态）+ 活动告警列表 + 近 N 小时趋势曲线，时间范围 6h/24h/72h 可切（快照保留 3 天，7d 档已下线）
- **「立即刷新」是实时直查平台**（绕开 5 分钟节拍与分片轮次），查完自动补一条快照与明细——任何站点都能用它立即取数
- 太阳能口径：无太阳能设备的站显示「-」；有设备的站**夜间（当地约 18:30~06:30）为 0 W 属正常**，白天常见 6~14 kW
- 采集异常（任务未运行/上一轮失败）会在页面顶部出黄色横幅；快照保留 3 天（2026-12-29 由 7 天收紧），超期自动清理，页面时间窗为 6h/24h/72h
- 「导出 Excel」出主表全列（含 SOC/负载/太阳能/柴油/告警数/快照时间）
- 搜索词、时间范围、选中站点都写进 URL（iptKw / iptHrs / iptSite），刷新或把链接发给同事后条件还在

### 4.4 工作流

#### ap_center（`ap_center`）

AP（Action Plan，行动计划）工作台：把问题、风险或管理要求变成可跟踪、可审核的整改任务。流程为「下发 → 确认接收 → 更新进度 → 提交审核 → 审核关闭」——执行人不能直接把任务改成已完成，必须由审核人通过。组织架构取自 Escalation Matrix（升级机制，4 级 21 人），派单时按姓名选人，系统自动带出其岗位、邮箱与逐级上报关系。

- 三个页签：我的 AP（我负责的 + 我创建的）、待我审核、全部 AP（仅管理员或 AP Manager 可见）
- 顶部四张统计卡可点：未关闭 / 执行中 / 待审核 / 已逾期，点一下即按该口径筛选列表
- 只有 role=admin 或 AP Manager 白名单才能「新建 AP」；其他人只能处理派给自己的任务
- 执行人：确认接收 → 开始执行 → 更新进度（可多次）→ 提交审核（必须填完成说明，可上传图片/PDF 凭证）
- 审核人：通过（任务关闭）或退回（必须填原因）；退回后执行人更新进度即自动回到「执行中」，可再次提交
- 「WhatsApp 群组」默认 lbr_assistant（测试群），多个群用英文逗号分隔；邮件按组织架构里的邮箱发给执行人与审核人
- 逾期是计算属性：不改任务状态，只在列表与详情上标红「逾期」，统计卡单独计数
- 所有状态转换都由后端校验；重复提交、越权操作会直接报错，不会产生脏数据
- **四张统计卡、进度与附件大小都能悬浮看口径**（2026-11-05）：⚠ 四张卡的统计范围被后端写死为 **mine**（owner_username 或 created_by 是当前账号），**切上方页签不会改卡片数字**，只有下面的列表跟着页签变；「未关闭」= DRAFT/ASSIGNED/ACKNOWLEDGED/IN_PROGRESS/PENDING_REVIEW/REJECTED 六种状态相加（不含 COMPLETED 与 CANCELLED），「已逾期」是**独立** COUNT(*)（due_at 早于服务器当前时间且仍未关闭），不是从「未关闭」里再筛；进度 % 取接口 progress 原值（提交时后端夹到 0-100），显示 0% 分不清「从没提交过进度」与「有人填了 0」；列表**只取回第 1 页 100 行**，满足条件的行数更多时表格上方会常驻提示

#### feedback（`feedback`）

问题登记（使用反馈）：任何内网用户都能提交系统问题或改进建议，附带截图/附件；管理侧可按状态、类型、优先级筛选并填写处理备注。

- 提交时反馈人、联系方式、类型、优先级、关联页面、标题、描述均为必填；附件最多 5 个、单个不超过 10MB
- 列表支持关键词搜索与状态/类型/优先级筛选，可导出 Excel
- 处理状态：open（待处理）→ processing（处理中）→ resolved（已解决）/ rejected（不处理）
- **四张统计卡与分页「共 N 条」是两个口径，气泡里写明了**（2026-11-05）：卡片取 /feedback/stats 的**全表** COUNT(*)（不带任何筛选、也不限提交人——该端点不读登录态），分页的 N 是**带当前筛选条件**的 COUNT(*)，两者对不上是正常现象；库里没有某个状态时接口不返回那个键、前端补 0，这个 0 表示「真没有」而不是「取不到」

### 4.5 系统管理

#### 系统设置（`settings`）

系统设置：凭据、邮件收件人、远程主机、AI 模型、WhatsApp 登录、任务配置六个页签。

- 凭据：12 组上游账号，支持测试连接与显示明文（默认掩码；明文存于 db/app.db 的 credentials 表）
- 邮件收件人：分组编辑，可重置为默认
- 远程主机：改完即时生效无需重启（写 backend/data/settings.json）
- WhatsApp 登录：为 notify / bot 两个「已关联设备」网页扫码登录，点击后生成二维码，手机扫码即生效（旧凭据只改名备份，不删除）
- 任务配置：任务的业务参数（非排程），优先级 环境变量 > 配置文件 > 默认值

#### 门户一键登录（`portalLogin`）

门户一键登录：用已保存的凭据自动登录上游门户（Playwright 自动化），省去逐个手输账号口令。

- 点「登录」后轮询状态并打开门户窗口；「关闭窗口」可关掉会话
- 与系统设置共用同一份凭据；会话 cookie 缓存在后端 auth_cache/，请按敏感信息对待

---

## 5. 运维与排障

### 5.1 进程与端口速查

| 端口 | 进程 | 谁负责活着 |
| --- | --- | --- |
| `7038` | uvicorn / FastAPI 后端（/api/*、/docs） | backend_watchdog.py |
| `7090` | vite preview 前端（生产经 nginx /myapp/ 反代） | start_hidden.ps1 |
| `5432` | PostgreSQL 16 主库 | 自启脚本 pg_ctl 拉起 |
| `8787 / 8790` | FMS / VMAX 实时代理（仅 127.0.0.1） | backend 启动线程 |
| `—` | worker × 5 组（u/n/v/m/c，消费 task_queue） | worker_watchdog.py |

### 5.2 日常巡检（5 分钟）

- 任务管理页：有没有 failed、有没有长期 pending（失败聚合视图比翻列表快）
- 页头同步标签：GIS / TT&WO / Dashboard 的「最近同步」是否在预期窗口内
- 数据总览页：表数量与行数是否明显异常
- 命令行：五个关键进程是否都在、心跳 heartbeat_*.json 是否新鲜（超 3 分钟会被强杀重拉）
- 数据库新鲜度由 db_freshness_check 每小时 :15 自动巡检，滞后会给出调用链与排查方向；任务本身漏跑/停摆（未归组、无执行记录、队列滞留、成功逾期）也会在同一巡检里主动微信+邮件告警，不需要人工等看板空了才发现

### 5.3 日志速查

| 日志文件（log/） | 内容 |
| --- | --- |
| `log/worker_runtime*.log` | 任务执行主日志——排障首选，按 task_id 搜堆栈（每组 worker 一个文件：_u/_n/_v/_m/_c） |
| `log/backend_runtime.log` | 后端业务日志（API、调度、代理） |
| `log/backend_watchdog.log / worker_watchdog.log` | 进程拉起与崩溃退避记录（backend 连崩 10 次降级为慢速重试；worker 连崩 10 次摘除不再拉起） |
| `log/start_hidden_result.txt` | 上一次启动的逐条结果——启动失败先看这个 |
| `log/heartbeat_*.json` | 后端与 worker 心跳（15s 一次，超 3 分钟判 hung） |
| `log/*_console.log(.err)` | 各子进程 stdout/stderr |

> ⚠️ 全仓库没有日志轮转，`log/` 只会一直涨，需人工定期清理；部分日志报错原文含账号，外发前先扫一遍。

### 5.4 备份（三处都要备，缺一不完整）

- **远程 PostgreSQL（主库）**: pg_dump 备份业务数据与 task_queue/task_execution_log/task_schedule_config；pg_to_sqlite_sync 每小时 :45 已提供一份镜像到 db/app.db
- **db/app.db（SQLite）**: credentials 凭据表（明文）不随 PG 走——只备份 PG 会丢凭据，只备份 app.db 会丢业务数据，两者都要
- **data/ + backend/data/**: 各任务报表产物与 settings.json（丢 settings.json 会退回内置默认远程主机）
- **backend/services/*.json**: 上游连接参数与 TT 规则表等，属代码资产随仓库走

### 5.5 定期清理：什么能删、什么别动

**可以清理**

- 运行日志 log/*.log（大文件先停服务再清，避免句柄占用；没有日志轮转，会一直涨）
- 一次性调试产物：log/edge_cleanup*.txt、killlog*.txt、backend/restart_dbg.log 等
- 历史空库 data/app.db、data/my_app.db（0 字节）；旧构建目录 frontend/dist、dist2、dist3（删前确认 nginx 未指向）

**不要动**

- db/app.db —— 含凭据表（明文）与 PG 快照镜像，约 954MB，绝对不是垃圾文件
- backend/services/auth_cache/ —— 上游站点会话 cookie（等同有效登录态），不得外发
- data/ 下各任务目录 —— 报表产物与任务专用 SQLite
- backend/services/eflow_rules/eflow_TT_rules.xlsx —— 正式 TT 规则表（根目录同名文件只是副本）
- 历史拼写目录/文件名（data/packet_lost、battary_kpi_fetch、mw_ume_bw_ultilazation 等）——多处按字符串引用，不要顺手改名

### 5.6 配置与凭据

三层配置，优先级从高到低：环境变量（backend/.env，203 个键，改后需重启） > 数据库/配置文件（凭据、收件人、排程、远程主机、任务参数——界面改，即时生效） > 代码默认值。

- 12 个凭据分组：zte_ume、vmax_cxo、ipran_ume、ccn_ume、eflow、fms_portal、fw_kpi、mw_ume、sftp_sp、mail_126、owa_mail、weixin（系统设置 → 凭据 统一维护）
- 读取优先级：环境变量 > 数据库 > 空；列表接口返回掩码，「显示明文」与「测试连接」单独提供
- 凭据明文存于 db/app.db 的 credentials 表（credential_store 直连 SQLite，绕过 MY_APP_DB_MODE）——备份必带该文件，且按敏感介质保管
- backend/services/auth_cache/ 里的会话 cookie 等同有效登录态，不外发、不入 git、不进截图

---

## 6. 常见问题

**看板数据没有更新？**

① 先到「任务管理」查看对应任务的最近执行结果与失败聚合；② 检查顶栏「自动刷新」是否已开启（默认关闭，未开启时页面不会自动重载，需要时到顶栏右上角头像菜单里打开自动刷新，或直接手动刷新）；③ 注意部分数据本身低频同步：实时告警每分钟、微波拓扑每天 05:15、丢包每天 06:30、事件总览每小时第 20 分钟。仍不对可看「数据库数据新鲜度巡检」的执行日志，它会输出调用链与排查方向（含文件型数据源的落盘年龄）。

**页面数字与预期口径不一致？**

注意各页口径：电池看板默认只统计 24 小时内新鲜读数；MS SLA 看板以实时计算为准（可能与快照文件不一致）；丢包看板只展示最近 7 个完整自然日；CXO 看板内嵌快照，重跑同步任务才更新。

**任务长期停在 pending 不执行？**

多半是该任务未被归入任何 worker 组（GROUP_TASK_MAP），队列里永远无人认领——这是本项目已发生过四次的事故模式（finebi_report_sync、whatsapp_send_ext、sp_email_details，以及 2026-09-18 查出的 olib_soc 看板增量与 vmax_multi_data_sync）。新增任务必须在 worker_watchdog.py 的 GROUP_TASK_MAP 登记分组；陈旧 pending 占住的单飞名额 6 小时后会被 worker 自动过期释放。2026-09-18 起这类停摆不再靠人肉发现：db_freshness_check（每小时）会把未归组 / 无执行记录 / 队列滞留 / 成功逾期 / 成功但零产出五类健康异常按翻转去重主动微信+邮件通知。

**任务反复 failed？**

到 log/worker_runtime*.log 找该 task_id 的堆栈（排障首选日志；每组 worker 一个文件，任务所属组见执行认领日志）。上游不可达 → 先到「系统设置 → 凭据」点「测试连接」；口令变了 → 更新凭据。auto_retry_failed 每 10 分钟自动重试（MAX_ATTEMPTS=2，超 24 小时放弃），无需手动反复点执行。

**任务一直「执行中」不动？**

调度器没有 per-task 超时（设计缺口）。僵尸运行态由 worker 每 300 秒扫描回收（30 分钟 + PID 存活核对），无需手工干预；若任务真在长跑（如 Playwright 探测），可在任务管理页手动「停止」。

**邮件没发出去？**

EWS 邮箱故障期间，纯发信任务到点会直接「延后」（不执行、不空跑、不告警）；email_recovery（每 10 分钟）持续探测，通道恢复后按各任务时效窗口自动补发（小时报=本小时、8 小时报=本 8 小时块、日报=24 小时），过期的不再发——先查它的执行历史，而不是手动重跑原邮件任务。邮箱空间满由 mailbox_cleanup（每小时）守卫。

**如何在大屏/另一个标签页打开看板？**

右键点击左侧菜单项 → 「在新标签页打开」；或直接访问直链 http://<host>/myapp/?page=<key>。配合顶栏「自动刷新」即可长期挂机展示。

**上传的数据质量如何确认？**

「数据上传」页入库后会给出问题面板与质量评分；确认无问题后可到「表浏览器」查看数据与字段画像，再用「分析仪表盘」出图。

**忘记某个指标/术语的定义？**

多数看板的指标旁有口径说明图标（Metric Explain）；更完整的术语表与逐页手册见项目文档 docs/manual/（01-overview 术语表、11-feature-guide 功能页手册）。

---

*更多细节参见项目文档：docs/manual/（01 总览与术语表 · 04 任务系统 · 11 功能页手册 · 13 运维手册 · 14 外部系统与数据流）。*
