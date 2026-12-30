# 门户功能：看板与指标现状清单 v0.1

> 基准日：2026-12-29（UTC）。数据来源：`apps/portal/src/data/initialDashboards.ts`、
> `apps/portal/v3/team_portal/scope-map.json`、`apps/my_app/frontend/src/App.tsx` 的 `PAGE_META`。
> 本文件只做现状盘点和候选池，**没有修改门户配置**；业务指标是否增删要等各团队确认。

## 一、默认门户看板目录

- 默认目录共 **55 个看板**，全部 `status=online`；其中 54 个直链 my_app 页面，1 个为外部 RAG 知识问答入口。
- 覆盖 **10 个分类**、**28 个部门/归属**（按 `department` 字段统计）。

### 1.1 分类分布

| 分类 | 数量 |
| --- | --- |
| 网络性能与无线/核心网 | 10 |
| 自动化调度与数据集成 | 8 |
| 告警与工单故障 | 7 |
| 传输承载与业务时延 | 7 |
| MS 运维管理 | 7 |
| MS 综合运维管理 | 5 |
| 现场动力与备件仓储 | 5 |
| 其他 | 3 |
| 网络性能 | 2 |
| 备件仓储 | 1 |

### 1.2 部门 / 归属分布（主要项）

| 部门 / 归属 | 看板数 |
| --- | --- |
| DevOps 架构部 | 10 |
| 数据运营部 | 5 |
| 传输与 IP 网管部 | 4 |
| BO 二线无线优化部 | 3 |
| MS 运维部 | 3 |
| MS 运营管理部 | 3 |
| BO 传输专家组 | 2 |
| BO 核心网专家组 | 2 |
| FLM 现场抢修部 | 2 |
| FO 一线值班室 | 2 |
| 运维专家组 | 2 |
| 其余 17 个部门 / 归属 | 各 1 |

完整 55 条清单见附录 A。

## 二、团队门户可见矩阵

依据仓库默认的 `v3/team_portal/scope-map.json`（运行时管理员可通过界面调整并落库；这里只盘默认值）：

- 共 **12 个域**、**53 个可配置项**；按团队可见项合计：**FO 41、BO 32、FLM 39、SMC 28、CXO 12**。
- 五个团队各自的可见项数量是当前基线，不代表业务上“应有”的数量。

| 域 | 项目数 | FO | BO | FLM | SMC | CXO |
| --- | --- | --- | --- | --- | --- | --- |
| Daily Operation | 6 | 4 | 2 | 5 | 3 | 0 |
| Network Status | 3 | 2 | 2 | 1 | 2 | 2 |
| Network Benchmark | 2 | 0 | 2 | 0 | 0 | 2 |
| Domain Dashboard | 6 | 1 | 1 | 2 | 0 | 1 |
| GIS MAP | 8 | 7 | 5 | 7 | 6 | 4 |
| Knowledge Q&A | 4 | 4 | 4 | 4 | 4 | 0 |
| 客户投诉处理 | 1 | 1 | 1 | 0 | 1 | 1 |
| Auto-report | 10 | 10 | 3 | 8 | 0 | 0 |
| OSS Portal Login | 10 | 10 | 10 | 10 | 10 | 0 |
| 客户投诉查询（已下线） | 1 | 0 | 0 | 0 | 0 | 0 |
| 升级机制 | 1 | 1 | 1 | 1 | 1 | 1 |
| 用户反馈 | 1 | 1 | 1 | 1 | 1 | 1 |
| **合计** | — | **41** | **32** | **39** | **28** | **12** |

## 三、候选页面池（不是“缺失”结论）

my_app `PAGE_META` 共 89 个页面键（另加动态注入的 FineBI 页），其中 **49 个页面键没有出现在默认门户目录的直链中**：

```text
alarmV2 ap_center avail_county avail_flm avail_ms bm_meta bm_speedtest cn_hourly_kpi
cn_kpi_5mins com_report coverage cr_analysis cs_cn_kpi cs_cn_kpi_15mins dwdm eflow_flow
imonitor ipcore ipranTopo ipt_power location ms_contract_kpi ms_wo_sla nocTopology
olibTopo olibTopo_v2 person pm_analysis ps_cn_kpi ps_cn_kpi_15mins ran_inventory
ran_kpi_15mins repeat_site_down site5g site_kpi_rt site_sync_ops socTrendDashboard
sp_details sp_report tt tt_state v1_ttwo vip_gis vmaxCxoDashboard_90Days
vmax_selftest vmax_topapp vmax_user_cca warehouse_summary wo
```

