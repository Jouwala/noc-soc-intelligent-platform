# 各部门关键指标初版（D4 初稿）

> 基准日：2026-12-29。来源：`apps/portal/v3/team_portal/scope-map.json`（团队门户默认可见矩阵）、
> `apps/portal/src/data/initialDashboards.ts`、`apps/my_app/docs/manual/11-feature-guide.md`、
> `apps/my_app/frontend/src/App.tsx`（`AR_PAGE_DEFAULTS` 页面建议刷新）。
>
> 本版是**根据项目现有数据与页面反推的初稿**：现有项来自默认团队矩阵，候选补充项来自 my_app 已有页面；
> 所有口径均为“初稿”，在业务部门确认前不写入正式指标字典，也不直接改门户目录。

## 一、使用说明

- **现有入口**：默认团队门户已经可见的指标/功能入口，不代表全部都是需要纳入指标字典的字段；工具类入口已合并说明。
- **候选补充**：项目已有数据页、但在该团队默认矩阵中未直接出现的指标；是否补充由业务方确认。
- **状态**：本文件全部为 `初稿待确认`；业务方确认后改为 `已确认`，再做门户落地。
- **邮件相关**：本版遇到邮件/EWS 的现有入口按用户指示暂缓，不放入候选补充表。
- **刷新列**：`AR_PAGE_DEFAULTS` 的页面建议自动刷新间隔，不等于上游数据更新频率；正式口径需业务方确认实际更新频率。

## 二、FO（一线监控/值班）

**现有团队门户指标/功能入口（默认矩阵）**

- Daily Operation：Alarm、TT、WO、CR。
- Network Status：CXO View（用户/流量/带宽）、可用率（2G/3G/4G）。
- Domain Dashboard：FO View。
- GIS MAP：告警地图、人员地图、微波实时、IPT 电源、IP 物理/地理拓扑、Packet Loss 地图。
- Knowledge Q&A：TT/Alarm 分析、知识问答、快速问答、Master Site；另含客户投诉处理、升级机制、用户反馈、10 个 OSS 登录入口。
- Auto-Report：10 类邮件日报（Site-Down 1H/8H、Battery、TTs & MTTR、Packet Loss、SpareParts、Consumables、RAN UME Daily、MS WOs SLA、MS Contract KPIs）。

**建议补充指标初稿**

| 指标 ID | 提议指标 / 看板 | 口径初稿（以现有页面为准） | 数据源 / 页面 | 页面建议刷新 | 状态 |
| --- | --- | --- | --- | --- | --- |
| D4-FO-01 | VIP 站点实时告警 | VIP 告警条数 / VIP 站点总数；无 VIP 站点时明确显示无数据 | `vip_gis`（VIP 站点地图） | 300s（数据取自实时告警） | 初稿待确认 |
| D4-FO-02 | 站点重复断站 | 统计时间窗内的重复断站事件数、涉及站点等，沿用重复断站页现口径 | `repeat_site_down` | 300s | 初稿待确认 |
| D4-FO-03 | 站点可用率 | 按站点/制式（2G/3G/4G）统计月度/周度可用率、低于阈值天数、VIP 站点、关联工单 | `site_avail` | 300s | 初稿待确认 |
| D4-FO-04 | NOC 操作人分析 | 按 NOC 操作人统计根因错位率、平均处理时长、夜班单占比、SLA 通过率 | `noc_analyst` | 300s | 初稿待确认 |
| D4-FO-05 | 实时告警四档严重度分布 | 实时活动告警快照按 V2 四档严重度（CRITICAL/HIGH/MEDIUM/LOW）统计，并保留上游原始级别 | `alarmV2` | 60s | 初稿待确认 |

## 三、BO（无线优化 / 传输 / 核心网）

**现有团队门户指标/功能入口（默认矩阵）**

- Daily Operation：Alarm、CR。
- Network Status：CXO View（用户/流量/带宽）、CXO RealTime Dashboard。
- Network Benchmark：Speedtest、Meta。
- Domain Dashboard：BO View。
- GIS MAP：覆盖与用户、微波实时、IP 物理/地理拓扑、Packet Loss 地图。
- Knowledge Q&A、客户投诉处理、升级、反馈及 10 个 OSS 登录入口；Auto-Report：Battery、Packet Loss、RAN UME Daily 三类。

**建议补充指标初稿**

