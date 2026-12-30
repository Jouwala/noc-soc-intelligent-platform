# 指标字典与数据源台账 v0.1

> 基准日：2026-12-29（UTC）。数据来源：本机 my_app 只读接口、仓库内配置与手册。
> 本版只把**平台可自行核实**的指标、数据源和拓扑流量缺口填实；业务指标口径必须由各专业部门确认，不在这里臆造。

## 一、台账字段

| 字段 | 说明 |
| --- | --- |
| 指标 ID | `M-xxx`，稳定编号 |
| 指标名称 | 中文名 |
| 口径 | 计算方式或统计对象 |
| 数据源 | 接口 / 表 / 任务 |
| 更新频率 | 实时、每分钟、每 15 分钟、每小时、每日等 |
| 责任部门 | 对指标口径和业务解释负责的部门 |
| 状态 | 已验证 / 待确认 / 待接入 |

## 二、指标字典（平台与数据源类首批）

| 指标 ID | 指标名称 | 口径 | 数据源 | 更新频率 | 责任部门 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| M-001 | API 与数据库健康状态 | `status` / `db_mode` / `database` / `db_exists` | `GET /api/health` | 实时 | 平台 | 已验证 |
| M-002 | 任务注册、启停与运行数 | `/api/tasks` 中任务总数、启用数、停用数、`running=True` 数 | `GET /api/tasks` | 实时 | 平台 | 已验证 |
| M-003 | 任务执行新鲜度分布 | 按 `freshness_status` 统计（healthy / warning / recovering / running / disabled 等） | `GET /api/tasks` | 实时 | 平台 | 已验证 |
| M-004 | 数据新鲜度巡检结果 | 最新巡检的 `fresh`、`checked_items`、`stale_count`、`db_reachable/db_total`、`task_health_issues` | `GET /api/tasks/db_freshness_check/history?limit=1` 的 `result_json` | 每小时 | 平台 | 已验证 |
| M-005 | 近期任务失败聚类 | 按错误首行聚类后的次数、状态、涉及任务（只使用错误分类，不展示原始报错全文） | `GET /api/tasks/failures?days=N` | 实时 | 平台 | 已验证 |
| M-006 | 拓扑链路流量覆盖率 | `meta.traffic.matchedEdges / totalEdges`，仅统计 ipran / metro / ipcore 的流量；DWDM 走光功率口径，不纳入流量覆盖率 | `GET /api/ipran-topo/graph?layer=...&traffic=1` 的 `meta.traffic` | 约 15 分钟（随 `ipran_kpi_sync`） | 传输与 IP 网管部 + 平台 | 已验证 |

> M-004 的口径：巡检执行成功只代表“检查手段可用”，不代表数据新鲜；数据滞后由 `fresh=False` 与 `stale_count` 暴露。
> M-006 的缺数必须显示 N/A，不能用 0% 代替。

## 三、数据源台账

### 3.1 已注册任务按分类统计（2026-12-29 快照，共 96 个）

| 任务分类 | 任务数 |
| --- | --- |
| eflow | 14 |
| kpi_email | 12 |
| general | 10 |
| whatsapp | 8 |
| email | 8 |
| availability | 6 |
| ran_ume | 5 |
| cnn_kpi | 3 |
| olib_soc | 3 |
| ipran_kpi | 2 |
| packet_loss | 2 |
| battery | 2 |
| mw_ume | 2 |
| ume_in | 2 |
| cn_ems | 2 |
| ngi_data | 2 |
| fw_kpi | 1 |
| mailbox | 1 |
| incident_overview | 1 |
| cm_data | 1 |
| sp | 1 |
| sp_online | 1 |
| sp_material | 1 |
| gp_ran | 1 |
| ipt_power | 1 |
| site_outage | 1 |
| ms_sla | 1 |
| main_kpi | 1 |
| network_kpi | 1 |

任务注册、启停、Cron 与最新执行记录的权威来源是 my_app 的 `/api/tasks` 与 `backend/task_registry.py`；
本表只用于盘点数据源覆盖面，不重复抄任务注册表。逐任务的调度与口径见 `apps/my_app/docs/manual/04-task-system.md`。

### 3.2 数据新鲜度巡检覆盖的库 / 域（最新一轮）

| 库 / 域 | 本轮滞后/异常项 | 说明 |
| --- | --- | --- |
| `ran_kpi_daily.sqlite3` | 4 | 2G/3G/FDD/TDD 日 KPI 无最新日数据 |
| `ran_kpi_daily_202606.sqlite3` | 4 | 同上，历史归档库同类缺口 |
| `db.sqlite3` | 9 | main KPI 的 2G/3G/4G 小区、站点、分组日表 |
| `ipran_ume_kpi.sqlite3` | 10 | 采样窗口内无数据，需核对采样时刻与采集任务 |
| `lbr_ms_sla_kpi.sqlite3` | 6 | MS SLA 多小时表无最新日数据 |
| `avail_recon` 可用率核对宽表 | 1 | `availability_daily` 最新值早于期望 |
| `progress` Progress 宽表 | 1 | `progress_full` 最新值早于期望 |
| `task_health` | 3 | 2 个 WhatsApp 同步任务 24 小时无执行记录；2 个任务因外部依赖不可用逾期 |

> 快照时间 2026-12-29 14:18 UTC（巡检完成时间）。完整原因见 `platform-baseline-2026-12-29.md`。
> 上表只是“巡检口径下发现滞后”的域，不是 my_app 全部数据源清单。