> 注意：其中不少**可能已经在 v3 团队门户、外部大屏或嵌入页中使用**（例如 `olibTopo` / `olibTopo_v2` 在团队门户 GIS MAP 里，`ipcore` 在门户关键服务卡里）；本清单只说明“默认门户目录未直接登记”，不能直接当成缺口，更不能不经确认就批量加卡。

## 四、当前阻塞

原规划第 2 项要求“各个部门门户看板根据各专业要求继续补充关键指标”，目前缺少的是**业务输入**，不是代码能力：

- 不知道各团队要补哪些指标、口径和展示位置；
- 不知道指标的验收人是谁；
- 不知道这些指标是否已有数据源、是否需要新采集任务。

因此本轮没有改动门户目录、团队可见矩阵或 i18n 文案。

## 五、关键指标需求收集模板（发给 FO / BO / FLM / SMC / CXO）

| 字段 | 说明 | 示例填法 |
| --- | --- | --- |
| 提出团队 | FO / BO / FLM / SMC / CXO | BO |
| 指标名称 | 业务方使用的名称 | 某 KPI 达标率 |
| 所属看板 / 栏目 | 放在哪个团队门户的哪个域 | Network Status |
| 口径 | 分子、分母、筛选范围、粒度 | 由业务方写明，不接受口头“就是那个数” |
| 数据源 / 表或接口 | 已有表、页面或上游系统 | 若无请写“无数据源” |
| 更新频率 | 实时 / 每 15 分钟 / 每小时 / 每日 | 每 15 分钟 |
| 展示形式 | 卡片 / 表格 / 图表 / 下钻 | 卡片 + 明细 |
| 业务负责人 | 对口径和验收负责的人 | 岗位或姓名 |
| 期望上线时间 | 日期 | 2027/1/xx |
| 验收人 | 谁确认数据正确 | 岗位或姓名 |

**收表后的可执行路径**：确认口径与数据源 → 补指标字典 → 如需新增采集则立任务 → 改门户 `initialDashboards.ts` / 团队矩阵 → 补中英字典 → 跑门户 lint/build、文档一致性守卫 → 走 PR/CI/冒烟/审核/部署。

## 附录 A：默认门户看板完整清单（55 条）

