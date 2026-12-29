# 平台问题归属 v0.1

> 基准时间：2026-12-29 16:00 UTC 左右。依据：
> - 数据新鲜度巡检 2026-12-29 15:18 UTC（检查 127 项，滞后/异常 38 项）；
> - `GET /api/tasks`（96 个任务，91 个启用，20 个 warning，全部与邮件/EWS 通道相关）；
> - 用户指示：**邮件通道这几天有问题，先不用管**。
> 归属由 lead 直接划定；Owner 用工作线/模块角色表示，平台负责人可按岗位映射到具体人。

## 一、归属原则

| 归属角色 | 负责范围 | 判定依据 |
| --- | --- | --- |
| **平台基础线 · 任务调度 / 健康巡检 Owner（lead）** | 调度规则、任务健康巡检逻辑、基线采集与告警去噪 | `backend/services/db/db_freshness_check.py`、`task_runner`、基线脚本 |
| **数据指标线 · RAN/KPI Owner** | RAN 日 KPI、Main KPI 及对应主数据域 | `ran_kpi_daily*.sqlite3`、`db.sqlite3` 的 KPI 表；任务 `network_kpi_sync` / `ran_ume_daily` / `main_kpi_sync` |
| **数据指标线 · 传输/IP Owner** | iPRAN KPI、拓扑与流量数据 | `ipran_ume_kpi.sqlite3`；任务 `ipran_kpi_sync`；D3 拓扑流量覆盖 |
| **数据指标线 · MS SLA Owner** | MS SLA KPI 及回退库 | `lbr_ms_sla_kpi.sqlite3`；任务 `ms_sla_full` |
| **数据指标线 · 可用率核对 Owner** | 可用率核对宽表与派生可用率 | `avail_recon` 的 `availability_daily`；任务 `avail_recon_sync` |
| **数据指标线 · 工单进度 Owner** | Progress 宽表与派生进度 | `progress` 的 `progress_full`；任务 `progress_sync` |
| **邮件通道 Owner（暂缓）** | EWS/邮件发送链路、依赖邮件的报表任务 | 所有 `EWS_DEFERRED` / `Email` 失败；**按用户指示本轮不派修复动作** |

## 二、当前问题归属（38 项数据新鲜度滞后/异常）

| 编号 | 问题 | 影响项数 | 主责 Owner | 对应任务 / 证据 | 首个核查动作 |
| --- | --- | --- | --- | --- | --- |
| O-01 | RAN OLIB 日 KPI（2G/3G/FDD/TDD）无 2026-12-28 最新日数据 | 8（`ran_kpi_daily.sqlite3` 4 + `ran_kpi_daily_202606.sqlite3` 4） | 数据指标线 · RAN/KPI Owner | `network_kpi_sync`（12-29 成功）、`ran_ume_daily`（12-29 成功） | 核对上游是否产出 12-28 数据、任务结果是否 `rows=0`；确认后回补或上报上游 |
| O-02 | Main KPI 2G/3G/4G 小区/站点/分组日表无最新日数据 | 9（`db.sqlite3`） | 数据指标线 · RAN/KPI Owner | `main_kpi_sync`（12-29 04:05 成功） | 核对 2G/3G/4G 日表最新日期与上游；确认是否为空跑 |
| O-03 | iPRAN 端口/光功率/拓扑 KPI 表在采样窗口内无数据 | 10（`ipran_ume_kpi.sqlite3`） | 数据指标线 · 传输/IP Owner | `ipran_kpi_sync`（小时级，12-29 15:06 成功） | 逐表核对最新时间戳与 2h 窗口；如只是与巡检时刻重叠，记录基线；如真滞后，查采集与上游 |
| O-04 | MS SLA 小时 KPI 无最新日数据 | 6（`lbr_ms_sla_kpi.sqlite3`） | 数据指标线 · MS SLA Owner | `ms_sla_full`（12-29 05:05 成功）；巡检提示本地回退库只有 2026-08-06 数据 | 核对远程库与回退库；按巡检指引优先重跑 `ms_sla_full` 回补远程（由 Owner 执行） |
| O-05 | 可用率核对宽表 `availability_daily` 停在 2026-12-25 | 1（`avail_recon`） | 数据指标线 · 可用率核对 Owner | `avail_recon_sync`（12-29 06:10 成功） | 核对上游可用率数据与任务结果；确认是否为空跑后回补 |
| O-06 | `progress_full` 停在 2026-12-26 12:26:49 | 1（`progress`） | 数据指标线 · 工单进度 Owner | `progress_sync`（12-29 07:50 成功） | 核对 eFlow 工单进度上游；确认是否为空跑后回补 |
| O-07 | 两个 WhatsApp 规则同步任务被报“24h 无执行记录” | 1（`task_health`） | 平台基础线 · 任务调度/健康巡检 Owner（lead） | `whatsapp_kb_sync_push_rules`、`whatsapp_kb_sync_alarm_rules`，cron `4 0 */3 * *` 每 3 天 00:04，上次成功 12-28 00:05 | **本轮已修**：月末 `*/3` 下两次触发间隔会短暂变 1 天，导致低频豁免失效；已改为“上次执行后的下一次触发尚未到期则不报”，并补回归测试 |
| O-08 | 邮件依赖任务逾期（`liberia_email_1h`、`mailbox_cleanup`） | 2（`task_health`） | 邮件通道 Owner（暂缓） | EWS `server_down` | 按用户指示暂不处理 |