| 指标 ID | 提议指标 / 看板 | 口径初稿（以现有页面为准） | 数据源 / 页面 | 页面建议刷新 | 状态 |
| --- | --- | --- | --- | --- | --- |
| D4-BO-01 | 核心网 CN KPI | 核心网 PS 域附着成功率、SGSN/MME 负荷、SGW/PGW 流量与用户面时延（日趋势） | `cn_kpi` | 300s | 初稿待确认 |
| D4-BO-02 | IP RAN 链路流量覆盖率与利用率 | 链路流量覆盖率（有流量边/总边）；链路按 tx/rx 利用率分档展示 | `ipranTopo` | 300s | 初稿待确认 |
| D4-BO-03 | IP Core 链路利用率 / 链路数 | IP Core 层链路利用率、链路总数与覆盖率（与门户 IPCORE 卡口径区分） | `ipcore` | 300s | 初稿待确认 |
| D4-BO-04 | PRTG 核心链路健康度 | 25 个核心链路传感器的 Up/Unusual/Down、In/Out/Total、Errors、Discards、可用率、Last Down | `prtg_links` | 60s | 初稿待确认 |
| D4-BO-05 | VMAX Top APP 流量 | VMAX Top APP 流量排行（按现有页口径） | `vmax_topapp` | 300s | 初稿待确认 |
| D4-BO-06 | SOC 多维趋势 | 流量 / TCP / 分业务类目等的小时与天粒度趋势 | `socTrendDashboard` | 900s | 初稿待确认 |

## 四、FLM（现场维护 / 抢修）

**现有团队门户指标/功能入口（默认矩阵）**

- Daily Operation：Alarm、TT、WO、PMT、SPMS。
- Network Status：可用率（2G/3G/4G）。
- Domain Dashboard：SP View、FLM View。
- GIS MAP：告警地图、人员地图、微波实时、IPT 电源、IP 物理/地理拓扑、Packet Loss 地图。
- Knowledge Q&A、升级、反馈及 10 个 OSS 登录入口；Auto-Report：Site-Down 1H/8H、Battery、TTs & MTTR、SpareParts、Consumables、MS WOs SLA、MS Contract KPIs。

**建议补充指标初稿**

| 指标 ID | 提议指标 / 看板 | 口径初稿（以现有页面为准） | 数据源 / 页面 | 页面建议刷新 | 状态 |
| --- | --- | --- | --- | --- | --- |
| D4-FLM-01 | FME 工程师排名 | 按 FME/Supervisor 统计所辖站点可用率与 WO 处理情况，给出可用率排名与 WO 排名 | `fme_ranking` | 300s | 初稿待确认 |
| D4-FLM-02 | 站点可用率 | 同 FO 候选，按站点/制式（2G/3G/4G）月度/周度可用率及低可用天数 | `site_avail` | 300s | 初稿待确认 |
| D4-FLM-03 | 站点重复断站 | 重复断站事件数、涉及站点等（沿用现页口径） | `repeat_site_down` | 300s | 初稿待确认 |
| D4-FLM-04 | PM 执行分析 | PM 计划完成情况、超期站点、月度趋势与流程推进（分析明细默认收起，点开后查看） | `pm_analysis` | 900s | 初稿待确认 |
| D4-FLM-05 | 5G 站点告警与指标 | 5G 站点实时告警 + 9 个全网指标曲线（DL/UL PRB、DL/UL 流量、DL/UL 吞吐、活跃用户、用户体验速率等） | `site5g` | 60s | 初稿待确认 |

## 五、SMC（服务管理 / 运营分析）

**现有团队门户指标/功能入口（默认矩阵）**

- Daily Operation：Alarm、TT、WO。
- Network Status：CXO View（用户/流量/带宽）、可用率（2G/3G/4G）。
- GIS MAP：告警地图、微波实时、IPT 电源、IP 物理/地理拓扑、Packet Loss 地图。
- Knowledge Q&A、客户投诉处理、升级、反馈及 10 个 OSS 登录入口；无默认 Auto-Report 项。

**建议补充指标初稿**