| 页面 key | 看板标题 | 部门 / 归属 | 分类 |
| --- | --- | --- | --- |
| sync | Task Manager (任务管理 / 自动化调度总控) | DevOps 架构部 | 自动化调度与数据集成 |
| alarm | Alarm Dashboard (实时告警看板) | FO 一线监控值班 | 告警与工单故障 |
| prtg_links | PRTG Link Health (核心链路健康度) | 传输与 IP 网管部 | 网络性能与无线/核心网 |
| ttwo | TT&WO Dashboard (故障与运维工单流转看板) | FO / FLM 工单派发组 | 告警与工单故障 |
| nur | NUR Dashboard (网络不可用率分析) | MS 运营管理部 | 网络性能与无线/核心网 |
| ms_sla | MS Operation KPI 看板 (MS SLA 运营考核) | MS 运维部 | MS 综合运维管理 |
| cxoDashboard | CXO Dashboard (高管经营看板) | 总裁办 / 战略部 | MS 综合运维管理 |
| gis | GIS Map (全网基站地理空间分布图) | 网规网优部 | 现场动力与备件仓储 |
| realtime_alarm | RealTime Alarm Map (实时告警地图) | FO 监控中心 | 告警与工单故障 |
| alarmManagement | Alarm Management (告警管理看板) | 运维专家组 | 告警与工单故障 |
| packet_loss | Packet Loss Dashboard (传输链路丢包看板) | 传输与 IP 网管部 | 传输承载与业务时延 |
| mwUmeTopology | MW Topology (微波网络拓扑看板) | 传输与 IP 网管部 | 传输承载与业务时延 |
| mwRealTime | MW Real-Time (微波实时 NOC 看板) | 传输与 IP 网管部 | 传输承载与业务时延 |
| battery | Battery Dashboard (基站电池健康度看板) | 动力配套部 | 现场动力与备件仓储 |
| ip_trace | IP Trace (IP 链路探测诊断) | IP 核心网部 | 传输承载与业务时延 |
| incident_overview | Incident Overview (重大故障事件总览) | 应急保障中心 | 告警与工单故障 |
| warehouse | Warehouse Dashboard (备件仓库流转看板) | 供应链与备件中心 | 现场动力与备件仓储 |
| overview | Overview (数据总览) | 综合运营部 | MS 综合运维管理 |
| tables | Table Browser (数据表浏览器) | 数据仓库部 | 自动化调度与数据集成 |
| upload | Data Upload (离线数据上传中心) | 数据运营部 | 自动化调度与数据集成 |
| archive | Archive (分析归档) | 数据运营部 | 自动化调度与数据集成 |
| dashboard | Dashboard (分析仪表盘) | 数据运营部 | 自动化调度与数据集成 |
| settings | Settings (系统设置 / 凭据管理) | DevOps 架构部 | 自动化调度与数据集成 |
| email_reports | Task Report Files (任务报告文件中心) | 数据运营部 | 自动化调度与数据集成 |
| portalLogin | Portal Login (网管门户一键登录) | DevOps 架构部 | 自动化调度与数据集成 |
| — | RAG Knowledge Q&A (本地知识问答 / Open WebUI) | 数据运营部 | 其他 |
| eflow_qa | eFlow Knowledge Base (eFlow 知识库 / TT 快速分析) | 运维专家组 | 告警与工单故障 |
| site_avail | Site Availability (站点可用率看板) | MS 运营管理部 | MS 综合运维管理 |
| help | Help (使用帮助 / 操作手册) | DevOps 架构部 | 其他 |
| feedback | Issue Feedback (问题反馈 / 建议提报) | DevOps 架构部 | 其他 |
| ran_cells_kpi | RAN Cells KPI (RAN 小区可用率达标看板) | DevOps 架构部 | 网络性能 |
| vmaxCxoDashboard | VMAX CXO Original View (VMAX CXO 原版看板) | DevOps 架构部 | MS 运维管理 |
| vmaxCxoDashboard_Daily | VMAX CXO Daily View (VMAX CXO 天粒度看板) | DevOps 架构部 | MS 运维管理 |
| sp_material | Material Summary (备件物料库存与消耗汇总) | DevOps 架构部 | 备件仓储 |
| ume_in_kpi | Customer Service KPI (客户业务 KPI) | DevOps 架构部 | 网络性能 |
| fme_ranking | FME Ranking (FME 工程师排名) | FLM 现场抢修部 | MS 运维管理 |
| noc_analyst | NOC Operator Analysis (NOC 操作人分析) | FO 运维分析组 | MS 运维管理 |
| ms_nur_only | MS NUR Only (MS 网络不可用率专页) | MS 运维部 | MS 运维管理 |
| ms_sla_only | MS SLA Only (MS SLA 专页) | MS 运维部 | MS 运维管理 |
| finebi_mttr | MTTR Dashboard Monthly&Weekly (平均修复时间分析) | MS 质量管理组 | MS 综合运维管理 |
| finebi_availability_daily | Availability Daily Dashboard (全网可用率日度看板) | FO 一线值班室 | 网络性能与无线/核心网 |
| finebi_spare | Spare Management Audit Dashboard (备件管理与审计) | FO 备件管理组 | 现场动力与备件仓储 |
| finebi_availability_tt | Availability Dashboard (TT Related) (工单关联可用性) | FO 一线值班室 | 告警与工单故障 |
| finebi_cm_dashboard | CM Dashboard (纠正性维护与现场抢修看板) | FLM 现场抢修部 | 现场动力与备件仓储 |
| finebi_kpi_2g | 2G_Daily_KPI (2G 语音与无线质量日报) | BO 二线无线优化部 | 网络性能与无线/核心网 |
| finebi_kpi_3g | 3G_Daily_KPI (3G 性能与吞吐量日报) | BO 二线无线优化部 | 网络性能与无线/核心网 |
| finebi_kpi_4g | 4G_KPI_Daily (4G LTE 核心性能日报) | BO 二线无线优化部 | 网络性能与无线/核心网 |
| finebi_daily_availability | Daily_Availability_KPI (日常全网可用性统计) | BO 综合分析部 | 网络性能与无线/核心网 |
| cn_kpi | CN KPI _V2 (核心网性能与附着成功率 V2) | BO 核心网专家组 | 网络性能与无线/核心网 |
| finebi_ipran_4region | IP RAN Region KPI (IP 承载网分区性能报表) | BO 传输专家组 | 传输承载与业务时延 |
| finebi_ipran_hq | IP RAN (IPCORE HQ-ODC & Banjor/ELWA & OLT) | BO 骨干传输组 | 传输承载与业务时延 |
| finebi_metro_ring | IP RAN Metor Ring KPI (城域环网性能 KPI) | BO 传输专家组 | 传输承载与业务时延 |
| finebi_fw_daily | FW_Daily_KPI (防火墙安全与出口流量日报) | BO 网络安全组 | 网络性能与无线/核心网 |
| finebi_cn_kpi_monthly | CN Monthly KPI (核心网月度综合运营报表) | BO 核心网专家组 | 网络性能与无线/核心网 |
| bp_report | BP Cells Report | MS 运营管理部 | MS 运维管理 |