### 2.1 归类说明

- **35 项为真实数据层滞后**：O-01～O-06，共 8+9+10+6+1+1=35 项，分别归属五个数据域 Owner（RAN/KPI、传输/IP、MS SLA、可用率核对、工单进度）；对应任务当前均显示成功，需 Owner 核查“成功但无最新数据”的原因。
- **1 项为巡检误报**：O-07，平台基础线本轮修复。
- **2 项为 EWS 外部依赖**：O-08，按用户指示暂缓。

## 三、任务 warning 归属（20 个，全部暂缓）

`GET /api/tasks` 的 20 个 `warning` 任务（含 `kpi_email`、`email`、`mailbox`、`battery`、`ran_ume`、`packet_loss`、`fw_kpi`、`ume_in` 分类中的邮件相关任务）经抽查均落在 EWS 通道 `EWS_DEFERRED` / `Email` 失败链路上，统一归属 **邮件通道 Owner（暂缓）**，本轮不派修复动作。

> 用户明确说明邮件通道这几天都有问题，先不用管；邮件恢复后由邮件通道 Owner 统一处理，不混入数据域 Owner 的修复范围。

## 四、D3 拓扑流量覆盖缺口的归属

| 缺口 | 归属 | 状态 / 依赖 |
| --- | --- | --- |
| ipran 6 条、metro 6 条、ipcore 12 条边无流量 | 数据指标线 · 传输/IP Owner | 已列清单（见 `data-metrics-ledger-v0.1.md`）；`IPRAN_ALL_PORTS` 的型号白名单不含 M6000-8S-Plus；需 UME 只读核验与负载评估后，再由 Owner 走配置变更与回归 |

## 五、D4 门户指标需求的归属

- 各团队指标需求的**业务口径确认人**（建议角色）：
  - FO：值班/监控负责人；
  - BO：无线优化、传输、核心网各专业负责人；
  - FLM：现场维护/抢修负责人；
  - SMC：服务管理/运营分析负责人；
  - CXO：高管支撑/战略分析负责人。
- **初稿整理**：数据指标线（本文件配套 `data-metrics-departments-v0.1.md`）。
- **门户落地**：门户功能线（产品/前端），在业务口径确认后修改 `initialDashboards.ts` / 团队矩阵并补中英字典。

## 六、本轮 P6 已做 / 未做

| P6 子项 | 本轮动作 | 状态 |
| --- | --- | --- |
| 任务调度 / 任务健康巡检 | 修复 `*/3` 跨月末导致低频任务被误报 silent 的缺陷，并补回归用例 | ✅ 代码修复（本 PR） |
| 数据库管理 / 数据质量 | 35 项数据滞后逐项划归五个数据域 Owner，给出首个核查动作；不改生产库、不触发重跑 | ✅ 归属完成；修复待各 Owner 执行 |
| 自动化采集 | 拓扑流量缺口归口传输/IP Owner；未改采集配置（需 UME 验证） | 🟡 归属完成，修复待 UME 窗口 |
| 系统集成 / 任务排期一致性 | 发现 WhatsApp 规则同步任务描述为“规则收集完成后 5 分钟触发”，但当前 `whatsapp_kb_sync_*` 调度与 `eflow_*_rules_collect` 并不在收集后 5 分钟；列入平台基础线后续确认 | 🟡 已登记，待 Owner 确认后另行修改 |