| 指标 ID | 提议指标 / 看板 | 口径初稿（以现有页面为准） | 数据源 / 页面 | 页面建议刷新 | 状态 |
| --- | --- | --- | --- | --- | --- |
| D4-SMC-01 | NUR 网络不可用率 | 按站点/区域/故障根因分析网络不可用率与停机损失；日/周/月粒度，与 MS SLA 口径对齐 | `nur` | 300s | 初稿待确认 |
| D4-SMC-02 | MS SLA 运营 KPI | NUR、WO SLA 达成率、Network KPI、Per-Site 站点占比、工单时效；注意：Network/Per-Site 仅日/月档 | `ms_sla` | 300s | 初稿待确认 |
| D4-SMC-03 | 可用率多维矩阵 | 可用率多维分析（数据源 `avail_recon` 的 `availability_daily`） | `avail_ms` | 300s | 初稿待确认；依赖 O-05 数据回补 |
| D4-SMC-04 | 县维度可用率 | 按县/站点/制式统计可用率，数据来自站点级日表；缺数据不得记为 0 | `avail_county` | 300s | 初稿待确认 |
| D4-SMC-05 | 站点可用率 | 按站点/制式月度/周度可用率、低可用天数、VIP 站点、关联工单 | `site_avail` | 300s | 初稿待确认 |
| D4-SMC-06 | 工单 SLA / 合同 KPI | MS WOs SLA 与 MS Contract KPI 的页面指标（正式口径待业务确认） | `ms_wo_sla`、`ms_contract_kpi` | 300s | 初稿待确认 |

## 六、CXO（高管 / 经营视角）

**现有团队门户指标/功能入口（默认矩阵）**

- Network Status：CXO View（用户/流量/带宽）、可用率（2G/3G/4G）。
- Network Benchmark：Speedtest、Meta。
- Domain Dashboard：CXO View。
- GIS MAP：告警地图、覆盖与用户、微波实时、Packet Loss 地图。
- 客户投诉处理、升级、反馈；无 Knowledge Q&A 与 Auto-Report 默认项。

**建议补充指标初稿**

| 指标 ID | 提议指标 / 看板 | 口径初稿（以现有页面为准） | 数据源 / 页面 | 页面建议刷新 | 状态 |
| --- | --- | --- | --- | --- | --- |
| D4-CXO-01 | CXO 经营看板 | 网络健康指数、重点故障事件、KPI 达成趋势、运维投入等宏观视图 | `cxoDashboard` | 300s | 初稿待确认 |
| D4-CXO-02 | VMAX CXO 日粒度 | 以周一至周日为横轴，本周/前一周/前两周三条日粒度曲线呈现 CXO 决策指标 | `vmaxCxoDashboard_Daily` | 300s | 初稿待确认 |
| D4-CXO-03 | CXO 90 天经营视角 | 90 天日粒度经营趋势（来自 `vmaxCxoDashboard_90Days` 页面现有口径） | `vmaxCxoDashboard_90Days` | 900s | 初稿待确认 |
| D4-CXO-04 | 重大故障事件总览 | 全网重大 Incident 进展、影响范围、抢修投入（每小时 FineBI FTP 快照） | `incident_overview` | 300s | 初稿待确认 |
| D4-CXO-05 | NUR 与 MS SLA 摘要 | NUR、WO SLA、Network KPI 等运营摘要（与 SMC 同源页面） | `nur`、`ms_sla` | 300s | 初稿待确认 |
| D4-CXO-06 | SOC 多维趋势 | 流量 / TCP / 业务类目等趋势 | `socTrendDashboard` | 900s | 初稿待确认 |
| D4-CXO-07 | VMAX Top APP 流量 | VMAX Top APP 流量排行（按现有页口径） | `vmax_topapp` | 300s | 初稿待确认 |

## 七、共用数据质量提示

- 本初稿涉及的 RAN/Main KPI、iPRAN KPI、MS SLA、可用率核对与工单进度数据，当前存在数据层滞后（见 `platform-baseline-2026-12-29.md` 与 `platform-issue-ownership-v0.1.md` O-01～O-06）；归属已划到对应数据域 Owner。
- 邮件/EWS 相关的现有 Auto-Report 入口按用户指示暂缓处理。

## 八、下一步收口方式

1. 各团队业务负责人逐项标记：保留（现有/候选）、修改口径、删除、另增；
2. 数据指标线把确认后的指标补入正式指标字典（D5），补充数据源、更新频率、责任部门与验收人；
3. 门户功能线按确认结果修改 `initialDashboards.ts` / 团队可见矩阵，补中英字典并跑门户守卫；
4. 本文件升级为 v1.0 后，才作为部门正式指标清单。