## 四、IP 网络拓扑流量覆盖基线与缺口（2026-12-29 13:30 UTC 采样）

### 4.1 覆盖率

| 拓扑层 | 有流量边 / 总边 | 覆盖率 | 采集表行数 | 备注 |
| --- | --- | --- | --- | --- |
| ipran | 138 / 144 | 95.8% | 12113 | 8 张端口 KPI 表合并快照 |
| metro | 45 / 51 | 88.2% | 12113 | 与 ipran 共用快照；缺失边相同 |
| ipcore | 114 / 126 | 90.5% | 12113 | 含 `IPCORE_SWITCHES` 交换机接口表 |
| dwdm | 0 / 23 | — | — | **不纳入流量口径**：DWDM 走光功率，0/23 不是缺口 |

数据来源：`GET /api/ipran-topo/graph?layer=<layer>&traffic=1`，`meta.traffic`；采样时刻 `2026-12-29 13:30:00`。

### 4.2 ipran / metro 缺失流量的边（6 条，两层相同）

1. `ODC-M6000-8S-DCW1` ↔ `ODC_SPE03`
2. `M6K_2S16_Chocolate_City_UPE99` ↔ `M6K_2s16_SKD_UPE98`
3. `M6K_2s16_12th_Street_UPE96` ↔ `M6K_2s16_Nigeria_House_UPE97`
4. `M6K_2S16_Logan_Town_UPE100` ↔ `M6K_2S16_Chocolate_City_UPE99`
5. `9000-8EA_SPE01` ↔ `M6K_2S16_Logan_Town_UPE100`
6. `9000-8EA_SPE01` ↔ `ODC_SPE03`

### 4.3 ipcore 缺失流量的边（12 条）

1. `HQ-M6K-8S_Plus_PS02` ↔ `HQ-M6K-8S_Plus_PS01`
2. `ODC-M6000-8S-DCW1` ↔ `ODC_SPE03`
3. `ODC-M6000-8S-DCW2` ↔ `5950-60sm-E02(ODCBSC)`
4. `ODC-M6000-8S-DCW1` ↔ `HQ-M6K-8S_Plus_PS01`
5. `5950-60sm-E02(ODCBSC)` ↔ `5950-60sm-E01(ODCBSC)`
6. `HQ_MSC2-5960QU-SR-Leaf-03` ↔ `HQ_MSC2-5960QU-SR-Leaf-04`
7. `ODC-M6000-8S-DCW2` ↔ `ODC-M6000-8S-DCW1`
8. `5950-60sm-E01(ODCBSC)` ↔ `ODC-M6000-8S-DCW1`
9. `5960-4M-HC_1` ↔ `5960-52TM`
10. `5950_GUL02` ↔ `5950_GUL01`
11. `ODC-M6000-8S-DCW2` ↔ `HQ-M6K-8S_Plus_PS02`
12. `HQ_MSC2-5960QU-SR-Leaf-10` ↔ `HQ-9904S-Spine01`

### 4.4 已定位的候选原因（只读分析，未改采集配置）

- `IPRAN_ALL_PORTS` 的 `nfctid` 包含 `bn.me.ZXR10.15K-M6000-2S16`、`bn.me.ZXCTN.15K-9000-8EA` 等型号，但**不含 `15K-M6000-8S-Plus`**；拓扑中 `ODC-M6000-8S-DCW1`、`HQ-M6K-8S_Plus_PS01/02`、`ODC-M6000-8S-DCW2` 的型号均为 `15K-M6000-8S-Plus`，且不在 `IPRAN_ALL_PORTS` 的 `uilocations` 中。
- ipran 缺口中除第 1 条外，其余 5 条的端点都在 `IPRAN_ALL_PORTS` 的 94 个网元里；因此不能只归因为“没配网元”，下一步要核对采集表是否有对应端口行、端口名是否匹配。
- ipcore 缺口中，多个交换机型号已在 `IPCORE_SWITCHES` 的 `nfctid` 内（5950/5960/9904S 等），同样需要按 `(网元, 端口名)` 核对采集表与 `ifName` 映射；M6000-8S-Plus 相关边先按上一条处理。
- M6000-8S-Plus 是否能通过 `BNCTN.PMP` 查询、需要什么类型/MOC、增加查询后的负载，都需要在 UME 验证；**本轮没有修改 `ipran_kpi_config.json`，也没有连接 UME**。

### 4.5 下一步

1. 安排 UME 只读核验窗口，确认 M6000-8S-Plus 的查询可行性与负载；
2. 对剩余 5 条 ipran 边逐个查采集表端口行与匹配结果；
3. 补齐后重算覆盖率，并同步更新 `apps/my_app/docs/manual/11-feature-guide.md` 中对应的覆盖数字。

## 五、待业务方确认（阻塞）

- 已按项目现有页面与数据生成部门初稿：`data-metrics-departments-v0.1.md`（FO/BO/FLM/SMC/CXO），全部标“初稿待确认”。
- 2026-12-30 平台侧完成页面与数据源复核，27 个候选页均可在代码与手册中定位；已生成逐团队签收表 `data-metrics-confirmation-v0.2.md`，业务签收字段保持“待确认”。
- 业务部门逐项确认口径、看板位置、数据源、更新频率、责任部门与验收人后，再把确认结果补入本台账。
