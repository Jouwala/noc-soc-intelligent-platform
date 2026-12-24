# 05 architecture.md —— 架构和数据流

> 基准日期：2026-09-22　|　项目根：`D:\01_RPA\liberia-noc_soc-数据看板统一门户`
> 上级总纲：`D:\01_RPA\architecture.md`（全域拓扑与 my_app 内部架构见那里，本文不重复）

## 一、运行时拓扑

```
                      nginx  192.168.100.19:80
                             │
        ┌────────────────────┼────────────────────┐
        │ /myapp/            │ /api/              │ /uniplam/
        ▼                    ▼                    ▼
  my_app 前端          my_app 后端           本门户
  vite :7090           uvicorn :7038          :9267
  base=/myapp/         (FastAPI)              前端 + 门户后端 API
        │                                          │
        └──────── 看板页面 URL = 主机 + rel ────────┘
```

**开发端口 9267**（`npm run dev`）。7038 / 7090 已被 my_app 占用，**不可复用**。

## 二、`/uniplam` 前缀为什么是必须的

这是本项目最容易踩的架构坑，原文在 `src\config.ts` 顶部注释：

```
门户页面挂在 nginx 的 /uniplam/ 子路径下。
前端若请求绝对路径 /api/auth/login，会命中 nginx 的通用 location /api/
  → 打到 my_app 后端 7038
  → 7038 上 GET /api/auth/login 是 SPA 兜底静态页（仅允许 GET）
  → POST 被回成 405 Method Not Allowed
  → 这正是"其他电脑（走 80 端口 nginx）登录失败"的原因
```

修复方式：门户所有 API 请求带应用 base 前缀，即 `/uniplam/api/...`，天然落在 `location /uniplam/`（→ 9267 门户自身服务）里，与 my_app 的 `/api/` 彻底不冲突。

**代码里用 `PORTAL_API` 常量**（`src\config.ts` 导出）：

```ts
export const PORTAL_API = `${(import.meta.env.BASE_URL || '/').replace(/\/+$/, '')}/api`;
```

本地直连 `http://localhost:9267/uniplam/` 同样走这个前缀，行为一致。

## 三、配置优先级与"主机 + rel"模型

### 优先级

```
localStorage 覆盖  >  VITE_* 环境变量  >  src\config.ts 硬编码兜底
```

`src\config.ts` 是**单一真相源**。`EnvConfig` 三个字段：

| 字段 | 含义 |
| --- | --- |
| `finebiHost` | FineBI 决策平台主机 |
| `myappHost` | my_app 主机 |
| `myappApiBase` | my_app API 基址；留空=同源（`/api/...`），跨域时填完整基址 |

### 看板 URL 的组装

```
看板条目只存相对路径 rel  ──►  运行时 = 主机 + rel  ──►  完整 URL
```

这样做的收益：

- 换 IP/域名时**只改主机一处**（或界面上「环境配置」一键切换），全站生效；
- **已持久化到 localStorage 的旧数据也能自动跟随**——因为存的是 `rel` 不是绝对 URL。

这是本项目最重要的设计决策之一，改数据模型时不要退化成存绝对 URL。

## 四、数据流

### 流 1：加载看板目录

```
浏览器 → /uniplam/ → 门户前端 :9267
  ① 读内置初始数据 src\data\initialDashboards.ts
  ② 读门户后端 GET /uniplam/api/portal-default
  ③ 读 localStorage（键 liberia_noc_dashboards_v3）——【优先级最高】
  → 合并后渲染；每张卡 URL = 主机 + rel
```

> **本地优先**是有意为之（用户可自定义并导出），代价是改代码里的初值后用户看不到——需「恢复初始默认看板」或清缓存。

### 流 2：实时任务调度部件

```
TaskSyncWidget ──每 60s──► GET /uniplam/api/tasks
    → （同源部署）nginx → my_app :7038 /api/tasks
    → 成功：渲染任务列表（含 recent_runs 最近运行、耗时、成功与否）
    → 失败：降级为内置静态快照，【不白屏】
```

部件接口模型（`TaskSyncWidget.tsx`）：入参 `ApiTask`（`task_id`/`name_zh`/`name_en`/`category`/`current_cron`/`enabled`/`running`/`recent_runs`），内部归一为 `TaskItem`（`id`/`name`/`category`/`cron`/`enabled`/`running`/`lastSuccess`/`lastElapsed`）。

### 流 3：QC 指标与下钻

```
QC 卡片 ──► 门户后端 /uniplam/api/portal-qc/*
    │
    └─ 点击下钻 → GET /uniplam/api/portal-qc/detail
                     ?metric=<id>&page=<n>&size=50[&q=<搜索>]
                  → { total, rows, columns }
```

**两档刷新节奏**（用**墙上时钟**对齐，不是 interval 累加）：

| 档 | 网格 | 偏移 | 对应后端 |
| --- | --- | --- | --- |
| 全量 | 60 分钟 | +390 秒 | 每小时 `:06:30`，紧跟 `eflow_sync` 跑完 |
| 告警 | 5 分钟 | +30 秒 | `:00:30` / `:05:30` …，紧跟 `eflow_active_alarm` 每 5 分钟的同步 |

**告警卡口径（2026-12-09 按用户要求调整）：** `alarm` 指标 = `realtime_alarm` 未清除且
命中 `eflow_alarm_service.ALARM_CODE_CONDS`，**再排除告警码 4758**
（`backend/routers/portal_qc.py` 的 `ALARM_EXCLUDED_CODES`）。排除落在本面板的
`_ALARM_WHERE` 上，所以**卡片大数字（`/summary`、`?only=alarm`）、下钻明细
（`/detail?metric=alarm`）、新增量趋势、小时快照四处同一口径**，不会出现
「卡片 33 / 点开 29」这种对不上。⚠️ **不要改 `ALARM_CODE_CONDS`** —— 那是
`eflow_active_alarm` 同步任务的白名单，改了会停止写入 `realtime_alarm` 并连带
影响 GIS / Alarm Dashboard。改后实测（2026-12-09）：白名单命中 33 条中含 4758 共 4 条
（`ZTE_TRM_DWDM_ZXONE_9700` 1 + `ZTE_TRM_OTHER_WL_LINK` 3）。

**为什么不用 interval 累加**：interval 从进页面那一刻起算，进页面时若是 `:07`，`:06` 已同步好的数据要再等 59 分钟才上屏。网格以「本地当天 0 点」为原点（而非 epoch），这样 `+05:30` 这类半小时时区也能对齐到本地的 `:06`。

## 五、状态管理

`src\App.tsx` 是**唯一状态中枢**（43KB）——看板数组、分组、鉴权、视图模式、搜索排序、所有弹窗开关、localStorage 持久化都在这里。组件通过 props 接收回调，**没有引入 Redux/Zustand 等状态库**。

新增弹窗必须同时改三处：

1. `App.tsx`：`useState` 开关 + 渲染组件 + 把回调传给 `Navbar`；
2. `Navbar.tsx`：`NavbarProps` 加回调 + 桌面端与移动端两个入口；
3. `i18n.tsx`：`zh` 与 `en` 两份字典加入口文案。

（`DesignGuideModal` 与本项目的 `DocsIndexModal` 都是这个模式，可作模板。）

## 六、请求竞态处理

异步请求用**序号作废**模式，避免过期响应写回界面。以 QC 下钻为例：

```ts
var seq = ++qcDrillSeq;
// ...fetch...
.then(function (data) {
  if (seq !== qcDrillSeq || state.qcDrill.metric !== d.metric) return;  // 过期响应，丢弃
  // ...
});
// 关闭弹窗时：qcDrillSeq++   ← 作废在途请求，避免关掉后又被写回
```

> 看到别的模块也用 `xxxSeq` 变量，是同一套约定。新增异步列表/弹窗时照做。

## 七、构建与部署

- 构建：`npm run build` → `dist/`
- 部署到 nginx 子路径时**必须**在 `vite.config.ts` 设 `base: '/portal/'` 后**重新构建**，否则静态资源 404。
- `vite.config.ts` 还负责把门户后端（`server\`）挂进 dev server。

## 八、鉴权架构

> **2026-09-25 重构**：原单文件 `server\auth.ts`（928 行，越过本项目 500 行红线，
> 混了类型/密码/状态/守卫/路由五类职责）已拆为 `server\auth\` 模块。设计与验收见
> `auth-module-design.md`。**行为零变化**，仅结构改变；同时修掉循环依赖与限流分桶缺陷（见下）。

| 文件 | 职责 |
| --- | --- |
| `server\auth\types.ts` | 类型、常量、纯函数（无 IO、无状态） |
| `server\auth\password.ts` | scrypt 加盐哈希与校验（N=16384,r=8,p=1） |
| `server\auth\store.ts` | `AuthStore`：用户 / 申请 / 会话 / 限流；导出 `getAuthStore` 单例 |
| `server\auth\guard.ts` | **鉴权决策唯一入口** `resolveCaller(req, store)`；含免登录旁路与 `DEV_ADMIN` |
| `server\auth\routes.ts` | HTTP 路由分发 + vite 插件挂载；`clientIp()` 取真实来源 IP |
| `server\auth\index.ts` | 对外出口（保留原 `./server/auth` 导入面） |
| `server\authDb.ts` | 鉴权持久化；**只依赖 `auth/types`**（依赖 `auth/index` 会形成环） |
| `server\authDbBusy.ts` | 「库被占用」与「库已损坏」的判定（纯函数 + `AuthDbBusyError`），见下方「账号库打不开时的红线」 |
| `server\authSwitch.ts` | 鉴权总开关 |
| `src\auth\AuthContext.tsx` | 前端鉴权上下文（`apiFetch` 自动注入 Bearer，401 自动回登录态） |
| `src\components\RequireAuth.tsx` | 前端鉴权门组件（新页面接入用） |
| `src\utils\groups.ts` | 分组 |

### 账号库打不开时的红线（2026-12-13 事故后加）

门户账号存在 `auth-data\portal-auth.db`（SQLite，密码为 scrypt 加盐哈希），**与 PG 无关**；
`authDb.ts` 另有 JSON 兜底后端，但两条红线现在由代码强制：

1. **`SQLITE_BUSY` / `SQLITE_LOCKED` ≠ 损坏。** 打开库时 `PRAGMA busy_timeout` 必须排在
   `PRAGMA journal_mode = WAL` **之前**，撞锁按 `PORTAL_AUTH_OPEN_RETRY_MS`（默认 30s）重试；
   只有拿不到 BUSY 证据的失败才允许走「按损坏处理」的恢复流程。
2. **已有 SQLite 库却打不开时，拒绝回退 JSON、拒绝启动。** 退回 JSON 会读到一份空账号表，
   再播种新 admin —— 症状是**所有人登录 401「用户名或密码错误」**，而库里数据完好；这种
   「看起来像密码错了」的失败必须让它以启动失败的形式暴露出来。

> **事故复盘**：2026-12-13 16:38 机器启动时计划任务与启动脚本各拉起一个实例，后起的那个
> 撞锁 → 被当成损坏 → 改名隔离失败（EBUSY）后**仍然**用 12/07 的备份 copy 覆盖了在用账号库
> → 回退 JSON 播种新 admin → 34 个真实账号全部登不进去；主库与 WAL 里其实一直是完整的。
> 恢复方式：停一个实例、`PRAGMA wal_checkpoint(TRUNCATE)` 折叠 WAL、复验 `integrity_check` 后重启。
> 判定实现见 `server\authDbBusy.ts`，回归测试 `server\authDbBusy.test.ts`（`npm test`）。

### 依赖方向（单向，无环）

```
types ← password ← store ← guard ← routes ← index
                     ↑
                  authDb（只取 types）
```

### 新页面接入鉴权（三种形态）

| 形态 | 接入方式 | 成本 |
| --- | --- | --- |
| 门户内新 React 页 | `<RequireAuth>` 包住 + `useAuth()` 取身份 + `apiFetch(PORTAL_API+...)`；照抄 `src\pages\_TemplatePage.tsx` | 低 |
| `MsPortal\` 静态壳 | 已各自实现（登录/`/me` 探针/用户管理）；再新增壳需照抄 `portal.js` 的验签流程 | 中 |
| 远程系统深链 | 已实现：门户 token → `?t=` → 对方回调门户 `/me` 验签 → 签自己的会话（见 `Task\my_app\backend\services\portal\portal_auth.py`） | 低（复用） |

> **服务端才是强制点。** `allowedGroups` / `allowedCards` 目前只在前端
> `App.tsx` 过滤（显示层），服务端不拒答——见 `auth-module-design.md` 第五节 S4。

### 已知缺陷（已登记，未修）

| # | 缺陷 | 影响 |
| --- | --- | --- |
| S1 | 门户 token 经 URL query（`?t=`）传递 | 进入浏览器历史 / Referer / nginx access log；token 有 12h 滑动续期 |
| S2 | ~~门户会话仅存进程内存~~ **2026-12-09 已修复** | 会话已落到 `portal-auth.db` 的 `sessions` 表（token 只存 sha256，启动加载、12h 滑动续期），门户重启不再掉线；修复前是「重启即全员掉线」 |
| S4 | 看板目录接口未登录可读 | 白名单是显示层规则，非强制边界 |

> **S3（登录限流全站共用 `127.0.0.1` 一个桶，可被单人锁死全站 60 秒）已于 2026-09-25 修复**：
> `server\auth\routes.ts` 的 `clientIp()` 在直连方为本机回环时改读 nginx 下发的
> `X-Real-IP`（`nginx.conf:364`），并保留 socket 地址作为不可信来源的回退，防伪造。

- 鉴权开关状态在 `auth-switch.json`，操作入口 `auth_switch.bat` / `auth_switch.py`，说明见 `D:\01_RPA\AUTH_SWITCH.md`。
- **`auth-data\` 含加盐密码哈希，已在 `.gitignore`，严禁入库。**

## 九、决策记录（事实上的 ADR）

> 本仓库没有独立 ADR 目录，重大决策按工作区总纲原则 8 记在这里，带日期与出处。

### 2026-09-26：`/v1/olbrportal/` 恢复「编辑分组」能力（编辑对象 = 六个入口卡）

**背景。** OLR 门户有两份手写静态壳：`olbrportal/`（原版）与 `v1/olbrportal/`（改版）。
`v1` 早前为了瘦身，删掉了 L1 分组面板 `#views`（依据是"上面六个 `#views6` 入口卡已经覆盖了
CXO/SP/MS/FLM/FO/BO"）。问题在于**编辑入口是挂在这些卡片容器上的**：
`onEditClick` 只委托在 `#views` 与 `#l0` 上，容器一删，两处委托都失去落点
（`$('#views')` 返回 `null`，绑定时会直接抛错），于是作者顺手把编辑也一并关掉 ——
`setEditing()` 里写成 `state.editing = false`（**忽略了自己的 `on` 参数**）、
`syncEditBtn()` 里写成 `b.hidden = true`。结果顶栏按钮点开只剩一条横幅，底下没有可编辑对象。

**决策（含一次返工）。** 第一版按"完整还原"把 `#views` 面板整块搬了回来，
含 `renderViews()`/`viewsShell()` 与一份宽屏分栏 CSS。**这一版被否掉并已删除**：
用户要的不是第二个页签面板，而是**让页面上已有的六张入口卡本身可编辑**，
并明确要求"不要增加 `#views6` 之外的卡片"。删掉 `#views` 也对 —— 六个入口卡已经覆盖了
同样的六个分组，再铺一层页签是同一批内容的第二份入口。

最终做法：**编辑对象 = `#views6` 六列里的行条目**（`renderViews6()` 内），
只读态保持纯链接，编辑态把行升级成 `a.card.is-ed` 并补按钮。
`#views` 面板、`renderViews()`、`viewsShell()`、`#l0` 一律**不恢复**。

**为什么是"挂载"而不是"重写"。** 编辑机制在 `v1` 里几乎逐字节存活：
`putCatalog`/`commit`/`rollback` 共 70 行完全相同；九个 `sub*` 辅助函数与五个卡片函数
除 `OTHER` → `DATA.OTHER` 一个词外完全一致；**`bindEdit()` 整块（拖拽三件套 + 编辑开关 +
Esc + 点外关闭）也一直都在**——它只是选不到对象：`cardOf()` 找的是 `a.card.is-ed`，
而 `#views6` 当时渲染的是裸 `a.v6-row`。所以本次改动量很小：

| 位置 | 改动 |
| --- | --- |
| `renderViews6()` | 编辑态渲染 `a.card.v6-row.is-ed` + `draggable` + `data-gid/data-no`，补 `edBtns()` 与列头工具；只读态分支原样保留 |
| `setEditing()` | 一行还原：`state.editing = !!on && !!state.catalogEditable` |
| `syncEditBtn()` | 一行还原：`b.hidden = !state.catalogEditable` |
| `bind()` | `#views6` 的 click 委托改为「先判 `v6-toggle`，其余交给 `onEditClick`」 |
| `addGroup()` | 不再写 `state.viewTab`（那是 L1 面板的选中态，本页没有面板） |
| `olbr.css` | 新增 `.v6-row.is-ed` 一组（竖排 + 释放 ellipsis）与列头折行；`.v6-list` 下的拖拽落点高亮 |

**三处与 `olbrportal/` 的有意分歧**（每处都写进了代码注释）：

1. **六列是固定名单**（`V6_GROUPS`），不是"目录里所有分组"。新建分组仍会写进共享目录
   （`/olbrportal/` 与 `MsPortal` 看得到），但本页**不会**长出新的一列 ——
   这正是用户"不要增加 `#views6` 之外的卡片"的要求。`grp-add` 按钮因此只出现在最后一列。
2. **本页没有子分组条**，所以 `bindEdit()` 里 `data-drop-sub` 那两支（拖到子分组归类）
   在本页恒不触发（`subOf()` 找不到 `.subv[data-drop-sub]`）；跨列拖拽也**不支持**，
   改归属走卡片的「分组」浮层。行内拖拽只在同列内排序。
3. **列头补了一颗「重置顺序」**（`data-act="rst-order"`）。原版这颗按钮挂在 L1 面板的
   `panelHead` 上，本页没有面板 —— 不补的话一旦拖过顺序就再也回不去默认排序。
   口径与原版一致：写 `order[gid] = []`（显式空数组，不是删键），且只在该列真有自定义顺序时出现。

**验证。** `npm run lint:shells`、`npm run lint`、`npm run check:clean` 全通过；
`TMP\_verify_v1_editgrp2.cjs` 35 项断言全绿（只读态不动 / 编辑态 41 行全部可编辑 /
看板改名 / 改归属 / 拖拽排序 / 重置顺序 / 分组改名并回显到列标题 / 新建分组不多列 / 退出编辑，
每步都做「改 → API 读回 → 复原」，末尾与跑前快照逐字段对账并自动回写）；
`TMP\_probe_v1_editgeom2.cjs` 12 项全绿（92 颗按钮零尺寸 0、被裁剪 0、两颗按钮不重叠、
标题省略仍在、只读态仍是单行 flex）。

**一次值得记录的排查。** 探针曾报"分组改名保存成功，但列标题不变"。
真因不是前端没重绘（`commit()` 里 `renderCatalog()` → `renderViews6()` 一直在跑），
而是**中英文是两个独立字段**（`groups[].zh` / `.en`），而当时页面处于英文模式，
只改了 `zh`，`gName()` 读的却是 `en` —— 页面行为完全正确，是探针只写了一个字段。
教训：分组名/看板名的「改名」验证必须把 `zh` 与 `en` 一起写、一起还原。

**已知遗留（未修，登记在案）**：

- **PUT 是整份替换**，`items`/`subGroups`/`order`/`groups`/`tabLabels` 必须每次都整体回传，
  漏一个键就会被后端 `_normalize_catalog` 抹掉。探针里已把这条列为回归项。
- **无 ETag / 无版本号，后写覆盖先写**。两人同时编辑时后者静默赢，
  前端只有 `state.saving` 挡并发自提交，挡不住跨用户。要真正解决需给目录加版本号与冲突提示。
- **删分组/删子分组/删看板走原生 `confirm()`**，无头验证时必须先桩掉，否则阻塞渲染进程。
- **本页删不了分组。** `delGroup()` 的入口挂在 L1 面板的 `panelHead` 上，本页没有面板，
  所以 `#views6` 只提供「改名 / 新建 / 重置顺序」。要删分组请走 `/olbrportal/` 或 `MsPortal`。
- **跨列拖拽不支持**（见上面分歧 2），改归属要用卡片的「分组」浮层。

### 2026-09-26（续）：`/v1/olbrportal/` 增加「删除看板」与「新增看板」

**背景。** 上一条做完后，`#views6` 的行条目只能改名 / 改归属 / 拖排序 ——
**动不了条目本身**：既不能把某个看板从目录里去掉，也不能往某一列加一张新的。
用户在实测中直接点了这两个需求（"MS View 里面可以删除 NUR dashboard"、
"新增一个 dashboard 到 MS VIEW 卡片"），并确认了语义与新增方式：

| 决定 | 选定口径 |
| --- | --- |
| 删除 | **两颗按钮都要**：「移出本列」（可逆）+「删除看板」（不可逆，二次确认） |
| 新增 | **先选一个现有看板当模板再改**（只填名字与链接，其余字段继承） |

**为什么必须给两颗删除按钮。** 本项目**没有「不属于任何分组」的看板**这种状态 ——
空 `groups` 的条目在页签视图里是看不见的（`delGroup()` 里那段"无家可归"保护讲的就是这个）。
而 `NUR Dashboard`(no=1) 恰好只属于 `["MS View"]` 一个分组，无脑"移出本列"等于把它弄丢。
所以「移出本列」在**只剩一个分组时直接拒绝**，并指路到真正能删它的那颗按钮。

**新增为什么不直接开表单。** 一条看板有 20 个字段，从零填没人愿意填。
改成两步：先选模板（55 条要能搜，`#grpPop` 复用为选模板浮层），再填名字与链接。
模板继承 `icon`/`platform`/`descZh`/`descEn`/`owner`/`dept`/`tags`/`status`/`freq`，
但**链接刻意留空、名字加"副本"后缀** —— 照抄链接会造出一张指向同一页面的重复看板，
这正是最该避免的误操作。

**实现要点（都在代码注释里复述过）**：

| 位置 | 改动 |
| --- | --- |
| `dropItemFromGroup()` | 新增。摘一个分组归属 + `withSubOf(c, gid, '')` 清子分组映射；只剩一组时拒绝 |
| `deleteItem()` | 新增。二次确认（`confirm` 写清看板名 + "所有人可见、无法撤销"）；**顺手把该 no 从所有 `order[gid]` 摘掉**，否则留下悬挂编号 |
| `addItemFromTemplate()` | 新增。`no = max(no)+1`（**不回收旧编号**）；`groups=[本列]`；`clicks=0`；删掉模板的 `subOf`/`boSub`/`qc`/`custom` |
| `edBtns()` | 行尾补 `item-drop` 与 `item-del` 两颗（仅在有 gid 时） |
| `renderViews6()` 列头 | 补 `item-add`（**每列一颗**，与只出现一次的 `grp-add` 不同） |
| `openTplPick()` / `paintTplPick()` / `bindTplPick()` | 新增。选模板两步流 |
| `FORMS.itemadd` | 新增 kind，字段 `itemZh`/`itemEn`/`itemUrl`（**不叫 zh/en**，否则 `submitForm` 分不清该走 `renameItem` 还是新增） |
| `olbr.css` | `.ct--del`（危险色，**必须排在 `.ct:hover` 之后**，同权重后者胜）、`.gp-search`/`.gp-tpl`（**含 `min-width: 0`，见坑 5**）、`.gf-back`/`.gf-note` |

**五个只有踩过才知道的坑**：

1. **`#editBtn` 是开关不是"进入"按钮。** `?edit=1` 深链已经把页面开进编辑态，
   探针里再点一下就把它**关掉**了 —— 后续所有 `[data-act="item-del"]` 查到 0 颗，
   表现成"删除没反应"。产品没问题，是探针点了反向。（`_verify_v1_itemadddel.cjs` 里已注释）
2. **`state.tplPick` 会被 `openForm()` 里的 `closeGrp()` 清掉**，而 `closeGrp()`
   现在同时清 `grpFor` 与 `tplPick`。目标列必须在选模板那一步就存进 **`state.addGid`**，
   到 `submitForm` 再读 `tplPick.gid` 只会拿到 `null`，新看板会**静默落到第一列**。
3. **URL 必须过 `^https?://` 白名单。** 这个 `url` 直接进 `<a href>`，
   而目录是所有门户共用的 —— 放行 `javascript:`/`data:` 等于给自己开一个 XSS 口子。
4. **`order` 里的悬挂编号。** 删掉条目却不摘 `order[gid]` 里的 `no`，
   会留下一个指向不存在看板的编号。
5. **grid/flex 子项必须补 `min-width: 0`。** `.gp-list` 是 grid，
   `.gp-tpl` 作为子项默认 `min-width: auto`，会被**最长模板名的最小内容宽度**撑开 ——
   实测那一行量出 439px 塞在 298px 的列表里横向溢出，而 `width: 100%` 完全管不住。
   更阴的是**浮层自身 `scrollWidth === clientWidth`**，页面上不报任何错，
   只有逐个子项量宽度才看得出来。所以验收探针里专门加了一条 B2 尺寸断言。

**验证。** `TMP\_verify_v1_itemadddel.cjs` **37 项断言全绿**（A1 按钮齐全且只读态没有 /
A2 唯一分组被拒 / A3 多分组移出并复原 / A4 删除真落盘且二次确认写清看板名与不可撤销 /
A5 `order` 悬挂编号被摘 / B1 每列一颗新增 / B2 选模板+搜索过滤 55→2 **+ 模板行不横向溢出** /
B3 预填副本名、链接留空、标注模板来源 / B4 新 no 唯一、只属本列、clicks=0、图标继承、不照抄 `subOf`/`qc` /
B5 `javascript:` 被拒 / B6 换模板带回已填值），
末尾与跑前快照逐字段对账并自动回写。
回归：`_verify_v1_editgrp2.cjs` 36/36、`_probe_v1_editgeom2.cjs` 12/12、`_probe_v1_dragvis.cjs` 9/9。
另实测四档视口（1700/1440/1280/1024）选模板浮层都不横向溢出、不出屏。

**回归中修掉的两处探针陈旧断言**（都不是产品故障，值得记下来）：

- `_probe_v1_editgeom2.cjs` 报 `offscreen: 126` —— 那是**纵向折页**（41 行本来就超出视口），
  有意义的判据是 `clipped === 0`，仍为 0。另实测三档视口（1680/1440/1280）按钮都放得下，
  富余 239–389px，四颗按钮不会挤出列宽。
- `_verify_v1_editgrp2.cjs` 的"入口卡列标题跟着变"失败 —— 真因是**列标题结构变了**：
  做成可点链接后名字落在 `.v6-t-top > span`，不再是 `.v6-t` 的直接文本节点，
  取 `firstChild.nodeValue` 会把 `<small>` 说明连起来
  （"BO View·测Back Office Expert Support"）。改成取那颗 span 后 36/36。
  页面渲染一直是对的。

### 2026-09-26（再续）：`/v1/olbrportal/` 可编辑「看板链接」

**背景。** 上面两轮做完后，条目能改名 / 改归属 / 拖排序 / 增删，**唯独链接改不了** ——
想换一张看板点开去哪个页面，只能手改服务端 `portal_catalog.json`。
用户实测时直接提出：把 `viewer.html?no=13&gid=FLM%20View` 换成打开 `/myapp/?page=v1_ttwo`。

**先澄清一层间接（这正是需求看起来别扭的原因）。** 卡片点下去地址栏显示
`/MsPortal/viewer.html?no=13&gid=FLM%20View`，但那是**查看器**地址，不是看板的真实地址 ——
`vlink()` 在 `olbr.js:273` 把所有卡片的 href 都硬编码成这个形式，**它根本不读 `it.url`**。
真实地址由查看器按 `no` 查共享目录、读 `item.url` 后塞进 iframe：

```
卡片 → /MsPortal/viewer.html?no=13  →  viewer.js 按 no 查目录  →  item.url  →  iframe.src
```

所以「替换看板链接」= **改目录里那条的 `url`**。这一层间接是有意保留的：
查看器还负责鉴权、主题同步（写 `localStorage['myapp-theme']`）与点击计数，绕开它会丢功能。

**决策。** 把 `url` 并入已有的「改名字」表单，按钮文案从「改名字」改为「编辑」——
而不是新加第五颗行内按钮。理由：一个看板的"名字 + 链接"本就属于同一件事，
行内按钮已经从 2 颗长到 4 颗，再长一颗的边际价值低于新增的视觉噪声。

| 位置 | 改动 |
| --- | --- |
| `FORMS.title` | 字段 `['zh','en']` → `['zh','en','itemUrl']` |
| `openForm` 的 `title` 分支 | 预填 `itemUrl: it.url`（**不是空框**——改链接通常只动其中一段，空框容易被整串覆盖掉带 token 的查询串） |
| `submitForm` | `renameItem(id, v.zh, v.en, vi.itemUrl)` |
| `renameItem` | 加 `url` 参数：非空 + `http(s)` 校验，写 `c.url` |
| `isHttpUrl()` | **新抽出的单一判定**，新增与改名共用（原先正则内联在 `addItemFromTemplate` 里，两处复制必然分叉） |
| `edit.title` | 「改名字 / Rename」→「编辑 / Edit」；`edit.titleTip`、`edit.titleOk` 同步改口径 |

**字段名为什么复用 `itemUrl` 而不另起 `url`：** `submitForm` 已经在收集 `vi.itemUrl`，
i18n 的 `edit.f.itemUrl` / `edit.fph.itemUrl` 也已存在 —— 复用省掉一套重复定义，
语义上"这个条目的链接"在新增与编辑两处本就同一件事。

**两个容易搞反的实施细节**：

1. **校验不留后门。** 一律要求非空且 `http(s)`，不写「只有链接变了才校验」那种判断 ——
   实测目录 54 条全部是 `http(s)`，放宽只会让非法值有路可走。
   这层校验是**安全边界**：`url` 会进 iframe 的 `src` 与「新标签打开」的 `<a href>`。
2. **查看器会丢掉主机名。** `viewer.js` 的 `embedSrc()` 是
   `location.origin + u.pathname + (u.search || '')` —— 只保留路径与查询串。
   所以对内嵌的 my_app 卡片，写 `localhost` 还是 `192.168.100.20` 都能打开
   （谁访问用谁的主机）；主机名只在「新标签打开」那颗按钮上才起作用。
   这一点值得写进文档：否则很容易得出"必须写某个固定 IP"的错误结论。
3. **`url` 必须整串原样写回，尤其是 `&t=`。** 目录 54 条里有 21 条的 url 带
   `&t=<门户token>`，那是 myapp 的**免登录凭据**（`api.ts:457` 的 `readPortalToken()`：
   `?t=` → 同源 `localStorage['liberia_noc_auth_v1']` → 探测）。
   表单是**整串覆盖** url 的（prefill `it.url` → 提交原样写回），
   所以一旦哪天在预填或提交环节顺手 trim/重建查询串，就会**静默**抹掉一批看板的免登录能力，
   而且页面上完全看不出来。为此在探针里加了 D 组专门盯这条（只改名字 → 链接逐字节不变）。

### 一次"本机测试骗了自己"的教训（鉴权：回环放行 vs 局域网 401）

回答用户「改链接时那串 `t=` 能不能不填」时，我第一版结论是**错的**，值得完整记下。

当时我在**服务器本机**用 `http://localhost/myapp/?page=gis`（去掉 `t=`）跑了一个全新
Chrome profile —— 无 Cookie、无 localStorage，等价于"从没登录过门户的人"。结果是：
页面渲染出真实数据（827 个站点、实时时间戳），**401 响应数 0**。
于是得出结论"token 可以不填"。

**但 `/api/auth/mode` 明明返回 `authEnabled: true` / `mode: "enforced"`** —— 这两件事对不上，
于是继续查，真相是：

| 请求 `/api/auth/me` 的来源 | 结果 |
| --- | --- |
| `127.0.0.1:7038` | `200 {"user":{"username":"local","role":"admin"}}` |
| `localhost` | `200` 同上 |
| `192.168.100.20` | **`401`** |
| `192.168.100.19` | **`401`** |

**后端对回环来源自动信任成 `local` 管理员。** 我在服务器本机上测，等于自己给自己开后门；
真实用户从自己电脑访问门户，来源是局域网，走的是 401 那条路。

改用局域网地址重测（`TMP\_diag_myapp_lan_token.cjs`），两种深链都落到登录门：

- 带 `t=`：`/api/auth/portal-login` → 401，同样 `Sign in required`
- 不带 `t=`：`/api/auth/me` → 401 `未登录：请通过统一门户登录`

**正确结论**：
`t=` 是"没登录过门户的浏览器"**唯一**的免登录入口，**不该建议用户删**；
但**用户也不需要输入它** —— 编辑表单预填的就是当前整串，只改 `page=` 那段即可。
（另外那时目录里现存的 token **已经失效**了，所以带它也是 401；真正让人能用的是
同源 `localStorage` 回落 —— 这一点让"带不带 token 都打得开"在**已登录门户的人**身上同样成立，
正好是这个坑最迷惑人的地方。）

> 教训升格：**凡是要验证"鉴权 / 免登录 / 权限"的行为，绝不能用 `localhost` 或 `127.0.0.1`。**
> 本仓库至少有 myapp 后端与门户目录 API（`is_privileged()` 同样认回环）两处对回环放行。
> 本机验证只会得到一个偏乐观的假结论。先跑 `TMP\_diag_myapp_auth.cjs` 确认来源差异。

**验证。** `TMP\_verify_v1_itemadddel.cjs` 扩到 **50 项断言全绿**，新增的 C / D 两组：
C1 表单三字段 / 链接预填当前值 / `maxlength=512` / 按钮已改叫 Edit；
C2 改链接落盘且**同表单里名字未被改坏**；C3 `javascript:` 被拒；C4 空链接被拒；
**D1–D4 带 token 的链接写入后原样预填、只改名字后逐字节不变**（守住上面第 3 条）。
回归：`_verify_v1_editgrp2.cjs` 36/36、`_probe_v1_editgeom2.cjs` 12/12、`_probe_v1_dragvis.cjs` 9/9。

**一次由共享数据引出的探针整改（这次真正学到的教训）。** 跑验收时探针整片失败，
报 `no=1` 的 `titleZh` 是 `undefined` —— 一查，**NUR Dashboard(no=1) 已被人在页面上真的删掉了**
（证据：`order['MS View']` 从 `[65,71,70,4,1,5,64,68]` 变成 `[65,71,70,4,5,64,68]`，
编号 `1` 被**干净摘除**、没有留悬挂编号，正是 `deleteItem()` 的行为；
同一时段 `order` 还多出一个 `SP View: [53,54,34]`，说明有人在页面上拖过顺序）。
**产品没有任何问题，是探针把 `no=1` 写死当靶子了。**

于是把三处写死的 fixture 全改成动态取：A2 的"只属于一个分组"的靶子、
选模板浮层的模板（连同名字一起读出来再断言预填）、
以及 B4 断言"图标继承模板"时改为先读模板的 icon 再比对，
而不是断言一个写死的 `'dashboard'`（模板一换那条就变成假绿）。
另把"模板行不横向溢出"的尺寸断言**移到搜索过滤之前**——
撑破布局的正是名字最长的那几条，放在过滤后只剩 1 行，等于没测。

> 教训升格：**共享目录上的探针，任何依赖具体编号或具体名称的断言都会过期。**
> 上一轮已经因为写死 `no=11` 记过一次，这轮又因为写死 `no=1` 复发 ——
> 凡是"取一条满足某条件的条目"都要现查（`find` 谓词），并且断言要绑定**读出来的那个值**。


## 九之二、2026-09-30 直接改目录文件「新增一张 MS View 卡」（BP Cells Report）

**背景。** my_app 新增了 BP 报告页（`?page=bp_report`，页面名 **BP Cells Report**），
要求挂进门户 **MS View**。上节讲的是**在页面上**用「选模板 → 填名字/链接」新增；
本次是**直接改目录文件**（脚本方式），因为同一次改动还要同时更新四处真源、
且要写较长的中英文描述（表单里填不进去）。

**四处真源，与 `scripts/migrate_finebi_to_myapp.py` 头部列的前四处一致：**

| # | 文件 | 角色 |
| --- | --- | --- |
| 1 | `Task\my_app\backend\data\portal_catalog.json` | **线上真源**（`GET /api/portal-catalog` 实时读盘） |
| 2 | `MsPortal\assets\data.js` | MsPortal 内置兜底 |
| 3 | `portal-default.json` | uniplam 服务端全局目录 |
| 4 | `src\data\initialDashboards.ts` | uniplam 内置兜底 |

**为什么改 1 就等于改线上、不需要重启门户：** `v1\olbrportal\assets\olbr.js:7` 写明
`GET/PUT /api/portal-catalog → 服务端全局目录（有则覆盖内置，无则用内置）`；
实测该端点与磁盘 `portal_catalog.json` **逐字段一致**（58 条 vs 58 条，无单边差异），
`PUT` 走的是同一份文件的整体替换。所以落盘即生效，刷新即见。

**三条必须遵守的既有约定：**

1. **`no` 取 `max(no)+1`，不回收旧编号** —— 同 `addItemFromTemplate()`（见上节实现要点表）。
   `no` 是卡片锚点与 localStorage 分组归属键，复用会串卡。本次新卡为 **`no=79`**。
2. **url 不带 `&t=` 令牌** —— `migrate_finebi_to_myapp.py:89-90` 的原话：
   「不带 &t= 令牌（viewer.js 用门户 token 换会话 Cookie）」。
   目录里 `no=70/71/76` 那几条带着令牌是历史遗留（令牌会过期，且写进版本库违反
   `AGENTS.md` 四.2 的「绝不写敏感值」）。新条目一律不带。
3. **`order[gid]` 与 `groups` 要同时维护** —— `deleteItem()` 会顺手把该 no 从所有
   `order[gid]` 摘掉（见上节），新增同理要 append，否则卡片有归属却不进分组显示顺序。

**⚠️ 四个文件里 `initialDashboards.ts` 的 schema 与其他三处完全不同，不能照抄字段名。**
它是 `DashboardItem`（`src\types\dashboard.ts:35`）：用
`title` / `description` / `category`（**中文分组规范名**，本次用 `MS 运维管理`，
与 `portal-default.json` 的 `groupLabels` 口径一致，而**不是** `MS View`）/
`iconName` / `updateFrequency` / `department` / `themeColor` / `isFavorite` / `isPinned` /
`clickCount`，没有 `no` / `groups` / `titleZh` / `titleEn` / `icon`。
照抄 catalog 的字段名会直接 `tsc` 报错。

**icon 键两个体系也不通用：** 线上目录用 `olbr-data.js:831` 的 `PH` 表键
（本次 `chart-line`，该键确实在表中；写错会**静默退回方块图标**、不报错），
`initialDashboards.ts` 用 `AVAILABLE_ICONS` 里的组件名（本次 `AlertTriangle`）。

**验证（本次实测）：**
- `GET /api/portal-catalog` 返回 59 条、含 `no=79 BP Cells Report`、`groups=["MS View"]`，
  `order['MS View']` 末尾为 79；
- `MsPortal\assets\data.js` 用 `node` 造 `window` 后 `eval` 解析通过，
  且 `stats` 的 `total/online/beta/myapp/finebi/external/groups` **逐项按实际条目重算后一致**
  （`total` 55→56、`online` 53→54、`myapp` 51→52）——
  该 `stats` 是文件自述，不消费但仍要准；
- `portal-default.json` 用 `JSON.parse` 通过，新条目 `platform=custom` + `rel='/myapp/?page=bp_report'`
  （`rel` 必须一起给：运行时 `resolveUrl()` 优先用 `rel` 拼地址）；
- 门户 `npm run lint`（`tsc --noEmit`）全绿。

**⚠️ 并发写风险（本次真的遇到了）。** 改完几分钟后复查，发现目录里多了一条
`no=80 Speedtest 基准报告`、且 `no=5/64/68` 已从 MS View 移走 —— **有人同时在页面上编辑目录**。
本次因为只做「append 一条 + append 一个 order 编号」而未受影响，磁盘与线上始终逐字段一致
（59 vs 59）。这与上节结尾那条教训同源：

> **共享目录上不存在"我先读一遍、待会儿再整体写回"的安全操作。**
> 能 append 就不要整体重写；非重写不可时，写完必须立刻复查线上与磁盘是否仍然一致
> （本次的复查命令：比对 `GET /api/portal-catalog` 与磁盘文件的 `items` 编号集合，
> 两边都应为空集）。

一次性脚本落在 `Task\my_app\TMP\_add_bp_card.py`（幂等：已存在同 url 则跳过对应文件）。


## 九之三、2026-09-30 `Network Benchmark View` 一行装两个数据源（3 张 Ookla + 3 张 Meta）

**背景。** `Network Benchmark View` 行是 2026-10-01 加的，当时只有 3 张卡（下载 / 上传 / 时延），
数据来自 `/api/bm-speedtest/overview`（my_app `?page=bm_speedtest` 竞对分析）。
`.qc-grid` 是 `repeat(6, minmax(0,1fr))`，3 张卡只占半行、右侧留空。
用户要求「参考 my_app `?page=bm_meta` 的数据，在同一行再补 3 张卡」，
信息面覆盖 Orange·Speed / MTN·Speed / 综合评分与胜场 / 区间范围(Orange) / 区间范围(MTN) / BP。

**决策一：6 张卡挤一行，而不是另起一行。**
另一行会让「橙色 vs MTN」这个对比语义被拆成上下两段、还要再写一个重复的标题；
补齐到 6 张后，一个 `.qc-grid` 正好排满一行，两组卡同宽同高（实测 1680/1400px 下
6 张卡高度逐张相等 = 168.4px，卡头同一 y、页脚底边同一 y）。

**决策二：按「一个指标一张卡、卡里并排两家」分组，不按「一家一张卡」。**
沿用原 3 张 Ookla 卡的分组逻辑：同一指标的对比必须在同一张卡内完成，
否则用户要在两张卡之间来回看。BP 是**网络侧 KPI、不属于任何一家**
（`bm_meta_caliber` 把 9 个指标分成 `BRAND_METRICS` 与 `NETWORK_METRICS`），
所以它单独一张、卡内没有品牌行、**不挂领先方徽章** —— 塞进任何一边都是口径错误。

**决策三：两组卡共用同一个窗口对象（最近 30 天），但文案与来源标识各写各的。**
- 窗口：`loadKpi` 里 `recentWindow(30)` 只算一次，两路请求**共用返回的同一个对象**。
  各算一次会在跨午夜或先后差一秒时得到差一天的窗口，而它们印在同一个标题底下、
  页脚还各自写着「统计窗口 30 天」——差一天就是两个窗口，读者无法判断哪张卡能跟哪张卡比。
- 文案：**不复用 `kpi.bf.*`**。那套第一句就是「Speedtest by Ookla」，
  套到 Meta 卡上就是假话。新增 `kpi.mm.*`（zh/en 双字典），卡名照抄 my_app 的 `bmm.*`
  （同一件事在两个门户不能有两个名字）。
- 行标题 tooltip 换用新增的 `kpi.bf.subBoth`：`kpi.bf.sub` 只说得清左 3 张，
  挂在整行标题上会让人以为 6 张都是 Ookla 的数。

**⚠️ 两个数据源的数不可直接比。** 一份是 Ookla Speedtest 测试库（`bm_speedtest`），
一份是 Excel 导入的**静态快照**（`meta_data` 表）。实测差异：
- 窗口内 Ookla 有 1,047 次测试，Meta 只有 23 天有数据（`data_max_date=2026-09-23`，
  而窗口取「最近 30 天」到 2026-10-01）—— 所以 Meta 卡的页脚第二格专门写「覆盖 23 天」，
  不写清楚读者会以为大数字覆盖了 30 天；
- 同一窗口下 Meta 的 Orange 速率 14.1 Mbps、MTN 14.3 Mbps（**MTN 略高**），
  而 Ookla 那组下载速率 Orange 93.0 / MTN 72.7 Mbps（**Orange 大幅领先**）。
  两组结论方向相反，正因为样本与测量方式不同 —— 这也是行标题 tooltip 必须点明
  「数字不可直接对比」的原因。

**两个易读错的点，都进了 tooltip（不靠用户自己悟）：**
1. **综合评分是相对分**（更强的一方恒为 100，另一方按比值折算），不是绝对分；
2. **「区间」是逐日值的 min~max**，与大数字（区间均值）不是同一个统计量，两者不必相等。
   另外「领先 x / y 天」的分母是 `paired_days`（两家都有数据的天数），
   两家的 x 相加**可能小于 y**，差额是打平的天数（实测该窗口 `ties=1`、
   两家各领先 11 天、y=22，卡面看着像"两家平分"）—— 平局天数在卡级与行级
   tooltip 里都单独说了一句（my_app 那边是把平局单列一行的，这张卡没有那个位置）。

**实现要点（`v1/olbrportal/assets/`，本次只改 v1 一份）：**
- `olbr-data.js`：新增 `KPI_META` 规格表（`key/kind/name/unit/digits/page`）与 `kpi.mm.*` 双语文案；
  `SPEED_BRANDS` 改名为 `BENCH_BRANDS`（两组卡共用同一对品牌与顺序）；
- `olbr.js`：`state.kpi.meta` 独立存（与 `speed` 分开，任一路失败不擦掉另一组）；
  `loadKpi` 的并行计数 `left` 从 3 改到 **4**（漏改会永远停在骨架屏且不报错）；
  `speedWindow`/`speedDays` 改名 `recentWindow`/`windowDays`（两组共用）；
  新增 `metaCardHtml()`；
- `olbr.css`：新增页脚第三格的两套来源标识样式（见下条）；
- Meta 卡带 `has-foot`：BP 卡只有一行，靠它把页脚沉到卡底，与同排 5 张卡页脚落在同一条基线
  （Ookla 卡内容天然更高，不靠这个类）。

**页脚第三格：按数据源分两种标识（2026-09-30 第二轮，用户要求）。**
用户给了 Meta/Facebook 的参考图，并指出 BP 其实不属于 Meta 报告那组指标。于是：
- **速率 / 综合评分**两张卡 → 放 **Meta 标识**（`META_LOGO`，内联 SVG）；
- **BP** 卡 → 纯文字徽章「**网络侧 KPI**」（`kpi.mm.srcNet`）。
  沿用 my_app 对同一组 7 个指标的既有叫法（`bmm.sec.network`），
  两个门户对同一组指标只有一个名字 —— 用户在 Radio 与「网络侧 KPI」之间选了这个。
  ⚠️ **绝不能用 Ookla 或 Meta 的标识去标一份不属于它们的数据**，那既是对商标的错误使用，
  也会让用户把不同的数当成同一个来源。
- 来源 tooltip 也随之分成两句（`kpi.mm.tipSrc` / `kpi.mm.tipSrcNet`）：
  否则会出现「徽章写网络侧 KPI、悬停说 Meta 报告」的自相矛盾。
- ⚠️ 一个**口径事实**：BP 与速率其实在**同一张 `meta_data` 表、同一个 `/api/bm-meta/overview`**
  接口里（门户只能从这里取到它）。所以「网络侧 KPI」标的是**指标分组/来源系统**
  （Radio 侧 FDD 计数器），不是"门户换了另一个接口取数"—— 这句话写进了 tooltip。

**Meta 标识为什么是内联 SVG、而不是把参考图裁一张 PNG**（与 `OOKLA_LOGO` 完全同一条理由）：
根 `.gitignore` 忽略 `*.png`，新加的图不会被跟踪、换台机器拉下来就丢；
且参考图把浅色底烤进了像素，深色主题下会是一块白斑。
圆标路径取自 **Simple Icons（CC0）的 `facebook.svg`**（24×24 原样内联 + `scale(1.375)`
放大到参考图实测的 33px），路径把 f **挖空**，所以下面垫了一个白圆 ——
不垫的话 f 会露出卡片底色，深色主题下 f 直接变成深色。圆盘用 Meta 品牌蓝 `#0866FF` 固定值
（商标的组成部分，不跟主题走），字标 `Meta` 走 `currentColor`（主题墨色）。
⚠️ 这不是 Meta 官方矢量资产，与 Ookla 那段同一口径：**对外分发/商用前应换成官方 SVG**，
替换 `d` 的值即可，两个文件都不用动。
字号 18.6 是「大写高 = 参考图实测 13」反推的，`textLength=45` 锁成本机实测自然宽，
换字体时只调字距、不拉伸字形，整块外框比例不变。

**顺带改掉的一个窄屏缺陷。** `Meta` 组「综合评分与胜场」的英文名照抄 my_app 的
`bmm.card.scores = "Composite score and wins"`，在 420px 视口下（可用宽 147px）实测 159px，
而 `.bf-hd b` 当时是 `white-space: nowrap` → 只能显示成 `Composite score and …`。
这块 CSS 上面本来就立过口径：「窄屏多占一行高度是可接受的代价，而"卡名显示不全"不是」，
所以把它改成 `white-space: normal`（按需折行，`text-overflow: ellipsis` 随之删掉，
`overflow: hidden` 留作兜底）。实测折出来的那一行落在同排最高的 Ookla 卡
（420px 下 219.5px）之内，**栅格行高不变**，六张卡的顶/底基线仍齐。

**验证（本次实测）：** `npm run lint:shells` / `npm run lint` / `npm run build` 全绿；
Playwright 实测 **7 个视口 × 中英两种语言 = 14 种组合**，均为 6 张卡、
`scrollWidth > clientWidth` 的溢出元素 **0 个**、页面无 `kpi.mm.*` 键名泄漏；
1680/1400px 下 6 张卡高度逐张相等（168.4px）、顶/底基线同一；
两块标识同高（Ookla 106×27.4px、Meta 72×27.5px），深浅两套主题下字标自动切换
（`#172143` ↔ `#ccd9f0`）。标识形状另做了像素级核对：把圆盘转成 ASCII 图与用户给的
参考图逐行比对，f 的「顶部右钩 + 中横杠 + 竖笔贯穿盘底」结构一致，宽度差约 3%
（在 33px 的参考尺寸下属抗锯齿测量噪声）。


## 九之三补、2026-10-01 六张卡的走势图横向对齐（同一行内）

**背景。** 2026-10-01 给这一行六张卡都加了走势图（`benchSpark` / `metaSpark`，
双线 Orange/MTN，BP 单线）之后，用户反馈：
「同一行卡片里面的线图的横坐标没有对齐，左边 3 个对齐了右边的有办法对齐吗」，
追问后澄清为「**右边的 3 个横坐标太偏上了**」。

**排查结论：不是横向错位，是纵向错位。** 这一点值得记下来，因为它推翻了两轮错误假设：
- 先怀疑栅格间距不一致 → 实测六张卡 pitch 完全均匀（247.4px），排除；
- 再怀疑 SVG 盒子或内容盒左右边缘不同 → 实测六张卡的
  `.qc-spark-wrap` 相对卡片内容盒偏移**都是 0**，排除；
- 最终按「线底相对卡顶的偏移」量，才看到真相：左三张 120.2px，
  右三张 **86.7 / 107.5 / 62.5px**，最大差 57.7px。**是图的高度位置不齐。**

**根因有三层，每层都要治，少一层就仍然不齐：**

1. **图没有"沉底"机制。** 卡片是 flex column，页脚靠 `.qc-card.has-foot` 的
   `margin-top: auto` 沉到卡底，**但图没有** —— 它是 `.bf-rows` 之后的流内元素，
   位置由"上面有多少内容"决定。→ 给 `.qc-card--bf .bf-spark-wrap` 也加 `margin-top: auto`。
2. **页脚自己也在抢 auto。** 第一层改完后 Speed 卡出现「图 19.25px + 页脚 19.25px」——
   两个 `auto` 把富余空间**平分**了。`.qc-card.has-foot .qc-ext { margin-top: auto }`
   与 `.qc-card--bf .qc-ext` 同特异性（0,2,0），靠源码顺序定胜负，has-foot 那条在后面
   所以赢了。→ 用 `.qc-card.qc-card--bf.has-foot .qc-ext`（提到 0,3,0）把页脚压回固定 5px，
   富余量**全部交给图上方那一个 auto**。
3. **"图例有无"与"折行"都会改变块高。**
   - BP 是单线卡、没有图例，整块比另外五张矮 14.4px → 在 `metaSpark` 里补一个
     **空的** `.bf-spark-lg` 占位（同时把它的 wrapper 类名从 `qc-spark-wrap` 改成
     `qc-spark-wrap bf-spark-wrap` —— 早先漏了这个类，它压根没参与对齐规则）；
   - 窄断点下**卡头折行**（420px 档「Speed」两行 vs「Latency」一行，差 31.4px）、
     **数据区折行**（`.bf-row` 右列 P50/P90 折行，35.5px×2 vs 18.8px×2）、
     **页脚折行**（`.qc-ext` 在 560px 以下换行，82.5px vs 51.1px）——
     三者都会把图顶偏。→ 分别锁 `min-height`：卡头 42px、数据区 74px、
     页脚 82.5px（都只在 ≤1200px / ≤560px 的断点内生效，宽屏不锁、不浪费留白）。

**验证（实测，探针 `TMP/_probe_bf_vert.cjs`）：**
中英两种语言 × 6 个视口（1600 / 1200 / 900 / 760 / 560 / 430px），
**每一行内部六张卡的「线底相对卡顶偏移」最大差 = 0.0px**；
结构量（`TMP/_probe_bf_css.cjs`）六张卡的「卡头/数据区/图/页脚」四段高度逐项相等。
`npm run lint:shells` / `npm run lint` 退出码 0，三个既有探针
（render / color / spark）全部 PASS。

**⚠️ 留给维护者的两个坑（都已在 CSS 注释里就地写明）：**
- 三个 `min-height`（42 / 74 / 82.5px）是**实测值**，不是公式算的。
  它们依赖 `--fs-sm` / `--fs-2xs` / `.bf-row` 行高 / `.qc-ext` 内边距。
  **改这些字号或内边距后必须回来重测** —— 探针会直接打印每张卡的四段实高，
  照着重填即可（本次实测就吃过一次亏：先按 `calc(字号 × 行高 × 2)` 算出 37.5px，
  而真正折行后的卡头是 42px，锁了个偏小的值等于没锁）。
- 「横坐标对齐」在本行有两层含义，别混淆：
  **纵向**（图在同一水平线）已由上面解决；**横向**（同一天落在同一像素列）
  则取决于各卡的天数是否相同 —— 实测 Ookla 三张各 25 天、Meta 三张各 24 天，
  每张图把各自的天数拉伸铺满整宽，所以**同一天在左右两组里落的位置本来就不同**。
  这是"两个数据源窗口长度不同"的必然结果，不是排版缺陷；
  若要消除，需要统一窗口或改成按真实日期定位的横轴（属功能变更，未做）。


## 九之四、2026-09-30 `/v1/olbrportal/` 样式系统：字号令牌化 + 顶栏 rem 澄清 + 系统主题跟随

**背景。** 用户要求评估 `/v1/olbrportal/` 页面的字体大小与格式、使之统一专业。
评估发现该页的颜色/间距/圆角/阴影早已令牌化（`:root` / `html.dark` 双档），
**唯独字号没有**：全文件散落着 18 个不同 px 值、出现在 160+ 处声明里，
相邻档位只差 0.5px（10/10.5/11/11.5/12/12.5/13/13.5 八档挤在 3.5px 内），
同种语义在不同组件里各写一个值（三张表格的表头分别是 11 / 12 / 12.5px、
正文 12.5 / 13 / 13.5px）。这正是「看起来不够统一」的首要根因。

**决策一：把字号提升为令牌，18 档收成 7 档。**（`v1/olbrportal/assets/olbr.css`）
在 `:root` 新增 `--fs-2xs/xs/sm/md/lg/xl/num`（10/11.5/12.5/14/16/18/24px）、
行高 `--lh-solid/tight/base`、字距 `--ls-tight/base/wide`，全量替换散落像素。
归并口径（原值 → 新档）：
`9.5/10/10.5→--fs-2xs`、`11/11.5→--fs-xs`、`12/12.5/13→--fs-sm`、
`13.5/14→--fs-md`、`15/16→--fs-lg`、`17/18→--fs-xl`、`21/24→--fs-num`。
**图标字号故意不进字阶**（跟图标视觉重量、不跟文字层级），另立
`--icon-xs/sm/md/lg`（12/13/15/18px），值与原文件逐一相等，零视觉变化。

**决策二：面板标题拉开层级。** `.p-t` 15→`--fs-lg`(16)、`.esc-t` 14→16、
`.band-k` 保持 `--fs-xl`(18)。L1 面板标题现在真正与正文分档；原先 15px 卡在
14 与 16 之间，既不与正文成档也不与标题成档。冗余字重 800 并为 700
（全页仅 2 处 800，与其余标题的 700 在 16px 下无视觉差异）。

**决策三：六个入口卡「1.5 倍放大」保持不变，字号取整。**
`.v6-grid` 的 `--v6-k: 1.5` **不动**（那是用户 2026-09-25 的明确需求）。
只把字号从 `calc(base × k)` 的非整值（17.25 / 18.75）换成 1.5 倍后的整数
（15 / 17 / 19 / 21），落在干净的 2px 网格上、六卡内部各行基线重新对齐。
差异 ≤0.25px，肉眼不可辨。

**决策四：三张表格口径统一。** v1 的升级机制表（`table.grid`）、用户管理表
（`.um-table`）改为表头 `--fs-xs`(11.5)、正文 `--fs-sm`(12.5)；
下钻弹窗表（`.qc-table`，在**两门户共用**的 `MsPortal/assets/qcDrill.css` 里）
同步改为表头 11.5 / 正文 12.5 —— 于是三表同档，且两个门户的弹窗表格也一致。
⚠️ 改共享文件同时影响 `/MsPortal/`，这是**有意**的（两门户弹窗本就要求逐类一致）。

**决策五：顶栏 rem 的诚实化（仅注释，零行为变化）。**
`v1/olbrportal/assets/masthead.css` 原注释称「portal.js 改 html font-size 会连带
缩放顶栏」—— 经核实该逻辑在 `MsPortal/assets/portal.js:1167`，而 v1 **刻意不
加载 portal.js**，olbr.js 也没有任何根字号逻辑。故 rem 在 v1 等效 px（根字号恒
16px）。已在文件头注明真相与两条出路（要么在 olbr.js 补缩放，要么换回 px），
当前保持 rem 不动。

**决策六：系统主题跟随（`prefers-color-scheme`），v1 与 v2 同步。**
原逻辑：只有 `localStorage['olbr.theme']==='dark'` 才加 `.dark` 类，否则一律浅色 ——
系统是深色的用户首帧会被闪白。新逻辑：
**用户显式选择优先；未选择时跟随系统**。改了三处（v1/v2 各三处）：
- `index.html` 首帧脚本：读不到 `olbr.theme` 时用
  `matchMedia('(prefers-color-scheme: dark)')` 决定是否加 `.dark`；
- `assets/olbr.js`：新增 `detectTheme()` / `hasThemeChoice()`，
  `state.theme` 改用 `detectTheme()`（与首帧脚本同一套规则，首帧正常时读类即可）；
- `assets/olbr.js` 顶栏绑定处：新增 `matchMedia('change')` 监听 ——
  **仅在用户无显式选择时**跟随系统实时切换（已选择则永不覆盖），
  并保留 `addListener` 走 Safari<14 回退、`matchMedia` 缺失时静默跳过。
六种场景（无选择/选深/选浅 × 系统深/浅）已用脚本逐一验证，判定全部正确。

**决策七：死规则清单化（不删除）。** 复核了 olbr.css 里所有标「无命中」的规则，
逐条对 index.html / olbr.js / olbr-data.js 核实：`.qc-lv-*`、`.qc-ico`、
`.qc-card--lg/--sm`、`.stage`/`.vcol`/`.l0-col`/`.view-1`/`.tabs-v`/`.tabv`/
`.subs-v`/`.subv`、旧 `.drawer`/`.dr-*` 在 v1 **确无命中**
（其中 `.subs-v/.subv` 的渲染函数 `subLocatorHtml`/`subManageHtml` 在 v1 已
**定义但无调用**；在 v0 `/olbrportal/` 仍由 `renderViews()` 调用，是活的）。
**判定：保留**——它们不执行、不影响性能，删掉反而破坏与 v0 的类名对照约定；
已在文件头加一段「无命中规则清单」集中登记，取代原先散落各处的警示注释。

**验证。** `npx tsc -p v1/olbrportal/tsconfig.json` 与 v2 同款、`node --check`
（两个 olbr.js + 两段内联脚本）全部通过；CSS 花括号/圆括号平衡、`var(--*)`
无悬空引用；图标令牌 13 处映射值与旧值逐一相等。**未触碰**：`olbr-data.js`（纯数据）、
`server/`。回滚备份名：`olbr.css_bak_20260930_*`、`masthead.css_bak_20260930_*`、
`qcDrill.css_bak_20260930_*`。

**遗留（未做，需单独评审）：** `docs/TODO.md` 里可登记两件 —— ① 若确定两门户
不再需要类名对照，删除上述死规则（属改结构）；② v1 顶栏 rem 是改回 px 还是在
olbr.js 落地字号缩放（当前保持现状）。


## 九之五、2026-09-30 跨壳语言传递：出链统一带 `?lang=`

**现象。** 用户在 `/v1/olbrportal/` 选英文、本页确实是英文，但点进看板（下级页）
有时是中文，且「网内其他电脑」更常出现。

**根因。** 语言选择有**四套互不相通的 localStorage 键**，每一层各自为政：

| 层 | 存的键 | 键缺失时的兜底 |
| --- | --- | --- |
| `/v1/olbrportal/`、`/olbrportal/` | `olbr.lang`（`v1/olbrportal/assets/olbr.js:109`，写在 `:5658`） | 浏览器语言 |
| `/MsPortal/` 首页 | `msportal.lang.v1`（`MsPortal/assets/portal.js:22`） | 浏览器语言 |
| `/MsPortal/viewer.html`（卡片落点，由 `vlink()` 生成） | 正文只认 `msportal.lang.v1`（改前 `viewer.js:38-47`） | 浏览器语言 |
| `/myapp/`（地图栏、报告文件、KPI 卡） | `app-locale`（`Task/my_app/frontend/src/i18n.tsx:7159`） | 浏览器语言 |

出链从来不带语言（改前全仓库 `olbr.js` 搜 `lang=` 零命中），所以下一层只能退到
`navigator.language`：中文 Windows 返回 `zh-CN` → 下级页画中文，英文系统的机器就正常，
这正是「有时候」和「别的电脑更多」的来源。叠加一条：只要那台机器在 `/MsPortal/`
里点过一次语言，`msportal.lang.v1` 就**永久压住**门户的 `olbr.lang`，而查看器本身
没有语言按钮（按钮只在 `MsPortal/index.html:187-188`），用户在查看器里改不回来。
另有一处自相矛盾：`MsPortal/viewer.html` 的首帧脚本认 `olbr.lang` 兜底、`viewer.js` 不认，
同一页 `<html lang>` 与正文语言不同 —— 违反该文件自己写的「两处必须同口径」。

**对照事实：主题当年是做对的。** 门户给 my_app 的 iframe 带 `&theme=dark`
（`v1/olbrportal/assets/olbr.js:2202`），并在设 src 前写同一个键 `myapp-theme`
（`:3678`），my_app 与门户共用该键（`Task/my_app/frontend/src/theme.ts:231` 注释明确）。
语言这一维度缺的就是同一套动作。

**决策。** 沿用主题那条路：**导航时把来源语言显式交给下一层**，而不是让下一层去猜
多个键谁优先。判定链统一为

```
?lang=  >  本站点键  >  olbr.lang  >  浏览器语言
```

`?lang=` 命中就顺手写回本站点键（口径同 `MsPortal/assets/portal.js:7085 applyDeepLink`），
书签与下次直接访问也跟着这次选择走，用户仍可在子站内自己改回来。

**落点。** 出链侧新增 `langVal()/langQs()` 两个小函数，覆盖 `/myapp/`（KPI 卡、
`qcOpenBoard` 下钻、地图 `mapItems().src`、报告文件 `emailSrc()`）与
`/MsPortal/`（`vlink()`、分组 `.p-x`、管理门户入口）：
`v1/olbrportal/assets/olbr.js`（9 处）、`v2/olbrportal/assets/olbr.js`（6 处）、
`olbrportal/assets/olbr.js`（6 处）、`MsPortal/assets/portal.js`（4 处，它自己也是
`/myapp/` 的上游）。接收侧 4 处判定同改：`MsPortal/assets/viewer.js`、
`MsPortal/viewer.html` 首帧、`MsPortal/assets/portal.js` 的 `detectLang`、
`MsPortal/index.html` 首帧，外加 `Task/my_app/frontend/src/i18n.tsx` 的 `detectLocale`。
内嵌 iframe 的重建判据一并加上语言（`dataset.lang`），否则切语言时 iframe 会停在旧语言 ——
`emailSrc()` 原来只比 `dataset.theme` 就是同一个道理。

> ⚠️ 2026-10-01 追记：上面 `v2/olbrportal/assets/olbr.js` 的 6 处**已不在磁盘上**。
> v2 那份是 09-28 复制出来的并行副本，实测自 09-30 起停更（它的未提交改动与
> `/olbrportal/` 的逐行相同，是 v1 改动的回填复制，无独有内容），已整目录移入
> `_quarantine_20261001_v2_olbrportal\`。本条保留原样不改写，是因为它记的是
> **09-30 当时实际改过哪些文件**这一历史事实；只是其中的 v2 路径已失效，
> 后来者不要按它去找文件。现存两份壳（`v1/olbrportal/`、`olbrportal/`）口径不变。

**验证。** `npm run lint:shells`（v1/v2 两份 tsconfig）通过；my_app 前端
`npx tsc --noEmit` 通过；5 个被改 JS 全部 `node --check` 通过。真机（`192.168.100.20`）
在**故意留下脏键** `msportal.lang.v1='zh'` 的情况下从门户点进
`/MsPortal/viewer.html?no=52&gid=CXO View&lang=en`：正文 0 个中日韩字符、
标题 `CXO View · MS Portal`、`msportal.lang.v1` 被纠正为 `en`。地图 iframe 的 src
实测为 `/myapp/?page=gis&mwembed=1&lang=en`。

**⚠️ 尚未生效的一半。** `/myapp/` 由 `Task\_fe_dist\` 的**构建产物**提供
（`vite.config.ts:51` 的 `outDir`），`i18n.tsx` 的改动要 `cd Task\my_app\frontend ; npm run build`
才上线；在那之前门户里嵌入的地图/报告文件块仍按浏览器语言走。**未提交**本次改动。

**回滚。** 全部是纯文本改动，`git checkout -- <文件>` 即可；这些文件本次改动前工作区是干净的。


## 九之六、2026-10-01 `/v1/olbrportal/` 样式复查整改（第二轮）

**背景。** 九之四落地后，收到一份基于「JS 提取全页计算样式」的复查报告。
按惯例**逐条核验**后方才动手 —— 该报告整体质量高（主动纠正了自己上一版的
一条误判：表格 `td` 并非 700，只有级别格 `.lv` 加粗，已复核属实），
但仍有 3 条经不起核验，故**未照单全改**。记录如下，供后人参考「怎么核」。

**核验不成立、故不改的 3 条：**
1. 「顶栏等宽字体栈两套→一套」被列入"已修复"，但顶栏 `rem` 字号仍是**独立字阶**
   （标题 22px / 角色 10.4px）—— 这是**特性**（masthead.css 是 MsPortal 顶栏的
   同步副本，需两边一起改），不是缺陷，保持原样。
2. 「单位文字已统一 11px/400」**不成立**：实测 `.qc-unit`/`.qc-val em` 是
   **11.5px/600**、`.qc-ttl i`/`.bf-hd i` 是 **11px/400** —— 并未统一。
   （该报告"已修复"表与"剩余问题"表**自相矛盾**：前者说单位已统一，后者说
   11/11.5 混用。核验以代码为准。）
3. 「数字小数位已规范化」**不是本轮修复**：`digits` spec（速率1/评分1/BP2/延迟0）
   一直在 `olbr-data.js` 数据层，与样式改动无关。

**本轮实际落地（用户拍板，仅核验成立项）：**
- **小字归并**：`--fs-2xs` 由 11px 提到 **11.5px**，与 `--fs-xs` **同值**
  （此前 11 / 11.5 并存，只差 0.5px 人眼难辨，且造成"同一张 KPI 卡里
  `.qc-asof` 11px、`.qc-sub` 11.5px"的不一致）。取 11.5 而非 11 是因其对中文更友好。
  **保留两个令牌名**（同值）是刻意的：语义上仍是两类、将来可各调，且避免改 21 处引用。
  ⚠️ `.v6-grid` 作用域内的 `--fs-2xs:15px` 是独立定义，**不受**本次影响。
- **标题行高统一**：`.p-t` / `.esc-t` / `.v6-t` 补上 `line-height: var(--lh-tight)`。
  此前它们不写、继承 body 的 `--lh-base`(1.5)，而分区标题 `.band-k` 是 1.25 ——
  同类标题两种口径。现在全页标题行高只有一个真相源。（复查建议"统一为 1.3"，
  但那是个新数；用既有令牌 `--lh-tight`(1.25) 更符合"单一真相源"原则。）
- 另于同日早先已按同一份复查落地（见上一轮改动）：`.v6-t` 21→16px（纠层级倒挂）、
  `.aux-h` 12.5→14px（纠层级倒挂）、`.band-k` 行高 1.0→1.25、
  masthead 等宽栈补 `"Cascadia Mono"`、KPI 卡名加 `title` 属性
  （英文长名截断时的悬停兜底）。

**未采纳的复查建议及理由：**
- 「把英文第三卡名 `Valid Throughput of Video Download` 缩短为 `Video Download Throughput`」
  —— 数据层多处强调"同一内容在两个门户不该有两名"，`en` 名很可能与 my_app 页面一致，
  缩短会造成两门户同名卡叫法不一；且悬停 `title` 已兜底，**保持原名**。
- 「统一卡片 padding（10 vs 9）」—— 富卡/页脚卡的 `padding-bottom:9px` 是
  **跨行页脚对齐**（代码注释：'两排页脚要在同一条线上'），拉平会**破坏**该对齐。

**验证。** `olbr.css` 花括号/圆括号平衡；`node --check olbr.js`、
`tsc -p v1/olbrportal` 通过。回滚备份：`v1/olbrportal/assets/olbr.css_bak_20261001_082749_小字归并前`。

**同日追加复查（第三轮，独立取证）。** 直接重扫全文件裸字号，发现并修掉两处**新隐患**：
- **`.v6-t`（六视图卡标题）是字面 `16px`、未走令牌** —— 这是上一轮"纠倒挂"时留下的。
  与 `--fs-lg` 恰好同值，但绕过令牌；将来调 `--fs-lg` 它不跟随，会**制造新的分叉**
  （正是本轮要消灭的那类问题）。已改为 `var(--fs-lg)`，视觉零变化。
  （它取的是 `:root` 的 16px —— `.v6-grid` 只覆盖 `2xs/xs/sm/md` 四个，
   不覆盖 `lg`，所以"卡标题不随六卡 1.5 倍放大"的意图仍成立。）
- **`.sub-x`（子分组删除按钮 × 号）用 `font-size:11px` 而非 `--icon-*`** ——
  属上轮图标令牌化的漏网。但它是**死规则**（`.subv/.subs-v` 在 v1 无调用），
  且 `--icon-*` 无 11px 档、硬套 12px 会让 × 变大 —— 故**只加注释、不改值**。

复查后全文件剩余 13 处裸字号，**全部有据可查**：4 处死类
（`.qc-ico`/`.ic-ico`/`.ic-go`/`.c-ico`）、4 处有意特例（`.qc-num` 36、
`.qc-card--lg/sm` 26/21、`.bf-val` 15、`.v6-sub` 10）、3 处单点图标
（`.q > i` 16、`.tab i` 14、`.sub-x` 11），均在代码内注明理由。
`--ls-base`(0) 引用 0 次属正常（0 是默认值，无需显式引用）。

**同步到 `DESIGN.md`**：其"手写静态壳的字号体系"节更新为当前真实值
（`--fs-2xs` 10→**11.5px** 与 `--fs-xs` 同值），并补上**行高令牌表**
（`--lh-solid/tight/base`）、**字距令牌**、**层级方向不可倒挂**、
以及 `.v6-t` 不随六卡放大、顶栏独立字阶等口径。


## 九之七、2026-10-02 GIS Map 栏默认取景：第三次反转，改回「打开就大一号」

**背景。** 用户要求：「`/v1/olbrportal/` 的 GIS Map 两个地图能打开后要默认显示比当前
大一号的，类似鼠标点击了一下 + 号」。这一栏（`gis` + `mwRealTime` 两个页签）
的默认取景档位此前已经**反转过两次**，本次是第三次。

**需求演化（同一栏、同一位用户，三次取舍全部记录在案）：**

| 日期 | 需求原话 | 结果 |
| --- | --- | --- |
| 2026-09-22 | 「跟手动点一次加号一个效果」 | 在内层页全国取景基础上**再放大一级** |
| 2026-09-25 | 「打开不能是点一下减号的效果，并且要保持利比里亚居中」 | 回到内层页自己的全国 `fitBounds`（**不加一级**） |
| 2026-10-02 | 「两个地图能打开后要默认显示比当前大一号的，类似鼠标点击了一下 + 号」 | **改回放大一级**（本次） |
| 2026-10-02（同日复述） | 「实际上只要能做到居中，放大一级（zoom 8）是正好，7 的话有点小了」 | 确认 zoom 8 为**目标档位**；裁边可接受，**居中**才是判据 |

**改动。落点只有一个布尔** —— `v1\olbrportal\assets\olbr.js` 的
`MAP_DEFAULT_ZOOM_IN`：`false` → `true`。两条放大路径的代码一直都原样保留着，
所以本次**没有新增实现**，只是把开关拨回来。其余改动全是注释（把上面这段历史、
以及下面这条实测结论写进代码，免得第四次再来一遍）。

**两条放大路径各管一页，互不重叠**（这一点在 2026-09-29 的注释里写错过，已更正）：

| 页签 | 内层实现 | 有无 `fitAllSites` | 由谁放大 |
| --- | --- | --- | --- |
| `gis` | React 页（`GISMap.tsx`） | 无 | `zoomOnce`（挂载后延迟 1.8s） |
| `mwRealTime` | 静态页 `mw_real_time.html` | **有** | `refitLeaflet`（每次 `fitAllSites` 之后 +1） |

2026-09-29 那版注释写着「改 true 会让两级放大叠在已经正确的 zoom 7 上、直接裁边」，
判断依据是**当时的实现**（那时 `mwRealTime` 的 `zoomOnce` 会因暴露 `fitAllSites` 而早退，
只有 `refitLeaflet` 一条路）。现在 `zoomOnce` 对这类页早退的守卫仍在，
所以每页只放大**一次**，不存在叠加。

**⚠️ 曾以为的取舍，经用户 2026-10-02 复述后已澄清：zoom 8 只要居中就是「正好」，zoom 7 反而偏小。**

国土跨度 4.85°纬 × 4.40°经（`LB_BOUNDS`），而中列画布约 767×856：

| 档位 | 可视范围（实测） | 含入国土 |
| --- | --- | --- |
| zoom 7 | 约 9.66°纬 × 8.87°经 | 完整含入，但**四周留白过多、显得小** |
| zoom 8 | 约 4.83°纬 × 4.43°经 | 纬向 4.83° < 4.85°，只裁掉**极窄一条**南北边缘 |

2026-09-25 那次选的是「完整居中」，2026-10-02 用户明确：**「只要能做到居中，
放大一级（zoom 8）是正好，7 的话有点小了」** —— 即用户接受那点裁边，
认为 zoom 8 才是正确的观感。所以**裁边本身不是问题，居中才是判据**。

**居中实测（`TMP\_probe_v1_centered.cjs`，4 条断言全绿）：**

| 页签 | 量法 | 结果 |
| --- | --- | --- |
| `mwRealTime` | `window.__geoNodes`（649 个站点真实经纬）的包围盒中心 vs 国土中心 | 偏差 **1.6% 纬 / 0.2% 经** —— 几乎正中 |
| `gis` | 站点像素包围盒中心 vs 容器中心（该页无经纬入口） | 偏差 **9.8% 横 / 1.9% 纵** |

结论：**zoom 8 已经是居中的**，无需额外改取景逻辑。
**将来不要单凭"裁边了"就把开关改回 `false`** —— 用户已明确 zoom 7 偏小。
要改，先问清是哪一侧的需求变了。

> ⚠️ 该探针第一版曾把 `window.__geoNodes` 当数组用（`nodes.filter(...)`），
> 而它实际是**以站点 id 为键的对象**（无 `.length`），于是静默算出"中心 = 0,0"、
> 偏差 130%/215% 的假失败。现已两种形状都兼容，并用显式 `isFinite` 兜底
> （原先 `+x.toFixed()` 会把 NaN 静默变成 `null`，"全是 null 的坏数据"看着像正常返回）。

**实测验收（`TMP\_verify_v1_defaultzoom.cjs`，7 条断言全绿）：**

- `mwRealTime`：**不做任何操作**打开后，栅格瓦片级别 = **8**（内层全国档 7 +1，
  网络层证据）；再点一次 `-` 回到 7 → 证明 `refitLeaflet` 的重复 `apply` **不累加**
  （因为 `fitAllSites()` 内部是 `fitBounds(全国, animate:false)`，每轮都把 zoom
  重新压回 7，所以每轮「fit → +1」都收敛到同一个 8）。
- `gis`：打开态站点要素像素跨度 **752px**，「缩小一级」后 **376px**，比值 **2.00**
  —— 恰好一级；静置 12s 跨度不变 → 不会继续放大。
- 两页的 `.leaflet-control-zoom-in` 都在，所以走的是**内层页自己的 + 行为链**
  （maxZoom 与它自己的 `zoomend` 都由它管），不依赖任何地图实例挂载点。
- 截图留档：`TMP\_shot_defaultzoom_gis.png`、`TMP\_shot_defaultzoom_mwRealTime.png`。

**踩坑记录（写进探针，免得下次重踩）：** `gis` 页是**两段式加载** ——
1.1~3.1s 只有 104 个要素（跨度 376），4.0s 才补齐到 948 个（跨度 752）。
验收探针若只判「要素数 > 100」就返回，会把**过渡帧当最终态**，表现为
「immediate=376 / settled=752」的 B4 假失败（看上去像"还在继续放大"）。
⚠️ 而只要求「连续两次读数一致」**仍不够**：第一段本身能稳约 2s，探针循环间隔 1.5s，
两次采样可能都落在第一段里 —— 同一份探针会**时而全绿、时而 B4 假失败**（已复现）。
最终门控为「**连续 3 次**（≈4.5s）一致才算落定」，改后连续 3 轮复跑全绿。

**为什么不在 my_app 侧改默认 zoom：** `/myapp/` 是两个门户（`MsPortal` 与 `v1/olbrportal`）
共用的预编译产物，改它的默认取景等于把展示版的偏好推给 MsPortal，
还要连带重新发布一批与本次无关的源码。故仍在门户侧用「点内层页的 + 控件」实现。
**MsPortal 侧的 `MAP_DEFAULT_ZOOM_IN`（`MsPortal\assets\portal.js`）本次刻意未动** ——
用户只提了 `/v1/olbrportal/`。若哪天要求两边一致，那是**另一处独立改动**，
改完需各自实测（两边的放大实现不同：MsPortal 用注入 `<script>` 到内层作用域读 `leafMap`）。


## 九之八、2026-10-15 地图浮层「背景异常」：`MAP_STRIP_CSS` 白名单漏登记新浮层

**报障原话。**「MAINTENANCE ALERTS 图例，在 `https://localhost/myapp/?page=gis` 页面正常，
但是在 `https://localhost/v1/olbrportal/` 页面背景说明都异常，不匹配」。

**根因。** `v1\olbrportal\assets\olbr-data.js` 的 `MAP_STRIP_CSS` 里有一条
「地图卡片内与地图同级的小块贴底浮层」规则，用一个 `:not(...)` **白名单**把
地图自己的绝对定位浮层排除在外。2026-10-14 GIS 页新增
`.gis-rank-overlay`（区域排名条，右上角）时，**只登记了老的 `.gis-legend-overlay`**，
排名条没进白名单，于是被这条规则整套 `!important` 接管，三处同时被改坏：

| 属性 | 它自己（index.css） | 被注入规则覆盖成 | 后果 |
| --- | --- | --- | --- |
| `background` | `rgba(255,255,255,.78)`（浅）/ `rgba(10,20,40,.55)`（深） | `rgba(255,255,255,.88)` | **永远白底** —— 就是用户看到的"背景异常" |
| `z-index` | `1000` | `900` | 掉到 Leaflet 控件之下 |
| 定位 | `top:10px; right:196px` | `left:0;right:0;bottom:0` | 从「右上角小面板」拉成**左侧通高一条** `[0,10,189,842]`，盖住地图左缘 |

**修法。** 给白名单补上 `:not(.gis-rank-overlay)`（`olbr-data.js:1283`），
并在该处注释里写明「**这条排除表是白名单，GIS 页每新增一个地图同级浮层都必须登记**」。
孪生规则在 `MsPortal\assets\portal.js:3705`，同样只排除了图例 —— **本次未改**（用户只报了 v1 侧），
但已在两处注释里互相指认，将来要同步时不必再找。

**⚠️ 这类 bug 的识别特征（下次直接按这个查）：**
**直开永远正常，只有经门户内嵌才坏** —— 因为 `MAP_STRIP_CSS` 只在门户侧注入。
所以看到「同一页两种入口观感不同」，第一反应就该是去 `MAP_STRIP_CSS` 找
「哪条 `!important` 规则命中了它」。

**验收（两个探针，均已登记进 `development.md`）：**
- `TMP\_verify_v1_legendcss.cjs` —— 浅/深两主题各一遍，断言两个浮层的
  `background`/`z-index`/`position` 与直开一致、没被拉成通高、方位没跑。**14 条全绿**。
- `TMP\_verify_v1_themeclick.cjs` —— 真实路径（点顶栏 `#themeBtn`）复核主题切换后
  浮层跟着变。**6 条全绿**。

**探针自身踩的两个坑（已写进探针注释）：**
1. **第一版用 `?theme=dark` 设门户主题 —— 门户根本不认这个参数。**
   门户的主题来自 `localStorage['olbr.theme']` → 系统偏好（见 `olbr.js` 的 `detectTheme`），
   而直开 my_app **认** `?theme=`。于是探针让"门户保持浅色、直开是深色"，
   比出了 `rgba(255,255,255,.78)` vs `rgba(10,20,40,.55)` 的**假差异**，
   看上去像"深色主题也坏了"。现改为两侧各用各自真实的机制设主题，
   并加 `C0` 自检**先证明两侧主题一致**再比较 —— 否则后面的断言全是噪声。
2. **不能只测预置主题**：真实用户是点按钮切主题，走的是
   `setTheme()` → 重建 iframe `src`。若只预置 `localStorage` 再导航，
   就覆盖不到「切换后内层没跟上」这条路径，故另起 `_verify_v1_themeclick.cjs`。


## 九之九、2026-10-15 地图左移与「MAINTENANCE ALERTS 为什么没在最右边」

**需求。** 用户：「`/myapp/?page=gis` 这个页面已经是 8 了，所以不用再放大了，
但是要把地图向左平移，避免右边的图例遮挡地图」。

**做法。** 只在门户侧注入一条 CSS（`v1\olbrportal\assets\olbr-data.js` 的 `MAP_STRIP_CSS`）：

```
.leaflet-map-pane{margin-left:-160px!important}
```

用 `margin-left` 而不是 `transform`：Leaflet 每次拖拽/缩放都会重写
`.leaflet-map-pane` 的**行内 transform**，写在 transform 上的位移会被冲掉；
margin 不在它管辖范围内，实测拖拽后仍存活。

**⚠️ 方向是用户知情后的选择，但实测与直觉相反。** 排名条在**右侧**，
所以内容左移会把更多站点推到它下面：

| | 压在排名条上的站点 | 屏内可见站点 |
| --- | --- | --- |
| 不动 | 44 | 574 |
| **左移 160px**（用户选择） | **54（更糟）** | **193（丢掉 2/3）** |
| 右移 160px | 26 | 549 |

已把该结果告知用户，用户明确回复「就要左移，我知道会让出左边界」。
**故这是知情决定，不是 Bug**；后人不要因为「压住变多 / 左边出界」就擅自改成正数或删除。
可复跑 `TMP\_diag_v1_pandir.cjs` 复核。

**⚠️⚠️ 一次真实翻车：把浮层和地图一起平移。** 第一版顺手加了
`.gis-rank-overlay{transform:translateX(-160px)}`，理由是「地图左移了、浮层不跟着移会撞在一起」——
**那是想当然**。用户随即发现并追问「MAINTENANCE ALERTS 为什么没有在最右边」。

根因：排名条本来就靠 `index.css` 的 `right:196px` 定位，**那个 196 是专门为让开右上角
「图层」开关**（`right:56` + 宽 `132` + 8 间隙）算出来的，它相对右边缘的位置**本来就是对的**，
与地图往哪边移无关。把它一起左移 160px 的后果（实测 `TMP\_diag_v1_rankgap.cjs`）：

| | 排名条右缘距容器右边 |
| --- | --- |
| 含误加的 `translateX(-160px)` | **216px**（悬在中间） |
| 去掉该条 | **56px**（与直开一致） |

**结论：地图内容平移与浮层定位是两件事，不要耦合。**
同理图例（`.gis-legend-overlay`，左下角）也**不参与**平移 —— 它本来贴左边，跟着左移会直接出界。
两者都在「地图同级浮层」这一类里，但定位诉求相反，所以不能给 `.ant-card-body` 加统一位移。

**验收（5 个探针全绿）：** `_verify_v1_panleft.cjs`（8 条，含「排名条没被平移且仍贴右边」的回归守卫）、
`_verify_v1_legendcss.cjs`、`_verify_v1_themeclick.cjs`、`_verify_v1_defaultzoom.cjs`、`_probe_v1_centered.cjs`。

**⚠️ 平移污染了两个老探针的读数，已分别修正判据（都不是产品回归）：**
1. `_verify_v1_defaultzoom.cjs` 的 B3 原用「站点像素跨度比 ≈2」判缩放。跨度会被容器宽度
   **截顶**（容器仅 769px，缩小态跨度已 752 顶满），且平移后未裁剪跨度再被污染。
   改成用**屏内要素占比**（放大后屏内更少），该量与平移解耦。
2. `_probe_v1_centered.cjs` 的 C4 原断言「水平居中 <15%」，但平移后必然左偏
   （-20.7% ≈ 160/769）。拆成 C4a「偏移**等于**注入的平移量」+ C4b「扣掉平移后仍居中」——
   实测残余偏移 **0.1%**，既证明了平移生效，也证明了取景本身没有跑偏。
   另外该探针里读平移量必须**在采集循环内、gis 页还选着的时候**读：循环最后停在
   `mwRealTime`，循环结束后 gis 的 iframe 已被换掉，那时读只会得到 0。


## 九之十、2026-10-16 地图默认缩放改为「按页配置」

**需求。** 用户：「alarm 这个地图不要在点一次放大了」。
经确认范围后明确：**只关 Alarm，MW 保持放大**。

**⚠️ 先厘清一个容易搞混的对应关系：页签显示名 ≠ page 值。**

| 界面上的页签 | page 值 | 本次决定 |
| --- | --- | --- |
| **Alarm** | `gis` | **不再自动放大**（打开即内层默认档） |
| **MW** | `mwRealTime` | 保持自动放大（2026-10-02 的决定） |

改名发生在 2026-09-29（`olbr-data.js` 的 `'map.gis': 'Alarm'`），
键名与 page 值**刻意没跟着改**（键是内部标识，历史 `catalog.tabLabels` 记录才不会失配）。
所以看代码时「`gis` 就是 Alarm」，别去代码里找 `alarm` —— 那个 page 已于 2026-09-25 下线。

**改动。** 原先是一个全局布尔 `MAP_DEFAULT_ZOOM_IN`，两页共用，无法只关一页。
2026-10-16 改为按页配置（`v1\olbrportal\assets\olbr.js`）：

```js
var MAP_ZOOM_IN_BY_PAGE = { gis: false, mwRealTime: true };
function shouldZoomIn(page) { return MAP_ZOOM_IN_BY_PAGE[page] === true; }
```

未知页默认**不放大** —— 宁可不放大（用户看得见全境），也不要擅自改变他的视野。

两页本来就各走一条独立实现，所以只需各自查自己那一项：
`zoomOnce`（只服务 gis）查 `'gis'`；`refitLeaflet`（只服务 mwRealTime）查 `'mwRealTime'`。

**需求演变（四次，方向来回过，改前务必确认当前状态）：**

| 日期 | 用户要求 | 结果 |
| --- | --- | --- |
| 2026-09-22 | 跟手动点一次 `+` 一个效果 | 两页都放大 |
| 2026-09-25 | 别放大了 | 两页都不放大 |
| 2026-10-02 | 又改回「打开就大一号」 | 两页都放大 |
| **2026-10-16** | **「alarm 这个地图不要在点一次放大了」** | **只关 gis，MW 保持** |

**验收。** `TMP\_verify_v1_zoomperpage.cjs`（5 条，专属）：
MW 仍 `zoom 8` 且点一次 `-` 回到 7；Alarm 打开态跨度 **752**，与直开 `/myapp/?page=gis` 的 **752** 完全一致（ratio 1.000）——
即它回到的是内层页自己的默认档，没有任何自动放大。同时 `_verify_v1_panleft.cjs` 的平移守卫仍绿。

**⚠️ 三个探针的判据要跟着需求一起翻，不能只当它们是"读数不准"：**

1. `_verify_v1_defaultzoom.cjs`：原 A/B 两组都断言「打开即大一号」。B 组（gis）判据已**反转**为
   「屏内要素占比与『缩小一级』相当」= 未被放大。实测 openedRatio 0.966（vs 被放大时的 0.311）。
2. `_probe_v1_centered.cjs` 的 C4a：原来隐含假设「站点群自然中心恰在容器中心」，
   取消放大后该假设不成立（平移确实 -160px，但站点中心只挪 -84.5px，
   因为群的自然中心与容器中心本就不重合，两者**不是 1:1**）。
   **教训：平移量要直接读注入的 `margin-left`，不要用站点中心去反推** ——
   中心偏移是「取景 + 平移」的合成量，反推必然假失败。
3. 同一探针还试过「拿直开的自然偏移做对照」，同样错：两边**缩放级不同**
   （直开容器 1669px、门户 769px），**百分比偏移不可跨视口移植**，直开算出 68.3% 纯属宽视口产物。
   判据已改为按**像素**直接量平移量。


## 九之十附、2026-11-16 v3/olbrportal 的 MW 页签：恢复默认放大一级 + 地图图例

**需求原话。**「`https://localhost/v3/olbrportal/` 页面的 GIS Map 里面的 MW 页签，
默认地图放大一号，并且添加图例。」

### 1. 默认放大一级

- 改动：`v3\olbrportal\assets\olbr.js` 的 `MAP_ZOOM_IN_BY_PAGE.mwRealTime`
  由 `false` 改回 `true`。
- 为什么现在可以改回：2026-10-12 改成 `false` 的前提是 `.maprow --maprow-h`
  从 860px 砍到 573px（矮容器里 zoom 8 裁得更多）；`olbr.css` 现已回到
  860px，而 zoom 8 正是 2026-10-02 用户在 860px 下拍板的档位。
- 实现没变：仍由 `refitLeaflet()` 在每次 `fitAllSites()` 之后点内层页的
  `.leaflet-control-zoom-in`，落点 **zoom 8**（内层全国档 7 + 1）。
- **本次补了一个竞态保护**：`apply()` 每次先 fit 回 7，80ms 后 +1；
  如果上一轮的 +1 定时器还没触发、本轮又 fit 了一次，两个定时器会各点一次
  `+`，偶发落到 zoom 9。现在重新 fit 前 `clearTimeout` 上一轮的 `zoomTimer`，
  并用 `gen` 让已进入执行栈的旧回调作废。延迟同时从 700ms 收到 80ms
  （`fitAllSites` 内部是 `animate:false`，下一帧足够），避免用户先看到 7 再跳到 8。
- 实测（Playwright，无头 Chromium，1680×1050，连续 8 轮）：MW 打开后最终
  **zoom 8**，逐 250ms 采样最大值为 8、无 9；持久化 `olbr.maptab=mwRealTime`
  首屏直开也是 8；Alarm → MW → Alarm → MW 来回切换，MW 每次都回到 8。
- 版本范围：只改 **v3/olbrportal**。`v1` 本来就是 `true`；`v2` 与
  `v3/team_portal` 仍是 `false`，本次未动。

### 2. 地图图例

图例做在 **`apps\my_app\frontend\public\mw_real_time.html`** 里，不是门户壳里：

- 用 Leaflet 自定义控件（`L.control({position:'bottomleft'})`），挂在
  `.leaflet-container` 内部。**不能**做成 `#topo-wrap` 的兄弟浮层 —— 门户内嵌时
  `keepOnlyMap()` 会把 `#topo-wrap` 的兄弟节点整块刷成 `display:none`，
  放外面会被一起剥掉（本次实测已确认控件在剥离后仍可见）。
- 行目：Healthy `<60%` / Minor `60-70%` / Major `70-80%` / Critical `>80%` /
  Unknown `(no KPI)`，加一条「县界」。颜色直接取 `--vmax-lvl-*` 令牌，
  与链路、站点、KPI 卡、分布图同源；Unknown 画虚线，对应
  `renderTopoLeaflet()` 的 `dashArray:'4 6'`。
- i18n：新增 `legend.title` / `legend.county` / `legend.note`，中英双字典；
  语言切换时 `applyLocale()` 会一并刷新图例文本与 `aria-label`。
- 位置：左下角；门户 `.canvas-note`（约 26px，盖在 iframe 底部）会压住贴底图例，
  故 `.leaflet-bottom .mw-legend` 抬高 28px。图例纯展示，`pointer-events:none`，
  不挡地图拖拽/滚轮。
- 窄屏：媒体查询量的是 **iframe 自己的宽度**，阈值取 **560px** 而不是 768px ——
  1366 宽笔记本上地图栏只有约 617px，写 768 会让图例整块消失（本次实测踩到）。
- 因为图例在共享的 `mw_real_time.html` 里，**直开本页、MsPortal、v3 门户**
  都会看到同一份图例；门户自动放大只发生在 v3 的 MW 页签。

### 3. 验收留档

本次用无头 Chromium（Playwright）实测，临时探针随任务清理，结论如下：

- 门户 MW 页签：`leafMap.getZoom()===8`、`.mw-legend` 存在、中英文本正确、
  控制台 0 error；截图见本次交互记录。
- 8 轮逐 250ms 采样：每轮 min 7（fit 瞬间）/ max 8 / final 8，未再出现 9。
- 1920 / 1366 / 1024 / 800 / 768 宽（浏览器视口）下 .mw-legend 均可见；
  iframe 宽 ≤560px 时隐藏（375 手机实测 `display:none`）。
- 直开 `mw_real_time.html` 浅/深两主题：图例背景与文字均跟随主题，0 pageerror。


## 九之十一、2026-10-07 `#kpi` 两排卡改为「连体卡组 + 组头链接」


**背景（用户原话）。** 「`Network Benchmark View` 组件前 3 个卡片下钻都是打开相同的页面，
容易让人误解是 3 个不同的页面，有没有办法弄一个组之类的，从感观告诉人们点击会打开同一个页面」。

问题是真的：「同一组卡去同一个 `page`」这件事，改之前**只写在每张卡的 tooltip 里**，
不悬停就看不见；而同排卡的间距均匀、外观一致，读者无法从视觉上区分
"这 3 张是一组、那 2 张是另一组"。

用户从 4 个方案里选了 **A：连体卡组 + 组头链接**。

**决策一：一组 = 一个可见的整体（共享外框 + 组内不留栅格间距）。**
`.qc-grid` 仍是 6 列，但**组是它的直接子项**：组跨越 `N` 列（`N` = 成员卡数），
组内卡 `gap:0`、去掉各自的圆角与描边，只在相邻处留一条 `1px` 细缝；
圆角与描边记在组这一层。于是「组内是一个整体、组与组之间是两个东西」
靠**缝的宽窄差**表达（实测：组内缝 0px、组间距 8px），而不是靠间距大小去暗示。

**决策二：组头写组名 + 一个显式链接，且链接与卡片**同源**。**
组头 = 组名（= 目标看板的业务名）+ 右侧「打开完整看板 ↗」。
两者都取 `g.page` / `spec.page`，**渲染层不写死任何页面** ——
写死就会出现「组头去 A、点卡去 B」。

**决策三：`page` 与组成员都属于数据，`olbr-data.js` 是唯一真相源。**
新增 `KPI_GROUPS`（`rich`→`KPI_RICH`、`avail`→`KPI_AVAIL_ROWS`）与
`BF_GROUPS`（`speed`→`KPI_SPEED`、`meta`→`KPI_META`、`bp`→`KPI_META_BP`），
每组带 `id / name / page / items`。组表的成员直接**引用**原数组本身
（不是拷贝），所以表里增删卡时组自动跟着变。
⚠️ JS 的 `var` 前向引用得 `undefined`，所以组表必须声明在**成员数组之后**。

**决策四：BP 单独成组，目标页从 `bm_meta` 改为 `bp_report`。**
用户要求「单独成组 + 目标改 `bp_report`」。于是 `KPI_META` 缩到 2 项
（`speed` / `scores`），BP 移入新的 `KPI_META_BP`（`page: 'bp_report'`）。

⚠️ **这里有一个必须写下来的口径不一致（用户明确接受）：**
BP 卡的**数字**取自 `/api/bm-meta/overview`（`meta_data` 快照），
而它**点开的页** `bp_report` 是 RAN_UME 重算的「BP Cells Report」——
**两者不是同一份数据**。所以三处文案都刻意只说
「这些卡点下去都打开 X」/「打开 X 的完整看板」，**绝不说**「这些卡的数据来自 X」：
许下同源的承诺就是撒谎。`kpi.grp.tip` 的注释里记了这条。

**决策五：骨架屏与真实结构 1:1（本次连带修掉一个既有缺陷）。**
骨架分支原来输出了两个**平铺**的 `.qc-grid`，分组后必须也按
`KPI_GROUPS` / `BF_GROUPS` 渲染，否则数据到位那一刻会连"组头"一起凭空长出来。
遍历组表而不是写死 3 组：将来一组卡增减不会漏改骨架。

**连带修掉：骨架屏比真卡矮 129px。** 量骨架态时发现（`Fetch.enable` 把 kpi 四路请求
挂住即可停在骨架态；用 `setBlockedURLs` 是错的 —— 请求立刻失败、`loading` 翻 false，
走的其实是"真卡 + —"分支）：
- 旧骨架只往卡里丢几条 `.sk` 灰条，而 `.sk` 是**固定 12px 高的方块**，
  五条才 90px 上下；真卡的内部是一条有固定高度的链
  （富卡：标题 19 + 数值 25 + 日期 14 + 徽章 21 + 走势 26 + 页脚 51，
  加外边距 27 与内边距 19 = 203px）。
- 实测骨架 417px vs 真卡 546px，**数据到位整块往下弹 129px**（上排 82px、Benchmark 行 46px）。
  这是**改动前就存在**的缺陷（用 `_bak_20261007_094400_连体卡组前` 对照量到同样的 46px）。
- 修法：骨架**复用真卡的分段类名**（`.qc-ttl / .qc-val / .qc-asof / .qc-chips /
  .qc-spark / .bf-hd / .bf-rows / .qc-ext`），每段给等于真卡的显式高度。
  两处踩坑记在代码注释里：① 用裸 `.sk` 拿不到 `.qc-asof`(`margin-top:2px`) 与
  `.qc-spark`(`margin-top:8px`) 的边距，必须包一层真类名（差 10px）；
  ② 富卡**不能**挂 `has-foot`（那只给内容少的 Benchmark 卡用），
  多挂一个会让 `.qc-ext` 吃到 `margin-top:auto`、多出 6px。
  结果：**129px → 3px**（每组各 1px 的亚像素舍入）。

**断点（实测三个视口）。**
- `>1200px`：组按卡数横跨列（3/2/1），三组正好排满一行
  （749 + 8 + 497 + 8 + 244 = 1506 = 栅格宽），各卡宽 242~249px；
- `≤1200px`：整行收成 3 列，组改为**一组一整行**，1 张的 BP 组用
  `minmax(0, 50%)` 限宽，避免它突然拉成整行宽；
- `≤760px`：组内一律单列纵向堆叠，此时"左细缝"要翻成"上细缝"
  （`border-left:0; border-top:1px`），否则分隔线跑到左边、上下两卡粘在一起。

**悬停：反馈做在组上，不在卡上。** 逐卡 `translateY(-2px)`（原 `.qc-card:hover`）
在连体组里会让"连体"在鼠标下散架，恰好把"这是一个整体"说反了，
所以组内卡的抬升被关掉，改由 `.qc-group:hover` 给整组描边 + 阴影。

**改动文件（只改 v1 一份，`/v1/olbrportal/` 是 nginx alias 手写壳，无构建步骤）。**
- `v1/olbrportal/assets/olbr-data.js`：新增 `KPI_GROUPS` / `BF_GROUPS` / `KPI_META_BP`，
  `KPI_META` 缩到 2 项，新增 `kpi.grp.go / kpi.grp.tip / kpi.grp.one / kpi.grp.many /
  kpi.bp.board` 双语键，改写 `kpi.bf.subBoth`（原文说"6 张卡来自两个数据源"，
  分组后是**三个组、三个目标页**）；
- `v1/olbrportal/assets/olbr.js`：新增 `qcGroupHtml()` / `qcGroupCards()`，
  `renderKpi` 的两排与骨架分支都改成遍历组表，`metaCardHtml` 的
  「打开哪一页」按 `spec.kind` 取 `kpi.bp.board` 或 `kpi.mm.board`
  （原来对所有 Meta 卡写死 `kpi.mm.board`，BP 改目标页后就成了假话）；
- `v1/olbrportal/assets/olbr.css`：新增 `.qc-group / .qc-group-h / .qc-group-n /
  .qc-group-go / .qc-group-b` 与三个断点。

**验证。** 无头 chromium 实测 `1600 / 1100 / 700px` 三个视口 ×（数据态 / 骨架态）：
5 个组、卡数 3/3/3/2/1、组头链接可见且 `page` 与成员逐张一致；
组内缝 0px vs 组间距 8px；卡圆角 0px、组圆角 10px；
中英双语下每张卡 tooltip 的「打开 X」与它 `href` 的 `page` **逐条对齐**。
另修掉英文单复数（BP 组只有 1 张卡，原写 "(1 cards)"）。


## 九之十二、2026-10-22 地图「滚轮缩放锁」：默认锁定，工具条上一颗开关

**问题（用户原话）。** 「当用户鼠标下滑的时候容易出现在地图里面下滑」——
页面往下滚时，滚轮一旦划过内嵌地图就被 Leaflet 吃掉变成缩放地图，页面卡住不动。
`/v1/olbrportal/` 的地图在页面下方（实测 `#mapFrame.top≈1316`，视口高 1050），
用户滚到那一带就"陷进去"。

**方案选择：工具栏开关，而不是"点击激活"。** 两个候选：
- 方案三「点击激活」（嵌入时默认关滚轮，点一下地图才开，鼠标移出又收回）
  **本项目已经做过又删了**：my_app 的 `MapWheelZoomOnClick` 组件，2026-09-29 按用户
  要求整体撤销（`frontend/src/pages/GISMap.tsx:1157`、`PacketLossDashboard.tsx:604`、
  `olbr.js` 的 `mapSrc()` 注释都留了记录）。再上等于把同一个决定来回翻第二次。
  更要紧的是**语义撞车**：这两页的主交互就是「点站点弹窗 / 点链路下钻」，
  左键已被占用，再让它兼职"开启滚轮缩放"，用户点完弹窗回来发现滚轮又失灵，只会觉得坏了。
- **采用：方案二** —— 工具条上新增一颗「缩放锁」（`data-act="map-zoomlock"`），
  **默认锁定**（`scrollWheelZoom:false` 的等效效果），点一下解锁、再点锁回，
  选择持久化到 `olbr.mapwheellock`（`'1'` 锁 / `'0'` 放）。
  锁定态下滚轮永远滚页面；要精细看地图时自己解锁一次，之后一直有效。
  锁定的**只是滚轮**这个最容易误触的通道 —— 双击缩放、`+/-` 按钮、拖拽平移都不动。

**实现（`v1/olbrportal/assets/olbr.js` 的 `applyMapWheelLock`）两条路都要走：**
1. **实例路**：`map.scrollWheelZoom.disable()`。已知 gis（界面上叫 "Alarm"）**可能拿不到
   实例**（`findLeafletMap` 那条路在 PMTiles 页上没有挂载点），这条会静默失败；
2. **拦截路**：在内层 document 上挂 **capture 阶段**的 `wheel` 监听，
   `preventDefault` + `stopImmediatePropagation`，挡在 Leaflet 自己的处理器之前。
   不依赖实例，两页通用。

**三个不做就会静默失效的点**（都写进了代码注释）：
- **必须 `{ passive: false }`**。Chrome 把 document/window 上的 wheel/touch 监听默认当
  passive，passive 里调 `preventDefault` 会被忽略（控制台只留一行 warning），
  表现是"锁了但地图照样缩放"。
- **光拦不够，还要把滚动还给最外层门户窗口**。内层页被 `keepOnlyMap` 刷成
  `overflow:hidden`，拦掉滚轮只是"地图不缩放"，页面**不会**自己往下走；
  必须把 deltaY 转交给外层窗口的 `scrollBy`（见 `outerScrollWindow`）。
  MW 页是**三层**嵌套（门户 → React 壳 → `mw_real_time.html`），中间那层同样不可滚，
  所以要一路走到顶。
- **判"有没有缩放"不能看 tile 的 z 层级**：这两页用 PMTiles，瓦片 `src` 不是
  `/{z}/{x}/{y}.png`（实测 z 直方图恒为空）；且缩放动画结束后 `transform` 会**停在
  最后一帧**，"前后相等"既可能是没缩放也可能只是残留 —— 探针改用
  MutationObserver 数 `.leaflet-zoom-anim` 的出现**次数**（增量，不受残留影响）。

**为什么 `stripFrame` 的 0/1.4/3.4s 三拍还不够。** 这三个是**固定时刻**，
而 MW 三层嵌套各自还要跑 React 挂载与地图初始化：点「重新加载」之后，最内层 document
往往三拍都还没被创建出来。实测后果是**界面在说谎** —— 按钮显示"已锁定"，
内层 `data-olbr-wheel-lock` 仍是 `null`，地图照常缩放。
故另有 `sweepMapWheelLock()` 每 2 秒幂等重放一次开关状态（`boot()` 里启动，
解锁态自动空转）。两处都保留：`stripFrame` 那条负责"第一时间生效"，
定时那条负责"最终一定生效"。

**验证（`TMP/_probe_v1_wheellock.cjs`，7 项断言全绿，两页签各跑一遍）。**
真浏览器（CDP）发**真实滚轮**（页面里 `new WheelEvent` 不触发 Leaflet）：
① 锁定态：页面 `scrollY 1570→2077`、缩放动画 0 次；
② 解锁后：页面不动、缩放动画 2~3 次（`maxScale 1→8`，MW 到 64）；
③ 再锁回：回到①的行为；④ 刷新后开关仍锁定并生效；⑤ 点 Reload 后仍锁定并生效。
另外量了两态视觉与布局：按钮在工具条**最左**（顺序 `map-zoomlock → map-reload →
mapOpen`，2026-09-29「reload/openlink 放最右」那条继续成立），
锁定态中性色 / 解锁态 accent 底色（`rgba(14,116,144,.08)` + 描边加重），
窄屏（≤520px）自动收成纯图标（33px），沿用既有的 `.gb--t > span{display:none}`。
中英两态文案均实测（"缩放锁" / "Zoom lock"，切语言后 tooltip 跟着换）。

**不在本次范围。** `/olbrportal/`（MsPortal 的只读展示版，`nginx.conf:417` 另一条 location）
有同一套地图工具条，但**没有**加这把锁 —— 用户只提了 `/v1/olbrportal/`。
`MsPortal/assets/portal.js` 更是另一套实现（无 `data-act="map-*"`），无从镜像。
若要推广，三处都要各自改。


## 九之十三、2026-10-24 RAG 知识问答改经 `.20:9443` 反代（VPN 端口白名单问题）

**问题现象。** 同事在**登录 VPN 后**访问 `https://192.168.100.27:8443/`（Open WebUI 的
NOC 身份端口）稳定超时（`ERR_CONNECTION_TIMED_OUT`）；**不登 VPN** 或访问
`https://192.168.100.20/v3/olbrportal/` 正常。排查结论：**8443 不在 VPN/防火墙的
放行名单内**，不是证书、不是服务故障。

**排查中被排除的方向（都实测过，避免后人重走）。**

| 假设 | 证伪方式 | 结论 |
| --- | --- | --- |
| `.27` 服务挂了 | `curl -k https://192.168.100.27:8443/` → 200，18ms | 服务正常 |
| 网络不通 | `ping` 0% 丢包、`Test-NetConnection` `TcpTestSucceeded: True` | 三层网络通 |
| 证书链不完整 | `openssl s_client` 曾只下发 1 张；后 `.27` 补 fullchain 后为 2 张 | 是真实缺陷，但**不是超时主因** |
| 证书吊销检查 | `.20` 根证书已装进客户端 Root store | 同前，软失败不产生超时 |
| 浏览器缓存 | 换无痕窗口仍超时 | 排除 |

**关键判据。** 问题只出现在"登 VPN"这一条件下，且 `.20` 在同条件下可用 → 流量是否
进入 VPN 隧道由**端口白名单**决定，与目标主机的技术实现无关。

**方案。** 在 `.20` 的 nginx 上开独立端口 `9443`，反代到 `192.168.100.27:443`
（借道 `.20` 已放行的通道）。**不采用子路径**（如 `/rag/`）——Open WebUI **不支持
子路径部署**，实测会白屏；这是它没有 `WEBUI_URL` 式 base path 配置项的直接后果。

配置位置：`nginx\conf\portal_ports.conf` 末尾（与既有 8081-8088 网管门户同构），
**不是** `nginx.conf` 主文件——那里只 `include portal_ports.conf;`。

**三处必须与网管门户不同的写法（照抄 8081-8088 会坏）。**

1. **必须摘 `Alt-Svc`。** 上游 Caddy 下发 `Alt-Svc: h3=":443"`，浏览器学到 QUIC 直连后
   会**绕过反代直连 `.27`**，反代立即失效——且失败表现仍是"超时"，极难归因。
   网管门户没有这条是因为它们的上游不发 `Alt-Svc`。
2. **`Host` 用 `192.168.100.27` 而非 `$host`。** Open WebUI 用 Host 生成绝对跳转；
   若为 `192.168.100.20:9443`，登录后可能被导到反代外的地址。
3. **`proxy_buffering off`。** Open WebUI 逐 token 流式输出，不关缓冲会"攒齐才吐"。

**Cookie 为什么不需要 `proxy_cookie_domain`。** 上游 Cookie 形如
`token=...; Path=/; SameSite=lax`，**没有 `Domain` 属性**（host-only）。浏览器按
**当前访问 host**（`.20`）存储，行为天然正确。`proxy_cookie_domain` 只在上游**有**
domain 时才改写；此处保留该行是为防御上游未来改成带 domain（写了也无副作用，实测未触发）。

**安全约束（必读，防止后人误改）。** 上游 `/api/config` 返回
`"auth_trusted_header": true`，即 Open WebUI 认 `X-Forwarded-Email` 之类的**信任头**。
本反代**刻意不设置任何信任头**，只设 `X-Real-IP` / `X-Forwarded-For` / `X-Forwarded-Proto`。
**任何人若在此 location 内加 trusted header 做"免登录"，等于把 `.20:9443` 变成
未认证入口**，切勿。

**验证记录（2026-10-24）。**

- 本机：`https://192.168.100.20:9443/` → 200，32ms，11601 字节，与直连 `.27` 的
  Etag 一致（`94fe10f7...`）；WebSocket `/ws/socket.io/` → **101**；响应头中
  **无** `Alt-Svc`，`Via: 1.1 Caddy` 证明穿透成功。
- 同事端：**登录 VPN 状态下实测可访问**（本次方案成立的最终判据，见下条备注）。
- 80/443 未受影响。

**为什么仍保留 `.27` 直连。** 反代是"绕路"，不是根因修复。**长期正解是让网络管理员
把 `192.168.100.27:8443` 加入 VPN 白名单**，届时撤掉 9443 server 块、门户链接改回直连即可。
在那之前，9443 是可用方案；若将来 9443 也被策略收紧，**不要再换端口**（9543/9643 同理），
应回到白名单申请。

**回滚。** `cp conf\portal_ports.conf.bak_20261024_加RAG反代前 conf\portal_ports.conf`
然后 `cd D:\01_RPA\nginx-1.28.0 && .\nginx.exe -s reload`。

**遗留问题：`logs\nginx.pid` 被清空。** 本次重载时 `nginx.pid` 是 **0 字节**，导致
`-s reload` 报 `invalid PID number ""`。确认真实 master（worker 的父进程）后写回 pid
才成功。成因未查明，疑为此前某次 `-s stop` 或被计划任务拉起时未正确写入。**影响**：
`Nginx_EnsureRunning` 计划任务与手工 reload 都可能踩到。**待办**见门户 `TODO.md`。

## 九之十四、2026-10-27 `/v3/olbrportal/` 右下角问答挂件（复用 WhatsApp 机器人知识库）

**要什么。** 门户页面上直接问「告警码什么意思 / 这个单怎么样了 / 操作步骤」，答案与
WhatsApp 群里一致，不另建一套知识库、也不让浏览器直连模型。

**链路。** 浏览器（同源，带 `myapp_session`）
→ `POST /api/portal-qa/ask`（nginx `/api/` → `7038`，my_app 路由 `backend/routers/portal_qa.py`）
→ `127.0.0.1:9269`（whatsapp-kb-bot 的 `src/http-server.js`）
→ `src/answer.js:routeAnswer`（与群机器人**同一个**答题入口：查表 / 工单统计 / 单号分析 /
站点告警 / VMAX CCA / 知识库 RAG）。
9269 不常驻，由后端 `backend/services/portal/portal_qa_ctl.py` 按需拉起（详见 my_app
`docs/manual/13-operations.md` 的「网页问答助手」一节）。

**两个文件，纯增量，不改 olbr.js。**
`assets/qa-assistant.css`（只用 `--surface/--line/--t1/--b/--grad` 令牌，深浅色随 `html.dark`）与
`assets/qa-assistant.js`（IIFE，自建 FAB + 面板）。在 `index.html` 里只加一行 `link`、一行 `script`，
`script` 排在 `assets/olbr.js` **之后**。它不读 `window.OLBR_DATA`、不碰 olbr.js 的 DOM，
靠两个 `MutationObserver` 跟随页面状态：

- `<html lang>` 变化 → 重刷挂件文案（中/英由页面语言开关驱动，自身不存语言偏好）；
- `#gate` 的 `hidden` 属性变化 → 登录门打开时隐藏 FAB 并收起面板（门户未登录时不该出现问答入口）。

**为什么不让浏览器直连 9269 / 直连 `.27`。** 9269 只绑回环；模型 key 不能下发到前端；
同源还省掉 CORS 与第二个鉴权口。`clientId` 由后端拼成 `用户名#页面id`，服务端每会话留 5 轮，
同名不同浏览器不串上下文。

**已知限制（2026-10-27 实测）。** OWU 侧的 `OPENWEBUI_API_KEY` 对 `/api/v1/models`、
`/api/v1/chat/completions` 返回 403/400，网页问答实际走的是「OWU 失败 → 本地 Ollama 同款 7b」
兜底；`.27` 的 Ollama 只常驻一个模型，7b 与 `bge-m3` 换载一次 7~30 秒，知识库类问题
单次 **60~90 秒**（规则通道毫秒级）。补一个具备模型权限的 key 后自动切回 OWU，无需改代码。

### 九之十五、2026-10-28 问答挂件换 3D 机器人徽章（**不铺背景**）

**要什么。** 用户提供素材「蓝色3D聊天机器人徽章.png」，要求问答助手的图标用它，
并且**不要背景** —— 徽章之外必须是真空透明，页面底色直接透出来。

**素材本身就是透明底，不需要抠图。** 实测原图 1254×1254 RGBA：四角 α=0、
最外 12px 环带 α 最大值 **1**、从边界洪水填充得到的背景连通区占全图 **42.1%**
（= 徽章之外的真空）。所以「不要背景」不是「把背景抠掉」，而是**别再由 CSS 补一块
底板** —— 原来那两块才是背景的真正来源：

| 位置 | 改前 | 改后 |
| --- | --- | --- |
| `.qa-fab` | `background: linear-gradient(145deg, #0b245e, #123b91, #087e9b)` 实心深蓝青圆盘 + 白色描边 | `background: transparent`，只留 1px 细描边 + 投影作浮标锚点 |
| `.qa-avatar`（面板标题栏头像） | `background: #fcfcfc` 实心白底板 | `background: transparent` |

> ⚠️ 头像那块白底板**当初是有用的**：旧图标 `logo-qa-share-*.png` 是**白底方图**，
> 不铺底就会露出方形白角。换成透明 alpha 切图后，铺底反而在浅色页面上多出一块
> 灰白色方块 —— 与「不要背景」直接冲突。故一并去掉（`qa-assistant.css:118-140`）。

**资产：换成 `logo-qa-badge*.png`，旧的 7 个 `logo-qa-*.png` 一并删除。**
旧的 `logo-qa-{112,168}.png` / `logo-qa-icon-*.png` / `logo-qa-share*.png` 自
`c49942ea` 起就只有 `logo-qa-share-*` 被引用，另外 5 个是**从未被任何文件引用的
死资产**（其中 `logo-qa-share.png` 单个 1.07MB）。按 AGENTS.md 原则 10「删除优于
兼容」全部删掉，不留兼容层。

**位图怎么来的（`scripts/make_qa_badge.py`，可复现）。** 位图是二进制，git 里看不出
「这张图抠过没有」，故把处理步骤写成脚本：素材原图在用户本机 Downloads（不入库），
跑一次脚本产出三档尺寸。

1. **裁掉四周留白**：按 α>8 取外接框（阈值取 8 而非 0，保住边缘抗锯齿羽化）；
2. **补成正方形**：徽章实测 1103×1123，不是正圆，不补会在 58px 圆钮里偏；
3. **预乘 alpha 缩放**（`RGBa` 缩放再转回 `RGBA`）：直接 `Image.resize` 会把全透明
   区域的**黑色**插值进半透明边缘，缩到 112px 时表现为机器人外一圈**灰黑描边**
   （浅色底上尤其明显）—— 这是必须走预乘的原因，不是可选优化。

产物 `logo-qa-badge.png`(256) / `-112.png` / `-168.png`，三档都是真透明 alpha。

**验收（2026-10-28 实测）。** 浏览器实测 `getComputedStyle`：
`.qa-fab` 的 `background-image: none`、`background-color: rgba(0,0,0,0)`、
`border-width: 0`；`.qa-avatar` 的 `background-color: rgba(0,0,0,0)`；
两处 `<img>` 的 `naturalWidth/naturalHeight` 均为 112（srcset 2x/3x 档位正确）。
浅色与深色两套主题各截图目视核对：徽章边缘无暗边、无白角、无方形底板。

**回归**：`node --check v3/olbrportal/assets/qa-assistant.js` +
`npx tsc -p v3/olbrportal/tsconfig.json` 均通过。`v3` 是**手写静态壳**（nginx 直接
alias 发出，无构建步骤），改完刷新即生效。

## 九之十五、2026-10-28 `/v3/olbrportal/` 柱状图分档：判定改回各指标自己的阈值

**起因。** 用户反馈「`/v3/olbrportal/` 页面卡片里面的柱状图的颜色好像没有根据图例要求
显示对应的颜色」。

**结论：问题不在"颜色没对上图例"，而在**分档规则本身错了**，且**页面上根本没有对应的图例**。
两处都要改。

**一、判定：2026-10-23 写死的绝对阈值是错的。** 当时六张卡按大数字套了同一把尺子
（`<5 绿 / <20 金 / >=20 红`）。但六个指标量级差三个数量级（PMT 存量 1,700、SPMS 存量 12），
同一把尺子必然判错。实测**六张卡错了四张**：

| 指标 | 存量 | 绝对阈值判定 | 正确判定（各指标自己的阈值） | 错在哪 |
| --- | --- | --- | --- | --- |
| `alarm` | 34 | 严重 | 严重（warn 10 / crit 30） | 对 |
| `tt` | 78 | 严重 | **关注**（warn 30 / crit 80） | 错升一级 |
| `wo` | 165 | 严重 | 严重（warn 50 / crit 150） | 对 |
| `cr` | 86 | 严重 | **正常**（warn 100 / crit 250） | 错升两级 |
| `pmt` | 1,700 | 严重 | **关注**（warn 1000 / crit 2000） | 错升一级 |
| `spms` | 12 | 关注 | **正常**（warn 150 / crit 400） | 错降一级 |

**修法**：改走 `DATA.QC_TARGETS` + `qcLevel()` —— 阈值表与 `/olbrportal/`(v0)、`/MsPortal`
**完全是同一份**（`assets/olbr-data.js` 的 `QC_TARGETS`，与 `MsPortal/assets/portal.js` 逐字对应）。
⚠️ 口径来源见 `MsPortal/QC面板展示优化建议_20260922.md` §4，那张表**本就标注「待业务确认」**
（首版默认值，依据只有实测量级 + NOC 常识）—— 业务目标值到位后改这一处即可，**四处同步**
（v0 / v1 / v2 / v3 各自的 `olbr-data.js` + `MsPortal/assets/portal.js`）。
⚠️ `qcLevel()` 此前在 v3 是**死代码**（v1 摘掉等级徽章后就没有调用点了），
本次把它接回来，与 MsPortal 走同一条判定 —— 同一个数字在两个门户上给出不同结论，
比样式不一致更糟。

**二、色值：从硬编码绝对色改取全站状态色令牌。** 原值 `#006400` / `#FFD700` / `#FF0000`
是纯绝对色，有两个问题：① 不跟浅/深两套主题走（深色底上的 `#006400` 对比度仅 2.11:1，
基本看不见）；② 与全站状态色不是一套（浅色 `--ok` 是 `#0a6a52`，与 `#006400` 是两个不同的绿）。
现在三档取 `var(--ok)` / `var(--warn)` / `var(--crit)`，与 v0 徽章、MsPortal 徽章、
页面其它状态色**完全同色**，深浅两套主题自动跟随。
⚠️ 仍然刻意**不动 `--qc-accent`**：那个变量还喂着卡片边框、内发光与 hover 光晕，
整卡换色不在需求里（用户点名的只有「数字和下面的柱状图」两处）。

**三、补回图例与阈值提示。** 用户说的"图例"当时**在页面上并不存在** ——
全页唯一的图例是 Benchmark 那两条基准线（Orange / MTN），与柱状图无关。
既然颜色又变得有含义，就必须给出对照：
  · 标题行加「分档图例：正常 / 关注 / 严重」三枚色点，色点**直接取同一组令牌**，
    所以图例里看到的就是柱子上的（若这里另写一套色值，就会重演"图例画的是 A、柱子是 B"）；
  · 卡片 tooltip 加回「分级阈值：关注 ≥ N · 严重 ≥ N」（v1 摘掉它的理由是"等级分档整个不显示了，
    再把阈值挂在悬浮里，等于让用户按一个屏幕上不存在的规则去读数字"—— 该前提已不成立）。

**验收（2026-10-28 实测）。** Playwright + `getComputedStyle` 实测：
  · 分档：v3 与 v0 与 MsPortal **三者逐卡一致**（crit/warn/crit/ok/warn/ok）；
  · 图例色点与柱子 `fill` **逐档完全相等**（浅色 `rgb(10,106,82)` / `rgb(124,94,7)` / `rgb(162,32,47)`，
    深色 `rgb(11,199,140)` / `rgb(246,207,0)` / `rgb(255,92,108)`）；
  · 英文界面图例渲染为 "Level legend / OK / Watch / Critical"；
  · 窄屏 760px 图例整块折行，**无横向溢出**，且不与心跳区重叠；
  · 页面 0 个 page error。

**回归**：`node --check`（olbr.js / olbr-data.js）+ `npx tsc -p v3/olbrportal/tsconfig.json`
+ `npm run lint` + `npm run build` 均通过。`v3` 是手写静态壳，**改完刷新即生效，无需构建**。
⚠️ 只改了 `v3`；`v1` / `v2` / `olbrportal`(v0) 的分档本就正确（走 `QC_TARGETS`），未动。

## 九之十六、2026-10-29 五个团队门户（FO/BO/FLM/SMC/CXO）：**一套资产 + 一张可见性矩阵**

**起因。** 用户要求以 `/v3/olbrportal/` 为样板，另开五个只显示各自团队应看内容的门户：
`/v3/fo_portal/`、`/v3/bo_portal/`、`/v3/flm_portal/`、`/v3/smc_portal/`、`/v3/cxo_portal/`。
内容清单来自 `C:\Users\ZTEEMS\Desktop\新看板设计.xlsx`（「各团队看板内容清单」表），
按「团队列打勾 = 该团队应看」翻译成机器可读的可见性矩阵。

**结论：可行，且上游 `/v3/olbrportal/` 一行未改。** 实现上做了三个关键取舍。

### 一、五个 URL 共用一套资产，而不是五份副本

`v3/team_portal/` 一份 HTML/CSS/JS，nginx 侧五个 `location ... alias` 到同一目录：

```
/v3/fo_portal/  ─┐
/v3/bo_portal/  ─┤
/v3/flm_portal/ ─┼─→ alias →  v3/team_portal/
/v3/smc_portal/ ─┤
/v3/cxo_portal/ ─┘
```

**为什么不是五份副本。** 五份副本意味着 HTML/CSS/JS 有五个真相源：上游 `olbr.js` 修一次 bug
要手工合并五遍，漏一处就有一个团队看到旧行为；门户改一次样式要改五处 CSS。
`v3/olbrportal/assets/olbr.js` 有 37 万字符，fork 一次就是两份真相源，
后续每次上游改动都要手工合并一遍，必然漂移。

**为什么共用不会串味。** 团队判定靠 URL 前缀（`team-scope.js` 的 `detectTeam()`），
五个 location 同源共用后端 API（`/api/portal-catalog`、`/api/portal-qc/*`、
`/api/email-reports/*`），所以各门户看到的是同一份目录、同一份数据，差异**只**在可见性矩阵。

⚠️ **目录深度必须与 `/v3/olbrportal/` 一致**（同样理由见 nginx 里 v3 那条 location），
否则 `index.html` 里 `assets/xxx.js` 相对路径会指向错误目录。

⚠️ 五个 location 均带 `Cache-Control: no-cache, no-store, must-revalidate` ——
矩阵或 scope 改完后刷新即生效，不需要清 nginx 缓存。

### 二、矩阵从 `scope-map.json` 生成；`olbr.js` 用薄适配层，不 fork

```
v3/team_portal/scope-map.json  ← 唯一真相源（仓库内，可评审、可 diff）
   │  ├─ domains[].items[].excel       Excel 的 Detail 文案（匹配用）
   │  ├─ domains[].items[].urlPatterns OSS 槽位 → 门户目录条目的匹配依据
   │  └─ matrix                        当前生效的勾选矩阵
   │
   ├─ scripts/gen_team_matrix.py ──→ v3/team_portal/assets/team-matrix.js
   │                              ──→ v3/team_portal/assets/team-scope-map.js
   │     （--import-excel 可从 Excel 把勾选导回 scope-map.json；
   │      --check-excel 只跑孤儿行检测）
   │
   ├─ assets/team-scope.js（window.OLBR_SCOPE 查询引擎）
   │        └─ 运行时向 /uniplam/api/auth/team-scope 取矩阵（数据库为真相源）
   │
   └─ assets/olbr.js（team_portal 版）
        渲染点：if (SCOPE && !SCOPE.ok('qc','alarm')) return '';
```

**矩阵生成脚本。** `scripts/gen_team_matrix.py` 解析 `scope-map.json`，输出
`window.OLBR_TEAM_MATRIX`（结构 `{域键: {子键: [有勾的团队id]}}`）
与 `window.OLBR_SCOPE_MAP`（域 → 子键 → `urlPatterns`）。
团队 id 与 Excel 列名的对应：`ZTE FO Team → fo`、`ZTE BO Team → bo`、
`ZTE FLM Team → flm`、`Orange SMC → smc`、`Orange CXO → cxo`。

> ⚠️ **2026-10-30 重构后真相源已改为 `scope-map.json`**（不再是「某人桌面上的 Excel」），
> 且矩阵在运行时以**数据库**为准，`scope-map.json` 降级为默认模板。
> 详见本节之后的「六、2026-10-30 重构」。

**两个必须消解的歧义。**

  · **`SPMS` 在两个域里指两件不同的事。** Excel 的 QC 指标域有 `SPMS`（备件存量），
    Domain Dashboard 域也有 `SPMS`（视图分组）。按名字全局匹配就会张冠李戴 ——
    脚本内用 `DETAIL_BY_DOMAIN` **按域分别解析**才能唯一确定。
  · **全角/半角括号不一致。** Excel 里 `CXO View（ User/Traffic/Throughput）` 用全角，
    其它行用半角 `CXO View(User/Traffic/Throughput)`。脚本内做括号归一化后匹配。

**为什么矩阵是生成文件而不是手写 JS。** 矩阵是需求文档的机器可读形式：需求变了改
`scope-map.json`（或改 Excel 后 `--import-excel`）重跑脚本，
而不是在 JS 里手改一串团队 id。手改会在下次重跑时被静默覆盖 ——
这正是本仓库「不新增第二个真相源」的硬性约束。

**薄适配层。** `team-scope.js` 提供 `window.OLBR_SCOPE`（`ok(domain,sub)`、`subs(domain)`、
`ossSlots()`、`viewGroups()`、`mapPages()`、`qaTabs()`、`reportIds()`、`hasComplaint()` 等）。
`team_portal` 版的 `olbr.js` 里每个渲染点都是一行
`if (SCOPE && !SCOPE.ok('qc','alarm')) return '';` 形态 —— **一行判据，不 fork 逻辑**。

**矩阵缺项 = 不显示**，没有「默认全显」兜底 —— 缺一行就意味着那行没勾，不显示是唯一正确的行为。

**上游隔离。** `/v3/olbrportal/` 不引这三个文件，`window.OLBR_SCOPE` 为 null，
每个 `if (SCOPE && ...)` 都短路，上游那页行为**一行未变**
（`git status --porcelain v3/olbrportal/` 输出为空）。

### 三、Auto Report 与 Customer Complaint：两个不能靠矩阵过滤的特例

**Auto Report。** 上游那页的自动报表区是嵌入 my_app 的 iframe（不带过滤，渲染全部报告源），
无法按团队过滤；而 Excel 的 Auto-report 域是**逐条**勾选了要哪几种报告。
`assets/team-panels.js` 改为渲染一张**门户自绘表格**：查 `/api/email-reports/latest?limit=1`，
按 `source_id` 与 `SCOPE.reportIds()` 匹配过滤后再渲染，下载链接直连
`/api/email-reports/download/<source_id>/<name>`。
实测行数与 Excel 勾选数一致：FO 10 行、BO 3 行、FLM 8 行；
SMC / CXO 该域无勾选 → **整块消失**（矩阵 `report` 域对这两个团队为空）。
处置口径与其余各域一致：「这一域对这个团队完全无关」就不留空标题。

⚠️ **口径要如实说。** 这张表是**门户侧渲染**的，不是 my_app 页面截图；它复用同一个
`/api/email-reports/latest` 接口（同源、同一份数据），登录态由 Cookie 携带，
故受门户登录门保护 —— 与上游那块的行为一致。

**Customer Complaint。** 上游页面**没有**这一块（门户从未做过客户投诉入口），
它对应 my_app 的 `/myapp/?page=vmax_user_query`（VMAX CCA 投诉系统，按号码查用户与投诉根因）。
Excel 里是独立一行，故单独一块卡片式入口（`<a>` 跳页，不用 iframe ——
那是个需要输入号码的查询页，嵌进来只是个空表单，看不出能干什么）。
CXO 未勾选 → 不显示该块。

### 四、五个门户的实测可见范围（2026-10-29）

浏览器逐个打开实测，与 Excel 矩阵逐项对齐：

| 域 | FO | BO | FLM | SMC | CXO |
| --- | --- | --- | --- | --- | --- |
| QC 指标 | alarm/tt/wo/cr | alarm/cr | alarm/tt/wo/pmt/spms | alarm/tt/wo | 全部隐藏 |
| KPI | CXO 视图 + Availability | CXO 视图 + Availability | 仅 Availability | CXO 视图 + Availability | CXO 视图 + Availability |
| Benchmark | 隐藏 | 隐藏 | 隐藏 | Speedtest/Meta | Speedtest/Meta |
| Domain View | FO View | CXO View + BO View | FLM View + SP View | 隐藏 | CXO View |
| GIS Map | alarm/person/mw | 仅 mw（单页，无页签条） | alarm/person/mw | alarm/person/mw | alarm/person/mw |
| Knowledge QA | eflow/rag/assistant | eflow/rag/assistant | eflow/rag/assistant | eflow/rag/assistant | rag/assistant |
| Auto Report | 10 份 | 3 份 | 8 份 | 隐藏 | 隐藏 |
| OSS | 10 项 | 10 项 | 隐藏 | 10 项 | 隐藏 |
| Complaint | 显示 | 显示 | 显示 | 显示 | 隐藏 |
| Escalation | 显示 | 显示 | 显示 | 显示 | 显示 |
| Feedback | 显示 | 显示 | 显示 | 显示 | 显示 |

⚠️ **Benchmark 的隐藏是矩阵语义的结果，不是 bug。** Excel 里 Benchmark 域只勾了
`Speedtest` 与 `Meta`（仅 SMC / CXO），BO/FO/FLM 未勾 → 不显示。
⚠️ **OSS 的「10 项」是 Excel 的条目数**，门户目录里 Friends Link 分组有 11 条 ——
Excel 的「ZTE UME NMSCCN」对应目录里「ZTE UME NMS」+「CCN UME NMS」两条，
「UME iMonitor Screen」对应「UME iMonitor 大屏」+「OCS iMonitor Screen」两条。
`team-scope.js` 的 `OSS_SLOTS` 用 **url 片段**（`page=` / 主机名）匹配槽位，
**不匹配标题** —— 标题在门户目录里是可编辑的，模糊匹配会突然失效。

### 五、遗留与后续

  · **矩阵重新生成的入口**：`python scripts/gen_team_matrix.py`（读 `scope-map.json` → 写
    `team-matrix.js` 与 `team-scope-map.js`）。**`team-matrix.js` 勿手改**（会被静默覆盖）。
  · **`team_portal` 版 `olbr.js` 由脚本生成**：`scripts/patch_team_portal.py` 读上游
    `v3/olbrportal/assets/olbr.js`，施加 **27 处** scope 钩子，输出 `v3/team_portal/assets/olbr.js`。
    ⚠️ **上游 `olbr.js` 改动后必须重跑该脚本**，否则团队门户的钩子会与上游脱节。
    脚本有 `--check` 模式（只比对不写盘），可挂 CI；钩子原文片段找不到会**报错退出**，
    不会静默漏改。
  · **`v3/team_portal/` 已纳入 `vite.config.ts` 的 `server.watch.ignored`**
    （与 `**/olbrportal/**` 同一处理）—— 它同样是 nginx 直接 alias 的手写静态壳，
    漏在 watch 清单外会导致每次改团队门户的 `olbr.js` 都让 `/uniplam/` 整页刷新一次。
  · **`globals.d.ts` 声明了四个团队门户专用全局**
    （`OLBR_TEAM_MATRIX` / `OLBR_SCOPE_MAP` / `OLBR_SCOPE` / `OLBR_TEAM_REPORTS`）。
    上游 `v3/olbrportal/globals.d.ts` **未加**这些声明 —— 上游那页的 `window` 上
    本来就没有这些对象，加了反而是给不存在的东西发类型。

### 六、2026-10-30 重构：真相源收敛 + 覆盖度对账 + 运行时可编辑

上面那套（2026-10-29 建的）在实测中暴露了**三个结构性缺口**，本节记录它们的成因与处置。

#### 缺口一：矩阵的真相源在**别人的桌面**上，且不可编辑

`scope-map.json` 之前**不存在** —— 真相源是「某人桌面上的《新看板设计.xlsx》」。
后果：
  · 仓库里没有任何文件能回答「现在 FO 能不能看 PMT」；
  · 别人 clone 下来跑 `--import-excel` 会失败（找不到 Excel）；
  · **管理员（非开发者）根本改不了** —— 改一次要走「改 Excel → 跑脚本 → 生成 → 提交
    → 部署到服务器的文件系统」，而最后一步最容易被忘掉。

**处置：** 引入 `v3/team_portal/scope-map.json` 作为**仓库内的唯一真相源**，
它同时承担三件事：域/项的目录（Excel 文案 → 门户组件的映射）、OSS 槽位 → 目录条目的
url 片段映射、当前生效的矩阵。Excel 降级为**一个编辑器**：
`python scripts/gen_team_matrix.py --import-excel` 把 Excel 的勾选导回 JSON。

**孤儿行检测。** Excel 里新增一行内容、而映射表没跟上时，脚本此前**静默跳过** ——
门户看上去就是「那一项没显示」，没人知道是需求没配还是代码漏了。
现在 Excel 里出现 `scope-map.json` 未登记的 Detail 文案 → 打印**行号 + 文案**并以
**非零退出码**结束（`--check-excel` 只检测不写盘）。

#### 缺口二：上游新增内容会**默认漏给所有团队**（fail-open）

团队门户靠一组**手写钩子**过滤，而钩子只覆盖已知的 11 个域。
上游 `/v3/olbrportal/` 新增一个 `<section>` 时，它会**原样出现在全部五个团队门户里** ——
与「矩阵缺项 = 不显示」的既定语义正好相反。
手工发现这件事要等到「某个团队看到了不该看的内容」被投诉才知道。

**处置：块清单 + 机器对账。** 新增 `v3/team_portal/block-manifest.json` ——
上游每个内容容器与团队作用域的对应关系，并新增
`scripts/check_scope_coverage.py`：扫描上游 `index.html` 的**全部**带 id 的块，
与清单对账，**上游多出任何一个未登记的区块 → 退出码非零**。

  · 判据是「**静态出现的容器一律要登记**」，不是「被 JS 引用过的才算」——
    后者太宽松：上游新增一个 section 但 JS 还没写渲染逻辑时它不出现，
    检查会放行，而它**已经在页面上了**（空壳也是露出来的）。
  · `always`（不受矩阵控制）的块必须写 `reason` —— 那是给下一个维护者看的理由。
  · 每块登记一条 `probe`（判据的**原文片段**，如 `SCOPE.ok('qc', id)`），
    对账脚本逐条核对 —— 片段缺失 = 钩子脱节（改了上游却没重跑 patch 脚本）。
    probe 必须具体到方法调用，不能只写域名，否则两个共用一个域的块会互相顶包。
  · 本次对账顺带查出并修掉两个真实的 fail-open：**辅助入口 `#aux`** 与
    **归档区 `#arch`** 此前对五个团队全都显示，现已纳入矩阵（默认整块隐藏）。

#### 缺口三：共享资产是**手工复制**的，必然漂移

`v3/team_portal/assets/` 与 `v3/olbrportal/assets/` 的同名文件本该完全相同，
但它们是**手工复制**的 —— 于是必然漂移。

**实测（2026-10-30）：** 上游加了「团队门户」功能（`um.team*` 的 16 个 i18n 键、
`olbr.js` 里的 `UM_TEAMS` 与团队选择器），而团队门户那份 `olbr-data.js` / `olbr.js`
**还是改动前的副本** —— 团队门户的「用户管理」面板里**没有团队归属下拉框**，
管理员在团队门户上无法给账号指派团队。这类漂移肉眼极难发现（两份文件都「看起来对」），
但症状是真实的功能缺失。

**处置：共享资产改为生成。** 新增 `scripts/sync_team_assets.py`：

  | 资产 | 处置 |
  | --- | --- |
  | `olbr-data.js` / `masthead.css` / `qa-assistant.css` / `logo-*.png` | 逐字节复制 |
  | `olbr.css` | 上游 + 团队门户专有样式（纯新增，不改写既有规则） |
  | `qa-assistant.js` | 上游 + Quick Q&A 的作用域判据 |
  | `olbr.js` | 由 `patch_team_portal.py` 负责（它另有 `--check`） |
  | `index.html` | **不自动同步**（两边结构有意不同），由对账脚本的「检查 6」盯着 |

#### 运行时矩阵：数据库成为真相源，静态文件降级为默认模板

管理员现在能在**门户界面上直接勾选**（用户菜单 → 团队可见性），结果落进
`portal-auth.db` 的 `team_scope` 表（与账号数据同库，一起备份/恢复）。

  · `GET  /uniplam/api/auth/team-scope` —— 门户运行时用。**服务端已按调用者团队过滤**：
    门户不该知道别的团队勾了什么（那是信息泄露），前端也只需要一个比特。
  · `GET  /uniplam/api/auth/team-scope/admin` —— 管理界面用（完整矩阵 + 目录 + 元信息）。
  · `POST /uniplam/api/auth/team-scope` —— 保存（仅管理员）。

⚠️ **保存时清洗是 fail-closed 的。** `sanitizeMatrix` 认不得的域键/项键/团队 id 一律丢弃；
**连模板都读不到时，整份矩阵直接丢弃**（而不是照单全收）——
否则会写进一份「看着存下来了、实际永远不生效」的矩阵，
让「我明明勾了却没生效」变成查不出原因的问题。宁可这次保存报错（管理员会看到
并去修 `scope-map.json`），也不要静默存一份无效数据。
这一条由 `server/teamScopeDb.test.ts` 的
「没有模板时不认任何域」用例锁住（该用例在写实现时确实抓到了一个 fail-open）。

`scope-map.json` 降级为**默认模板**：数据库为空时用它播种一份，之后以库为准。

⚠️ **取不到矩阵时一律「什么都不显示」**，不退回静态矩阵。理由：静态矩阵可能已过期
（管理员改过了但静态文件没重新生成），拿它兜底 = 把旧权限又放出来一次，那正是权限事故。
故 `team-scope.js` 的 `ok()` 在矩阵未就绪时一律返回 `false`（fail-closed）。

⚠️ 矩阵是**异步**取的，而 `olbr.js` 的 `boot()` 同步跑完 —— 故矩阵到位后由
`team-scope.js` 派发 `olbr:scope-ready` 事件，`olbr.js` 监听后自己重画。
不用静态矩阵先画一遍再换，是为了避免用户先看到一版**可能已过期**的权限内容再消失。

### 七、提交前的机器守卫

四个检查串在 `scripts/check-team-scope.mjs` 里，已挂进 `.git/hooks/pre-commit`：

```
node scripts/check-team-scope.mjs
  ├─ patch_team_portal.py --check   团队门户 olbr.js 与上游基线一致
  ├─ gen_team_matrix.py --check     可见性矩阵与 scope-map.json 一致
  ├─ sync_team_assets.py --check    团队门户共享资产与上游一致
  └─ check_scope_coverage.py        作用域覆盖度对账
```

⚠️ 这些生成物**都在版本库里**（团队门户是静态壳，nginx 直接 alias 发它们，
不经任何构建步骤），所以「改了上游忘了重跑脚本」会**直接上线**。
钩子拦住之后跑对应脚本重新生成即可，不要用 `--no-verify` 绕过。

## 九之十七、2026-10-29 团队门户访问控制：数据模型 + 服务端闸门 + 登录后跳转

**起因。** 账号被指派到某个团队后，该账号登录 `/v3/olbrportal/` 应**自动跳到**对应的
`/v3/<team>_portal/`；且**只能**进入自己那个团队门户，越权必须被服务端拦下。
上游 `/v3/olbrportal/` 仍是**一行未改**。

**结论：四层纵深防御，最外两层在服务端（不依赖 JS）。**

```
① 数据模型      users.team          'fo'|'bo'|'flm'|'smc'|'cxo'|NULL
② 会话 Cookie   olbr_token (HttpOnly) 登录时种下，登出时清掉
③ 服务端闸门    nginx auth_request → /uniplam/api/auth/team-gate/<team>
④ 跳转          nginx auth_request → /uniplam/api/auth/team-landing（403 + X-Team-Landing）
                 + 注入的 team-gate.js（登录**那一刻**的即时跳转）
```

### 一、数据模型：账号的团队归属

`server/auth/types.ts` 新增 `TeamId`（`'fo'|'bo'|'flm'|'smc'|'cxo'`）与
`TEAM_PORTAL_PATHS`（团队 id → 门户路径的**唯一**映射），
`StoredUser` / `PublicUser` / `PageProfilePatch` 各加一个 `team?: TeamId | null`。

`server/authDb.ts` 的 `users` 表加 `team TEXT` 列。⚠️ **老库必须迁移**：
`CREATE TABLE IF NOT EXISTS` 对已存在的表是空操作，只改 schema 声明的话
新库有 `team`、老库没有，`saveUsers` 的 INSERT 会整批失败 ——
症状是「改了团队归属，保存后刷新又变回去」，且**只在老库上复现**。
故 `migrateSchema()` 查 `PRAGMA table_info(users)`，缺列就 `ALTER TABLE ADD COLUMN`
（幂等，每次启动都跑一遍）。本机实测迁移日志：
`[auth-db] 已为 users 表补加 team 列（团队归属，2026-10-29）`。

**取值语义**：`null` = 未指派 = **不跳转、且五个团队门户一律不放行**（fail-closed）。
没配置就没有团队身份，凭什么看某个团队的内容。

### 二、为什么要 Cookie 副本：让服务端在**页面导航**时也能认出用户

门户的会话 token 历来只存 **localStorage**（键 `liberia_noc_auth_v1`）。
但浏览器**直接访问一个 URL** 时不会带 localStorage 里的任何东西 ——
nginx 在处理页面请求时**看不到**登录态。若团队门户是静态文件（nginx alias 直发），
它自己的 JS 要到浏览器里跑完才知道身份，**那时内容已经发到客户端了** ——
那不是访问控制。

故登录成功时把**同一个 token** 再种一份 Cookie（`HttpOnly; SameSite=Lax; Path=/`）：
`server/auth/types.ts` 的 `setSessionCookie()` / `clearSessionCookie()` /
`readSessionToken()`（Authorization 头优先、Cookie 其次）。

⚠️ **两份是同一个 token 的两个载体，不是两份真相源。**
localStorage 那份**保留不动** —— 前端既有逻辑（`apiFetch` 附带 Authorization 头、
`viewer.html` 读同一个键）都依赖它。Cookie 由服务端种、由服务端清，前端 JS 读不到。

⚠️ **Cookie 里绝不能放团队 id。** 团队归属是**库里的属性**，管理员随时能改。
若把团队 id 也写进 Cookie，管理员改了归属而用户的旧 Cookie 还在时，
nginx 会按**过期的**团队 id 放行 —— 那正是权限事故。故 nginx 必须**回源问服务端**
「这个人现在属于哪个团队」。

### 三、服务端闸门：`auth_request` + `team-gate`

五个团队 location 各带一条闸门：

```nginx
location /v3/fo_portal/ {
    alias  ".../v3/team_portal/";
    auth_request /uniplam/api/auth/team-gate/fo;
    error_page   401 = @team_unauthorized;   # 未登录
    error_page   403 = @team_forbidden;       # 已登录但不是该团队
}
```

`GET /uniplam/api/auth/team-gate/<team>` 的判定（**fail-closed**）：

| 情形 | 状态码 | nginx 行为 |
| --- | --- | --- |
| 没有身份 | 401 | 回 401，页面引导登录 |
| 有身份、无团队归属 | 403 | 回 403 拒绝页 |
| 团队与请求的不一致 | 403 | 回 403 拒绝页 |
| 完全一致 | 200 | 放行 |
| **`role=admin`** | **200** | 放行**任何**团队门户（2026-11-02 加） |

**管理员例外（2026-11-02）**：管理员是平台的运维者，要能核对「fo 团队到底能看到
哪几项」，因此 `role=admin` 一律放行。放行**不等于**越权 —— 页面里每一项的可见性
来自 `GET /api/auth/team-scope`：管理员拿到的是**完整**矩阵，而前端 `team-scope.js`
的判据始终是 `list.indexOf(TEAM_ID) !== -1`，`TEAM_ID` 取自 URL 前缀。所以管理员在
`/v3/fo_portal/` 看到的就是 fo 那一列，在 `/v3/bo_portal/` 看到的就是 bo 那一列，
一项都不多。普通账号仍然只拿得到自己团队那一份（隔离没有被放开）。

⚠️⚠️ **为什么用路径参数（`/team-gate/fo`）而不是查询参数（`?team=fo`）**
—— 这是本机 2026-10-29 实测踩出来的坑，不是风格偏好：

nginx 的 `auth_request` 指令里写的 URI 会被当成**内部子请求的 URI**，
其中出现的 `?` **不会被当作查询串分隔符**，而是被转义进路径里。
实测（独立 nginx 实例 + 回显上游）上游收到的是：

```
auth_request /probe?team=fo  →  上游看到 url = "/probe%3Fteam=fo"
```

也就是说 `?` 变成了 `%3F`，**后端拿不到 team 参数** → 后端返回 400 →
nginx 把非 2xx 当作拒绝 → **「合法用户访问自己的团队门户」被误判成 401**。
改成路径形式后子请求 URI 是干净的 `/team-gate/fo`，后端从路径末段取团队 id。

⚠️ **这两个 nginx 端点必须放在「未登录就 401」那道闸门之前**（`routes.ts` 里
`if (!caller)` 之前），原因有两条：
  ① nginx 的 auth_request **子请求不带 Authorization 头** —— 只带原始请求的 Cookie。
     `resolveCaller` 只认 Authorization 头，若放在闸门之后，caller 恒为 null →
     一律 401 → 「已登录但团队不对」与「压根没登录」被混成同一个结果。
     故这两个端点**自己**用 `readSessionToken()` 解析身份。
  ② `/team-landing` 的语义是「无团队归属 → 200 放行；未登录 → 也 200 放行」，
     若被闸门拦成 401，nginx 会当成拒绝 → 主门户对未登录用户也 401，
     那就把「主门户是公开入口」这个既有行为改掉了（回归事故）。

### 四、跳转：服务端 302（打开页面时）+ 客户端即时跳转（登录那一刻）

**服务端 302。** `/v3/olbrportal/` 带 `auth_request /uniplam/api/auth/team-landing`。
该端点：有团队归属 → **403** + `X-Team-Landing: /v3/fo_portal/`；
无归属或未登录 → **200**（无该头）。

⚠️ **为什么「有归属」要用 403 这个反直觉的状态码。** auth_request 没有
「拒绝但带信息」的第三种状态，只有 2xx / 非 2xx。我们要表达的是
「**别在这里服务，去那边**」—— 用 403 触发 `error_page 403 = @named`，
在 named location 里 `return 302 $team_landing`（content 相位，
`$upstream_http_x_team_landing` 已就位）。若返回 2xx，nginx 直接放行，
根本不会去看响应头。

⚠️⚠️ **相位陷阱（本机实测，2026-10-29）—— 这段写法为什么长这样**

nginx 的指令分属不同相位：
  · `if` / `return` → **rewrite 相位**（最早）
  · `auth_request`  → **preaccess 相位**（靠后）

故在同一个 location 里写 `auth_request ...; if ($v) { return 302 $v; }` 是**无效的**：
`if` 在 rewrite 相位就返回了 302，`auth_request` 根本没跑，$v 永远是空 →
实测得到 200 而不是 302。正确写法：**location 里不写 return**，让请求走完完整相位链；
用 `error_page` 把上游的 403 导向 named location，在 named location 里 return 302。

**客户端即时跳转。** 上面那套只覆盖「**打开页面时**」——
而「首次登录」这条路走不到它：用户打开本页时还没有 Cookie → nginx 放行
（主门户是公开入口）→ 用户在页面上填账号密码 → **页面早已加载完毕**，
nginx 那次请求早就结束了。nginx 无法拦截页面里发出的登录请求。

故新增 `v3/team-gate.js`：包住 `window.fetch`，盯住 `POST /uniplam/api/auth/login`
的响应，响应体里带 `user.team` → `location.replace('/v3/<team>_portal/')`。
三条触发路径：① 本地已有 token（刷新/收藏夹进入）→ `GET /api/auth/me` 取 team；
② 本地无 token → 不跳（还没登录，主门户是公开入口）；③ 登录成功那一刻 → 跳。

⚠️ **`clone()` 在 Response 上，不在 Promise 上。** `rawFetch()` 返回
`Promise<Response>`，`clone` 要等 Promise 兑现后才有。写成 `p.clone()`（p 是 Promise）
→ `clone is not a function` → 静默失败，登录成功却不跳转。必须用
`.then(function (res) { res.clone().json() ... })`。

**⚠️ 上游 `/v3/olbrportal/` 一行未改。** `team-gate.js` 由 nginx 用 `sub_filter`
在**响应下发时**注入 `</head>` 前（磁盘上的 `index.html` 一个字节都没动）：

```nginx
sub_filter_once on;
sub_filter '</head>' '<script src="/v3/team-gate.js"></script></head>';
```

注入点选 `</head>` 是因为它在 `olbr.js`（`</body>` 前的 `<script>`）**之前**，
这样脚本能赶在 olbr.js 发登录请求之前把 fetch 包起来。
脚本本体放在 `v3/team-gate.js`（**不在** `v3/olbrportal/` 里 —— 那一页不许改；
**不在** `v3/team_portal/` 里 —— 那五个 location 带闸门，未登录时连脚本都取不到，
而闸门页恰恰要引导去登录）。该 location **不加** `auth_request`：
它是公开静态脚本，不含任何敏感信息；真正的访问控制在服务端，与它无关（两者不重复）。

### 五、管理界面（**三个入口都支持**）

**关键前提：三处面板改的是同一行记录。**
`/uniplam/`、`/v3/olbrportal/`、`/myapp/` 的 User Management 都调
`/uniplam/api/auth/users` 与 `/uniplam/api/auth/users/profile` ——
**同一个门户后端、同一份 `auth-data/portal-auth.db`**。
my_app 虽有独立的会话表（`portal_sessions`，见 `backend/services/portal/portal_auth.py`），
但**账号数据一律回调门户**，不落地第二份用户库。

三处面板各有独立实现，需要**同步维护**：

| 入口 | 实现文件 | 风格 |
| --- | --- | --- |
| `/uniplam/` | `src/components/UserManagementModal.tsx` | React 19 + Tailwind |
| `/v3/olbrportal/` | `v3/olbrportal/assets/olbr.js` | 原生 JS 手写面板 |
| `/myapp/` | `Task/my_app/frontend/src/components/PortalUserMenu.tsx` | React + Ant Design |

每处都加了「Team Portal / 团队门户」下拉框（`um.team` / `um.teamNone` / `um.team.<id>`，
中英两份字典都已加），提交时走 `POST /uniplam/api/auth/users/profile` 的 `team` 字段。

⚠️ **团队的「id → URL」映射在三处各有一份字面量**（后端 `server/auth/types.ts`
的 `TEAM_PORTAL_PATHS` 是唯一真相源）：
  · `src/auth/AuthContext.tsx` 的 `TEAM_PORTAL_PATHS`
  · `v3/olbrportal/assets/olbr.js` 的 `UM_TEAMS`
  · `Task/my_app/frontend/src/api.ts` 的 `TEAM_PORTAL_PATHS`
  · `v3/team-gate.js` 的 `TEAM_PORTAL`（纯静态脚本，不能 import 后端模块）
**改一处必须改其余各处。**

⚠️ **my_app 的 `landing` 字段类型曾与后端不一致**：后端存的是**对象**
`{view?, cardId?}`（`LandingTarget`），而 my_app 的 `PortalUser.landing` 声明成了
`string`。于是列表里 `{u.landing}` 把对象当子节点渲染 —— React 抛
**#31**（"Objects are not valid as a React child"）**整个页面白屏**。
2026-10-29 已修：类型改为 `PortalLandingTarget`，渲染走 `landingLabel()`，
编辑区改为「视图下拉 + 卡片 id 输入」两个字段（服务端按**整对象**替换，故一起提交）。


### 六、实测结果（2026-10-29，本机 9267 + nginx 80/443）

端到端脚本覆盖 65 项断言，**全部通过**：

| 场景 | 期望 | 实测 |
| --- | --- | --- |
| 五个团队账号登录 | 拿到 `olbr_token` Cookie，响应体带 team | ✅ |
| 带团队身份访问 `/v3/olbrportal/` | 302 → `/v3/<team>_portal/` | ✅ |
| 无团队归属 / 未登录访问主门户 | 200（不跳转） | ✅ |
| 访问**本**团队门户 | 200 | ✅ |
| 访问**他人**团队门户（20 组交叉） | 403 | ✅ |
| 未登录访问团队门户 | 401 | ✅ |
| 无团队归属账号访问团队门户 | 403 | ✅ |
| `sub_filter` 注入 | 首页含 `/v3/team-gate.js`，且在 `</head>` 前 | ✅ |
| 磁盘上的 `v3/olbrportal/index.html` | **不含** team-gate.js（未改动） | ✅ |

浏览器实测：清掉 localStorage 后在页面上登录 `team_fo` 账号 →
**自动跳到 `https://127.0.0.1/v3/fo_portal/`**；页面内 `window.OLBR_SCOPE.teamId`
为 `fo`，作用域与 Excel 矩阵一致（QC = alarm/cr/tt/wo，Domain View = FO View，
OSS = 10 项，Auto Report = 10 份）；同会话 fetch `/v3/bo_portal/` → **403** 拒绝页。

### 七、遗留与后续

  · **测试账号已删除。** 验证用的 `team_fo`/`team_bo`/…/`team_admin` 七个账号
    （口令已知）在验证结束后**立即从 `auth-data/portal-auth.db` 删除** ——
    留一个已知口令的账号在生产库是事故，不是遗留。
  · **`team-gate.js` 与后端的团队映射是两份字面量**（纯静态脚本不能 import 后端模块）。
    后端那份是 `server/auth/types.ts` 的 `TEAM_PORTAL_PATHS`（唯一真相源）；
    脚本那份在 `v3/team-gate.js` 的 `TEAM_PORTAL`。**改一处必须改另一处**。
  · **免登录旁路（开发模式）下团队门户一律 401** —— 免登录是「跳过登录」，
    不是「变成某个团队的人」。要在免登录模式下调试团队门户，正确做法是给测试账号配好 `team`。
  · **`v3/team-gate.js` 不在 `vite.config.ts` 的 `server.watch.ignored` 清单里** ——
    它在 `v3/` 根目录，不在 `v3/team_portal/` 或 `v3/olbrportal/` 里，
    故不在那两个 watch 忽略规则覆盖范围内（改它会触发一次 `/uniplam/` 整页刷新，可接受）。
  · **团队归属变更不即时踢下线。** 管理员改了某账号的 `team` 后，
    该账号**已登录的会话**在下一次访问团队门户时立刻按新归属判定
    （闸门每次都回源查库），但**主门户的 302 目标**同样每次重算 ——
    即**改归属立即生效，无需重新登录**。

### 八、三处管理入口补齐（2026-10-29 追加）

**起因**：原先只有 `/uniplam/` 能配置 Team Portal。管理员问「为什么只有这一个能调」——
根因是**三套前端各自实现了 User Management 面板**，而当时只改了 React 那套。
数据源本就是同一个（都走 `/uniplam/api/auth/*`），缺的只是控件。

本轮改动：

| 文件 | 改动 |
| --- | --- |
| `v3/olbrportal/assets/olbr.js` | 面板加团队下拉框（`UM_TEAMS` 映射 + `state.um.team` + 提交 `team` 字段 + change 事件委托） |
| `v3/olbrportal/assets/olbr-data.js` | 中英两份字典加 `um.team*` 六个键 |
| `Task/my_app/frontend/src/api.ts` | `PortalUser` 加 `team`；`landing` 类型改 `PortalLandingTarget`；`portalSetUserProfile` 的 patch 加 `team` |
| `Task/my_app/frontend/src/components/PortalUserMenu.tsx` | 面板加团队下拉框 + 表格加「团队门户」列；修 React #31 白屏 |
| `Task/my_app/frontend/src/i18n.tsx` | 中英两份字典加 `user.team*` 与 `user.landingView` / `user.landingCard` |

实测（三处面板，浏览器逐个点开确认）：

| 入口 | 下拉框选项 | 保存 | 列表显示 |
| --- | --- | --- | --- |
| `/uniplam/` | 未指派 + 5 个团队 | ✅ | — |
| `/v3/olbrportal/` | 未指派 + 5 个团队 | ✅（"Saved page setup for admin"） | — |
| `/myapp/` | 未指派 + 5 个团队 | ✅ | 表格「Team portal」列显示 `ZTE FLM Team` |

**零改动约束仍然成立**：`v3/olbrportal/index.html` 一行未动
（团队面板是 `olbr.js` 里的运行时渲染，不是页面内联）。

### 九、`/uniplam/` 补齐 Add User 与列表直改（2026-11-02 追加）

**起因**：`/uniplam/` 的页面配置面板里虽有团队下拉框，但 Add User 表单没有 Team portal 列，
存量账号改团队必须点开每行的页面配置面板 —— 管理员反馈「新建时选不了，存量改起来麻烦」。
而 `/myapp/` 的表格早有「Team portal」列（见上表），三处入口又不对齐了。

本轮改动（只动 `/uniplam/` 的 React 面板 + 建号接口，其余两处不动）：

| 文件 | 改动 |
| --- | --- |
| `src/components/UserManagementModal.tsx` | Add User 表单加团队下拉（`newTeam`，默认未指派）；用户列表加「团队门户」列，行内下拉直改即保存（`handleTeamChange` 走 `POST /users/profile` 的 `team` 字段）；表格包一层横向滚动，窄屏不挤坏 |
| `server/auth/store.ts` | `createUser` 加 `team` 参数，非法值归一为未指派（不留脏数据） |
| `server/auth/routes.ts` | `POST /users` 透传 `body.team` 给 `createUser` |
| `src/i18n.tsx` | 加 `um.teamNoneShort`（未指派/Unassigned，列表下拉用短文案）与 `um.saving`（保存中…/Saving…），中英两份字典都已加 |

行为：新建时选团队 = 建号即归属；存量行内改团队 = 改完即保存并同步页面配置面板的回显，
非法值服务端归一为未指派；与页面配置面板改的是同一字段（`team`），无第二份真相源。

### 十、可调布局的团队默认（2026-11-03 追加）

团队门户页脚工具条“设为团队默认”落到 `team_layout` 表（与账号/矩阵同库 `portal-auth.db`，
一行一团队，存清洗过的布局 JSON）。接口：`GET /team-layout[?team=|/team]` 读默认（需登录，
任何登录用户可读）；`POST /team-layout { team, layout }` 写默认（仅管理员）。
前端 `team-layout.js` 按“本地 `localStorage` → 服务端默认 → 空布局”回落；
无 SQLite / 未登录 / 没存过默认时回 null，行为与“没设过默认”一致。

**2026-12-24 高度自适应修复（`team-layout.js`）**：退役区块像素高度持久化与
`↕` 高度拖柄。旧版本把 `heights` 写成行内 `min-height`，内容因数据、字体或
缩放变矮后不会收回；SMC 实测 `kpi` 内容约 314px、旧配置却保留 668px，导致
Network Status 卡片下方出现三百多像素空白。现在 `readLocal` / `writeLocal`
会丢弃旧 `heights`（顺序、显隐等其它字段不动），`applyLayout` 清掉旧行内
`min-height`，保存团队默认也不再写高度。区块由 CSS 内容高度决定；窄屏由
既有媒体查询改为分行，因此无需维护第二份自适应尺寸表。`sanitizeLayout` 仍能
读取历史 JSON 中的 `heights` 以免管理端旧记录反序列化失败，但前端不再消费。

### 十一、团队门户「同页登录」（2026-11-04 追加）

**起因（用户原话）**：「用户访问直接在这个页面登录就行，为什么要取其他地方登录呢。」
—— 此前访问 `https://192.168.100.20/v3/bo_portal/` 得到的是一张
「401 · 未登录 / 请先登录统一门户」的拦截页，用户必须先跳到 `/uniplam/` 登录，
再自己回来。

**根因**：五个团队 location 的 `auth_request` 闸门在**内容下发前**就判定身份。
未登录 → 401 → nginx 按 `error_page 401` 回一段**内联** HTML（只有一个去 `/uniplam/` 的外链）。
而团队门户页面**自己**就有完整登录表单（`olbr.js` 的 `renderGate()`）——
闸门在页面送达前就拦了，那个表单**根本到不了浏览器**。

**解法**：把那个「到不了的表单」独立成一张静态页 `v3/team-login.html`，
由 nginx 的 `error_page 401` **内部重定向**到它（地址栏不变，用户仍停在 `/v3/bo_portal/`）。

```nginx
location /v3/bo_portal/ {
    alias         ".../v3/team_portal/";
    auth_request /uniplam/api/auth/team-gate/bo;
    error_page   401 = /v3/team-login.html;   # 未登录 → 同页登录
    error_page   403 = @team_forbidden;        # 已登录但不是该团队
}
location = /v3/team-login.html {
    alias        ".../v3/team-login.html";
    default_type text/html;
    add_header   Cache-Control "no-store" always;
}
location = /v3/team-login.js { ... }
```

⚠️ **访问控制一分未松。** 闸门原样保留（fail-closed），团队内容从未在未登录时下发过；
本页只解决「**在哪登录**」，不承担访问控制。它**不带** `auth_request`
（必须未登录时也能取到，这正是它存在的意义），且**不含任何敏感信息** —— 只有一张空表单。

⚠️ **登录接口与账号体系没有第二份。** `v3/team-login.js` 调的是
`POST /uniplam/api/auth/login` —— 与门户页**同一个**接口、**同一套**账号、
**同一个** `auth-data/portal-auth.db`。成功时服务端种下 `olbr_token` Cookie（HttpOnly），
脚本把它同时写进 `localStorage['liberia_noc_auth_v1']`（前端判「登没登录」用），
然后 `location.reload()` → 重走 `auth_request` → 这次放行。

⚠️ **登录页与 `team-gate.js` 是两件事，不要合。** `team-gate.js` 是**注入到上游
`/v3/olbrportal/` 首页**的（nginx `sub_filter`），职责是「登录成功后跳到本团队门户」；
本页的职责是「在这里登录」。两者生命周期与触发条件都不同。

⚠️ **团队 id → 门户名的映射在四处各有一份字面量**（纯静态脚本不能 import 后端模块）：
后端 `server/auth/types.ts` 的 `TEAM_PORTAL_PATHS`（唯一真相源）、
`v3/team-gate.js` 的 `TEAM_PORTAL`、`v3/team-login.js` 的 `TEAM_NAMES`、
`src/auth/AuthContext.tsx` 的 `TEAM_PORTAL_PATHS`。**改一处必须改其余各处。**

#### 实测（2026-11-04，本机独立 nginx 实例 9477 + 隔离后端 9271）

| 场景 | 期望 | 实测 |
| --- | --- | --- |
| 未登录访问 `/v3/bo_portal/` | 200 + 登录页，**不含**团队内容 | ✅ 7626 B，含 `team-login.js`，无 `olbr-data.js` |
| 带 bo 身份访问 `/v3/bo_portal/` | 200 + 团队门户 | ✅ 41976 B，含 `olbr-data.js` + `team-scope.js` |
| 带 bo 身份访问 `/v3/fo_portal/` | 403（跨团队隔离） | ✅ 403 拒绝页 |
| 经 nginx 登录后拿 Cookie 复访 | 200 + 团队门户 | ✅ |
| 浏览器实测：页内登录 → 强制改密 → 重新登录 | 停在 `/v3/bo_portal/`，最终进入团队门户 | ✅ 地址栏全程不变 |
| 浏览器实测：bo 身份访问 `/v3/fo_portal/` | 403 | ✅ |

> 验证用的测试账号（`tmp_verify_bo` / `verify_bo` / `verify_fo`）**已从
> `auth-data/portal-auth.db` 删除** —— 留一个已知口令的账号在生产库是事故，不是遗留。


## 九之十八、2026-11-05 团队门户 Domain Dashboard：卡内条目改「flex 行流」（消掉右侧大片空白）

**起因（用户原话）**：「RAN 一行，放不下折两行，目前看一行还排不满，右边有大量空白，
你有什么好的方案吗。检查其他团队门户，Domain Dashboard 也要一样的，
团队门户页面保持一致。fo/bo/flm/smc/cxo」

**根因。** 原规则（2026-11-03 加）是：

```css
#views6 .v6-grid[data-n="1"] .v6-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
}
```

CSS Grid 的**轨道数按整张列表的宽度一次性算死**（1484px 宽 → 5 条 ~289px 轨道），
与「某个专业域有几条」**无关**。于是：

| 专业域 | 条数 | 实际占用 | 右侧空白 |
| --- | --- | --- | --- |
| RAN | 5 | 1~5 号轨道，排满一行 | 0 |
| IP | 5 | 1~5 号轨道 | 0 |
| MW | 2 | 只有 1~2 号轨道 | **3 条空轨道 ≈ 870px** |
| CN | 4 | 1~4 号轨道 | 1 条 ≈ 290px |
| OCS | 2 | 只有 1~2 号轨道 | **≈ 870px** |

`auto-fit` 只在**整张网格**都没有内容的轨道上塌陷 —— RAN 占满了 5 条轨道，
所以轨道永远不会塌，MW / OCS 右侧就永远空着。**这不是「排不满」，是「轨道被别的组占了」。**

**解法：flex 行流 + `flex-grow`。**

```css
#views6 .v6-grid[data-n] .v6-list {
  display: flex; flex-flow: row wrap; gap: calc(4px * var(--v6-k)); align-content: start;
}
#views6 .v6-grid[data-n] .v6-seg-h,
#views6 .v6-grid[data-n] .v6-empty { flex: 0 0 100%; }
#views6 .v6-grid[data-n] .v6-row { flex: 1 1 280px; min-width: 0; }
#views6 .v6-grid[data-n] .v6-more { flex: 0 0 auto; align-self: center; }
```

flex 的行是**按内容断行**的，每行独立分配剩余空间：

- 段头 / 空态 `flex-basis: 100%` → 各自独占整行，且每个专业域从新行开始；
- 条目 `flex: 1 1 280px` → 同一行内**条数少的那一组也会被拉伸吃满整行**：
  MW 两条各占半行（实测 736px + 736px），零右侧空白；
  RAN 五条自然排满一行，放不下折第二行 —— 正是用户要的「RAN 放一行，不够就两行」；
- 展开按钮 `0 0 auto` → 作为普通流内项跟在末尾，不独占整行。

**为什么对所有 `data-n` 生效（不再只限单列）。** 用户要求五个团队门户「页面保持一致」。
fo / bo / cxo 是单列，flm 是双列（每列 ~739px），smc 没有 Domain Dashboard
（`scope-map.json` 里没勾任何视图列 → `viewGroups()` 返回 `[]` → `#views6` 整块隐藏）。
半宽列里条目按 280px 基准排，一行放 2 条并拉伸吃满 —— 之前是一条一条竖着堆、右侧空半列。

**上游 `/v3/olbrportal/` 一行未改。** 这条规则在 `CSS_TEAM_SUFFIX` 里，
只作用于 `v3/team_portal/assets/olbr.css`（生成物）。上游主门户六列窄卡，
本来就是竖排设计（实测 `flex-direction: column`），不适用。

⚠️ **DOM 结构不变** —— 段头与条目仍是 `.v6-list` 的直接子元素。
`team-layout.js` 的拖拽排序按「`.v6-list > .v6-row`」取键与重排，
一旦为了分组建包装层就会取不到键、排序失效。故用 CSS 解决，不动 JS。

**实测（2026-11-05，本机 `https://localhost/v3/*_portal/`）**

| 门户 | 视图列数 | 改前 | 改后 |
| --- | --- | --- | --- |
| bo | 1（BO View 分 RAN/IP/MW/CN/OCS） | MW 2 条占 291px×2，右侧空 ~870px | MW 2 条各 736px，右侧 0 |
| fo | 1（FO View 平铺 4 条） | 4 条 × 291px，右侧空 ~290px | 4 条 × 365px，右侧 0 |
| cxo | 1（CXO View 平铺 4 条） | 同上 | 4 条 × 365px，右侧 0 |
| flm | 2（FLM View / SP View） | 2 条竖排，右侧空半列 | 每列 2 条 × 359px，右侧 0 |
| smc | — | 无此块（`viewGroups()` 为空 → 整块隐藏） | 同前 |

**验证。** `node scripts/check-team-scope.mjs` 全绿（生成物与上游一致）；
`npm run lint` 通过；`node scripts/check-doc-consistency.mjs` PASS=6 FAIL=0；
`node scripts/agent-done-check.mjs --full` 全绿。


## 九之十九、2026-11-06 Domain Dashboard：卡内条目改「固定 5 列网格」（跨组列对齐）

**起因（用户原话）**：「https://localhost/v3/bo_portal/ 页面的 Domain Dashboard，
按照 5 个一行，不同的组要列对齐」。

**根因 —— 上一版（九之十八）的 flex 行流消掉了空白，但代价是列宽不稳定。**
`flex: 1 1 280px` + `flex-grow` 是**逐行**分配剩余空间的：同一段里条数不同、
不同段之间条数不同，每行的条目宽度就不同 ——

| 段 | 条数 | 11-05 版实际宽度 |
| --- | --- | --- |
| RAN | 4~5 | 每条 ~288px |
| MW | 2 | 每条 **736px** |
| OCS | 1 | 每条 **1474px**（独占整行） |

于是每段的左边界都从 0 开始、但**第二列开始一格都不齐**；跨段竖着看像被揉过。
用户要的「列对齐」正是在说这件事：不是「填满」，而是「第 N 条永远在第 N 格」。

**解法：整张 `.v6-list` 共用一个 5 列轨道模板（grid）。**

```css
#views6 .v6-grid[data-n] .v6-list {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: calc(4px * var(--v6-k));
  align-content: start;
}
/* 多列布局（flm 双列，单列约 740px）放 5 列会挤成 ~140px，退到 2 列 */
#views6 .v6-grid[data-n]:not([data-n="1"]) .v6-list { grid-template-columns: repeat(2, minmax(0, 1fr)); }
/* 段头 / 空态 / 展开按钮跨满整行，不占轨道 */
#views6 .v6-grid[data-n] .v6-seg-h,
#views6 .v6-grid[data-n] .v6-empty,
#views6 .v6-grid[data-n] .v6-more { grid-column: 1 / -1; }
#views6 .v6-grid[data-n] .v6-seg-h { margin-top: 0; }   /* 间距只由 grid gap 给 */
#views6 .v6-grid[data-n] .v6-row { min-width: 0; }
/* 编辑态：条目里有标题/链接两个输入框，296px 太窄，退回单列，编辑完自动恢复 */
#views6 .v6-grid[data-n] .v6-list:has(> .v6-row.is-ed) { grid-template-columns: minmax(0, 1fr); }
```

关键点：

- **轨道数是常量 5，与「这段有几条」无关** —— 段内第 N 条恒落在第 N 格，
  跨段自然对齐。这是 `auto-fit`（轨道数按内容算）与 `flex`（宽度按行分配）
  都给不了的语义。
- `data-n` 不再是 1~6 的等比数组，只用来区分**单列 / 多列**两个宽度档。
- 窄屏断点：≤1200px 降 3 列，≤780px 降 2 列（写在 `CSS_TEAM_SUFFIX` 里，
  不影响上游 `/v3/olbrportal/`）。
- **代价（已知且接受）**：某段最后一行不足 5 条时保留空格，不再拉伸填满 ——
  列对齐与「填满」在几何上互斥，用户这次明确选了列对齐。

**实测（2026-11-06，bo 门户，1600px 视口，`TMP/_e2e_v6_cols.py`）**

```
dataN=1  listW=1497.8
display=grid
cols=291.75px 291.766px 291.766px 291.766px 291.766px   gap=6px
列左边界（全部段落一致）：51.1 / 348.8 / 646.6 / 944.4 / 1242.1
最大行条数 = 5（RAN 4、IP 5、MW 2、CN 4、OCS 1 全部落在同一套列上）
```

截图：`TMP/_v6_cols_bo.png`。

⚠️ **DOM 结构仍然不变**（段头与条目都是 `.v6-list` 的直接子元素）——
`team-layout.js` 的拖拽排序按「`.v6-list > .v6-row`」取键，加包装层会让排序失效。

**验证。** `python scripts/sync_team_assets.py` → `--check` 一致；
`npm run check:team-scope` 4/4 全绿；`npm run check:docs` PASS=6 FAIL=0。

## 用户ID 与账号联系资料（2026-11-06 追加）

**起因（用户原话）**：「用户管理里面列数比较少……能增加一列用户ID吗，用户申请的时候可以输入ID，
和电话、邮箱等信息」。

三个字段统一叫「联系资料」：`staffId`（**业务**用户ID／工号）、`phone`、`email`。
`staffId` 与系统内部主键 `StoredUser.id` 无关，**不参与登录、不做会话凭证**，
登录名始终是 `username`；三字段一律可选，存量账号与老版本静态壳提交时不带也能正常工作。

**完整链路**：申请时填写 → 落 `registration_requests` → 管理员审批时**复制到新建账号**
→ 三个管理入口展示／补录。审批时复制这一步是旧断点（申请填了却不生效），必须保留。

| 层 | 文件 | 改动 |
| --- | --- | --- |
| 类型 | `server/auth/types.ts` | `UserContact`（三个可选字段）被 `StoredUser` / `RegistrationRequest` 继承；`PublicUser` / `PublicRequest` 对外暴露；`sanitizeContact()` 清洗去控制字符 + trim + 限长（32/32/128）；`normalizeStaffId()` 大小写不敏感比较 |
| 存储 | `server/auth/store.ts` | `assertStaffIdAvailable()` 应用层唯一性校验（账号与待审申请两侧都查，冲突抛 `staff_id_taken`）；建号 / 提交申请 / 改资料 / 审批四处接入；审批时再校验一次并排除申请自身 |
| 接口 | `server/auth/routes.ts` | `/users`、`/register-request`、`/users/profile`、`/register-requests/approve` 接收并回传字段；`staff_id_taken` 统一映射 **409** |
| 持久化 | `server/authDb.ts` | `users` 与 `registration_requests` 各加 3 个可空 TEXT 列；`migrateSchema()` 逐表 `PRAGMA table_info` 幂等补列（**老库必须补**，否则 INSERT 整批失败，症状是「保存后刷新又变回去」）；读时 `NULL` = 字段不出现 |
| 申请表单 | `src/components/LoginView.tsx`；`v3/olbrportal/assets/olbr.js` 等静态壳 | 加三个选填输入框，409 显示人话而非机器码 |
| 管理面板 | `src/components/UserManagementModal.tsx`（`/uniplam/`）；`MsPortal/assets/portal.js`、`olbrportal/assets/olbr.js`、`v3/olbrportal/assets/olbr.js`、`v3/team_portal/assets/olbr.js` | 用户列表加「用户ID」「联系方式」两列；Add User 表单加三字段；存量账号行内编辑／补录；待审申请列表展示申请人填的资料 |
| 第三入口 | `Task/my_app/frontend/src/api.ts`、`components/PortalUserMenu.tsx`、`i18n.tsx` | `PortalContact` 类型；建号与 profile patch 带三字段；列表加两列、权限面板可编辑、待审申请行展示；中英两份字典 |

⚠️ **三处管理入口必须同步维护**（见上文「五、管理界面（三个入口都支持）」）——
2026-10-29 团队归属那次就是「只改了 React 那套」翻的车。本次 `/myapp/` 侧是收尾补齐，
不是独立功能。另：`v3/team_portal/assets/olbr.js` 是 `scripts/patch_team_portal.py`
从上游生成的，改上游后必须重跑生成脚本。

**验证（2026-11-06）**：门户侧 `npm run lint` / `npm run build` / `npm test`（71 项）
/ `npm run check:i18n` / `npm run check:v3-i18n` / `npm run check:docs`（6 项）全绿；
my_app 侧 `tsc --noEmit` / `check:i18n` / vite build 全绿。`check:team-scope` 的四个 Python
子检查逐个直接执行 4/4 通过（受限 shell 里 Node `spawnSync` 起不了子进程，
`npm run` 包装层才报「找不到 python」，属环境限制）；`check:clean` 同理报 git EBUSY，
但 `git status` 核对版本库未发现被误跟踪的探针/快照文件。

另用临时数据目录做过端到端验证：JSON / SQLite **双后端**下「申请 → 审批 → 资料带出 /
工号唯一性冲突 / 清空字段 / 重开实例回读」全部通过；用 2026-09 的旧 schema 建库后启动，
`users` 与 `registration_requests` 各自动补 3 列、写入带资料账号回读一致 ——
「保存后刷新又变回去」这个老坑已排除。

## 九之十六、2026-11-10 `/v3/olbrportal/` GIS Map 增加「IP」页签

**起因。** 用户要求把 `https://localhost/myapp/?page=ipranTopo&layer=ipran` 加到
`/v3/olbrportal/` 的 GIS Map，页签名字「IP」。

**做法。** 页签仍只加在 `v3/olbrportal/assets/olbr-data.js` 的 `MAP_TABS`
（`page: 'ipranTopo'`，`qs: 'layer=ipran'`，文案键 `map.ip` = `IP`，中英同值）。
iframe 地址沿用既有的相对路径 `/myapp/?page=…&mwembed=1&embed=1`，再拼上 `qs`。
不写死 `localhost`：用 IP 打开门户时必须同源，剥离与滚轮锁才能读到内层 document。

这页是自绘 SVG，不是 Leaflet。门户给它再带 `maponly=1`（与 Person 页签同一约定）：
my_app 的 `IpranTopo` 自己只渲染网络拓扑画布，工具条 / KPI / 告警榜不画。
Open Link 会剥掉 `maponly`，新窗口仍是完整页，并保留 `layer=ipran`。
`MAP_TAB_CSS.ipranTopo` 仍是空串 —— 默认剥离样式会把没有 Leaflet 的节点藏掉，
SVG 会变成空白。缩放锁跟其它地图页签一样：默认锁住滚轮，画布右上角有 +/- / 适应。

**团队门户。** 2026-11-11 起 `scope-map.json` 的 map 域已登记 `ipranTopo`，
勾了 fo / bo / flm 三个团队（详见下一节）。上游不读矩阵，页签恒在；
smc / cxo 仍按矩阵过滤掉这一页。改 `MAP_TABS` 的 `page` 值必须同步改矩阵子键。

**改名。** `Task/my_app/backend/routers/portal_catalog.py` 的 `TAB_PAGES` 加了
`ipranTopo`。后端进程要重启后，编辑态改这个页签的名字才会落盘；不重启只影响改名，
页签本身不依赖它。

## 九之十七、2026-11-11 FO / BO / FLM 三个团队门户开放 IP / PL / Master Site 页签

**起因。** 用户要求 `/v3/fo_portal/`、`/v3/bo_portal/`、`/v3/flm_portal/` 的
GIS Map 也要 IP / PL 页签，Knowledge Q&A 也要 Master Site 页签，参考
`/v3/olbrportal/`。

**根因。** 三个页签的代码在团队门户里**早就齐了**：上游 `MAP_TABS` 与
`qaItems()` 由 `patch_team_portal.py` / `sync_team_assets.py` 同步到
`v3/team_portal/`，i18n 键 `map.ip` / `map.pl` / `qa.tabMasterSite` 也在。
缺的只是矩阵放行 —— `map-filter` 钩子按 `SCOPE.mapPages()` 过滤，
`qa-filter` 钩子按 `qa/master_site` 把 `masterSite` 置 `null`，
而 `scope-map.json` 里根本没登记这三个子键。

**做法（渲染代码零改动）。** 只改唯一真相源 `v3/team_portal/scope-map.json`：

1. `domains.map.items` 登记 `ipranTopo` / `packet_loss`（子键 = `MAP_TABS.page`），
   `domains.qa.items` 登记 `master_site`。三项在《新看板设计.xlsx》里都没有对应行，
   `excel` 留空、不参与 `--check-excel` 对账；
2. `matrix` 里三个子键各勾 `["fo","bo","flm"]`，smc / cxo 不放开；
3. 重跑 `gen_team_matrix.py` / `patch_team_portal.py` / `sync_team_assets.py`。

⚠️ **运行时矩阵以 SQLite 为准**：`teamScopeDb.load()` 只补库里缺失的键，
且 `getTemplate()` 把 scope-map.json 缓存一次、要重启 dev(9267) 才重读。
故本次直接把三个新键写进 `.20` 的 `auth-data/portal-auth.db` 的 `team_scope`
行，不重启也立即生效；`.19` 生产实例的库是独立副本，发布时**必须单独改**
（同步代码时照例排除 `auth-data/`）。

## 九之十八、2026-11-16 GIS Map「IP」页签改为 OLIB 物理图

**起因。** 用户要求 `/v3/olbrportal/` 等门户页 GIS Map 的 IP 页签，换成
`/myapp/?page=olibTopo` 的 Physical 地图，并且地图能模糊搜索站点。

**做法。** `v3/olbrportal/assets/olbr-data.js` 的 `MAP_TABS` 里，IP 页签的
`page` 从 `ipranTopo` 改为 `olibTopo`，`qs` 从 `layer=ipran` 改为 `view=physical`。
页签名仍是 `IP`（`map.ip`）。iframe 再带 `maponly=1`：my_app 的 `NetworkTopology`
只渲染物理图，左上角搜索框走 `networkTopology/siteMatch.ts`（忽略大小写与标点、
多词、错一个字母、少量漏字）。Open Link 去掉 `maponly`，新窗口是完整页并停在物理图。
`MAP_TAB_CSS.olibTopo` 是空串 —— 这页没有 Leaflet，套默认剥离样式会把 SVG 藏掉。

**团队门户。** `scope-map.json` 的 map 子键同步改成 `olibTopo`，仍只勾 fo / bo / flm。
运行时矩阵在 SQLite：`team_scope` 里补了 `map.olibTopo`（与旧的 `ipranTopo` 同一组团队）。
旧键留着无副作用。门户后端 `getTemplate()` 缓存旧模板，要等 9267 重启后，
管理界面里的项名才会从 IPRAN 换成物理图；在那之前若有人保存矩阵，
清洗逻辑可能丢掉还不在缓存模板里的 `olibTopo`。

**改名白名单。** `portal_catalog.py` 的 `TAB_PAGES` 加了 `olibTopo`，并保留 `ipranTopo`，
避免已经存过的旧改名记录在下次保存时被丢。后端不重启只影响改名落盘，页签本身不依赖它。

## 九之十九、2026-11-16 Knowledge Q&A「Master Site」页签收成「搜索 + 表格 + 导出」

**起因。** 用户要求 `/v3/olbrportal/` 的 Knowledge Q&A（Master Site 页签）里不要再出现
my_app 表浏览器自带的 `Browse Data` / `Field Profile` / `Ask AI` 三个页签 ——「直接显示表格
就行」，并把导出按钮放到**搜索框同一行的最右边**。

**做法（门户零改动，只改 my_app 前端）。** 门户 iframe 的 src 由 `qaSrc()` 统一补 `embed=1`，
一直是 `/myapp/?page=tables&table=master_site_db&embed=1`（`v3/olbrportal/assets/olbr.js`
的 `masterSiteItem()` / `qaSrc()`），所以判据沿用 my_app `TableBrowser.tsx` 的 `embedMode`：

1. `Browse Data` / `Field Profile` / `Ask AI` 三页签**整块不渲染**（`tabsPanel` 常量只在独立页
   使用）—— 字段画像与智能问答组件连挂载都没有，iframe 里少两路无用请求；
2. 工具栏在当天上午已按要求去掉，导出按钮改为渲染在搜索行右端（与工具栏那颗是同一份节点，
   格式与搜索/列筛选/排序口径不分叉）；
3. 内嵌行左右 24px、上下 16px 内边距：`.canvas iframe` 是 `inset:0`，iframe 内没有外层内边距，
   不补会把控件贴在面板的 1px 边框上。

独立页 `?page=tables` 不受影响；五个团队门户的同一页签内嵌的是同一张页面，**同时生效**。

**验收（门户实测，1440×900）。** iframe 内 `.ant-tabs-nav` 计数 0、导出按钮 1 颗、与搜索框垂直
居中（中心差 0px）、右边缘距面板右边框 24px；导出 xlsx / CSV 均能下载
（`master_site_db.xlsx` 156 KB、`.csv` 366 KB，同一批 894 行）。

## 九之二十、2026-11-16 GIS Map「PL」页签收成纯地图

**起因。** 用户要求 `/v3/olbrportal/` 的 GIS Map 里，PL 页签「只显示地图，跟其它的页签一样」。

**实测症状（改前）。** 730×858 的 iframe 里，地图卡只有 104px 高（卡头 35 + 卡体 70），
`.leaflet-container` 实测 **714×0**（地图完全看不见）；右侧「丢包分布 / 每日趋势 /
受影响站点（按区域）」三张图照旧排在下面。用户实际看到的是「一条标题 + 三个图表」。

**根因。** packet_loss 页在窄 iframe 下把「地图列 + 右图表列」排成**纵向 flex**；地图列
高度按内容算，`PL_MAP_ONLY_CSS` 原来那套 `height:100%` 链在纵向 flex 里没有确定高度，
断在卡片/卡体这一层。地图容器被压成 0 高，Leaflet 初始化时量到的也是 0。

**做法（只改门户，my_app 一行未动）。**

1. 重写 `v3/olbrportal/assets/olbr-data.js` 的 `PL_MAP_ONLY_CSS`：不再依赖 flex 高度链，
   地图卡直接用 `position:absolute; inset:0` 钉满 `main#main-content`，卡体、地图 wrapper、
   `.leaflet-container` 层层 `inset:0`；同时去掉卡头、状态/拓扑图例行、图层开关与地图
   控制行（Alarm / MW / Person 三页本来就只有画布）。选择器全部基于 `:has(.leaflet-container)`
   与直接子代，不认 class 名与具体层级深度。
2. `v3/olbrportal/assets/olbr.js` 新增 `schedulePlZoom()` / `tunePlZoom()`：page 按
   `window.innerWidth` 选档，iframe 只有 730px 时落在 zoom 6（国土仅 188×192），
   补到 8；iframe <700px 时补到 7.5（8 会把国土左右各裁约 9%）。每个 document 只补一次，
   用户之后手动缩放不被覆盖；点 Reload 重建 iframe 会重新补。同时把
   `MapControlsBridge` 摘掉的 Leaflet 默认 +/- 控件重新挂回（剥离样式藏掉了页面自己的
   「地图控制」行，不补就没有可见的缩放入口），与 Alarm / MW 左上角那颗一致。
3. `findLeafletMap()` 补了一条「从宿主 div 的 React fiber 往上爬 hook 链表」的通道：
   my_app 的 `LeafletMap` 把 `.leaflet-container` 自己 createElement 出来，该节点上
   **没有 fiber**，原实现第一行就 `return null`，导致门户拿不到 packet_loss / person
   这类自研地图页的实例（顺带让 `invalidateLeaflet` / 滚轮锁对这些页真正生效）。
   认实例时用 `_container === lc`，避免命中 StrictMode 已销毁的旧 map。

**范围。** 只对 `packet_loss` 生效；直开 `/myapp/?page=packet_loss` 仍是完整业务页。
`v3/team_portal/` 的副本由 `patch_team_portal.py` / `sync_team_assets.py` 重新生成，
FO / BO / FLM 三个团队门户的 PL 页签同步生效（smc / cxo 仍按矩阵过滤）。

**验收（无头浏览器实测）。** 1920×1080（iframe 885×858）、1600×900（730×858）、
1366×768（617×858）三档：根下除「含地图的那一块」外全部 `display:none`；可见图表数 0；
`.leaflet-container` 分别是 885×858 / 730×858 / 617×858；地图分别落 zoom 8 / 8 / 7.5，
底图、县色、站点圆点齐全。本次截图与探针均为一次性产物（`TMP/`，不入库）；
留档图 `TMP/_shot_pl_final.png`。

## 九之二十一、2026-11-17 GIS Map「Open Link」改为直开该页（MW 页签只剩地图的根因）

**报障原话。**「`https://localhost/v3/olbrportal/` 页面的 GIS Map 的 MW 页签，点击 openlink 后
`https://localhost/myapp/?page=mwRealTime&mwembed=1&embed=1&lang=en` 只有个地图了，
应该跟 `https://localhost/myapp/?page=mwRealTime` 一样」。

**根因。** `mapOpenSrc()`（`v3/olbrportal/assets/olbr.js`）只从内嵌 src 里剥掉了 `maponly=1`，
把 `mwembed` / `embed` / `gisShift` 原样带进了新窗口。这四个参数全都只描述「在门户 iframe 里
怎么显示」，进独立窗口后反而把该页本体拆掉：

| 参数 | 谁在认它 | 进独立窗口后的后果 |
| --- | --- | --- |
| `mwembed=1` | `mw_real_time.html` 的 `html.mw-embed` CSS | **本页自己的**标题栏 / KPI / 右栏 / 底栏全部 `display:none`，只剩一张地图 —— 即用户看到的症状 |
| `embed=1` | my_app `App.tsx` 的 `shellHidden` | 连 my_app 的 Header / 侧栏一起隐藏，仍不是「直开的那一页」 |
| `maponly=1` | `PersonMap.tsx::readMapOnlyMode` | Person / olibTopo 只留画布 |
| `gisShift=1` | 门户按页平移（本文件九之八 / `MAP_ZOOM_IN_BY_PAGE` 同一族开关） | Alarm 页的地图被平移 10% 右移，直开页没有这个位移 |

`mwembed` 那条是 2026-11-10 为「门户里 MW 只留地图」特意做的（见 my_app 手动 11-feature-guide），
**在 iframe 里是对的**；错的是把它当成「这一页怎么显示」的持久设置带给了新窗口。

**做法（只改门户壳，my_app 一行未动）。** `mapOpenSrc()` 改成按参数名过滤：

```js
var MAP_OPEN_DROP = { maponly: 1, mwembed: 1, embed: 1, gisShift: 1 };
// 保留 page / lang / theme 与各页自己的业务参数（如 olibTopo 的 view=physical）
```

- 保留 `lang`：与门户当前语言一致。
- 保留 `theme`：与门户当前主题一致。`theme.ts::themeFromUrl` 明确「只影响本次渲染、不写回
  localStorage」，带过去不污染用户偏好；去掉会让深色门户点开一个浅色窗。
- 口径一句话：**Open Link = 直开该页**，不是「把门户里那块 iframe 放大了看」。
- ⚠️ **将来新增「仅门户内生效」的版式参数，必须同时加进 `MAP_OPEN_DROP`**，否则又会出现
  「新窗口里少一块」的同类报障。

**实测验收（无头浏览器 + 真实点击 `#mapOpen`，1600×900）。** 五个页签的 Open Link 均不再带
内嵌参数（iframe src 一字未改）：

| 页签 | iframe src（未变） | Open Link（改后） |
| --- | --- | --- |
| Alarm | `/myapp/?page=gis&mwembed=1&embed=1&gisShift=1&lang=en` | `/myapp/?page=gis&lang=en` |
| Person | `…&page=person&mwembed=1&embed=1&maponly=1&lang=en` | `/myapp/?page=person&lang=en` |
| **MW** | `…&page=mwRealTime&mwembed=1&embed=1&lang=en` | **`/myapp/?page=mwRealTime&lang=en`** |
| Power | `…&page=ipt_power&mwembed=1&embed=1&lang=en` | `/myapp/?page=ipt_power&lang=en` |
| PL | `…&page=packet_loss&mwembed=1&embed=1&lang=en` | `/myapp/?page=packet_loss&lang=en` |

MW 弹窗内逐帧量：`html.mw-embed` 为 false；内层 `#kpis` 1555×104、`#right` 370×593、
`#topo-head` 1141×39 全部 `display:grid/flex`（改前这四项均 `none/0x0`），
主帧 Header 63px 在 —— 与直开 `/myapp/?page=mwRealTime&lang=en` 逐项一致（截图像素级同观感）。
本次探针与截图都是一次性产物（`TMP/`，不入库）。

**顺带修掉的一处「href 不跟主题」。** `#mapOpen` 的 href 是渲染时拼的，而 `setTheme()` 以前
只重设 `#mapFrame.src`、不重画工具条 —— 于是在深色门户里点开的新窗口仍是浅色
（实测：切到 dark 后 iframe.src 已有 `&theme=dark`，href 却还是没 theme）。
现在 `setTheme()` 末尾就地替换 `.map-tools`（与 `toggleMapWheelLock()` 同一做法，缩放锁
的按下态存在 `state` 里，重建不丢）。改后 dark 的 href = `…&theme=dark&lang=en`，
弹窗内 `documentElement.dataset.theme = dark`、KPI / 右栏尺寸与浅色一致。

**团队门户。** `v3/team_portal/assets/olbr.js` 由 `scripts/patch_team_portal.py` 从上游生成，
已同步重跑；`npm run check:team-scope` 的四项全部 ✓（含共享资产）。团队门户要登录才能进，
故那边只做到「生成物与上游基线逐字节一致」这一层证据，没有真点一次。

> 2026-12-07 补：MW 页签的 iframe 已改为**直连** `mw_real_time.html`（跳过 React 外壳），
> 上表「MW iframe src」与「Open Link」的实际取值以九之三十五为准；本节其余结论
> （Open Link 必须剥掉内嵌参数、theme 要跟随）仍然成立。

**本次刻意没动的。** `v1/olbrportal` / `v2/olbrportal` / `MsPortal` 三个旧壳的 Open Link 仍是
直接 `href=mapSrc()`（打开的就是内嵌地址），同样会只剩地图。那三份是历史版本，
用户报的是 `/v3/olbrportal/`，故不顺手改 —— 要改就得各自新增一份 `mapOpenSrc()`
并各自实测（三份实现不同，MsPortal 是 JS 里给 `href` 赋值）。

## 九之二十二、2026-11-17 GIS Map「IP」页签移到 Knowledge Q&A（改名 Topology）

**起因。** 用户要求 `/v3/olbrportal/` 的 GIS Map 栏不再放「IP」页签，把它的内容
（`/myapp/?page=olibTopo&view=physical` 的 OLIB 物理拓扑原图）搬进 Knowledge Q&A 栏
当页签，页签名按用户点名改为 **Topology**。

**做法（只改门户壳，my_app 一行未动）。**

- `v3/olbrportal/assets/olbr-data.js`：`MAP_TABS` 删掉 `olibTopo` 行（本栏剩五个页签）。
  `'map.ip'` 词条、`PH['share-network']` 图标、`MAP_TAB_CSS['olibTopo']` **保留**
  —— QA 栏的合成条目还在用图标，词条与空剥离样式按 `map.alarm` / `map.loss` 的
  既有约定留着，将来恢复页签不用重写。
- `v3/olbrportal/assets/olbr.js`：
  - 新增 `topologyItem()`（合成条目 `no:-9003`，url `/myapp/?page=olibTopo&view=physical`，
    icon `share-network`），与 `masterSiteItem()` 同一套「页面固定功能」口径；
  - `qaItems()` 追加第四页签 `topology`（加在末尾，默认选中仍是 eFlow，旧
    `localStorage.qatab` 不受影响）；
  - `qaSrc()` 对 `page=olibTopo` 追加 `maponly=1`（与地图栏 `mapItems()` 同一约定：
    iframe 只留物理拓扑画布、搜索框浮在图上；my_app 侧 `NetworkTopology.tsx` 的
    `readMapOnlyMode`）。条目 url 本身不带它 —— qaOpen「打开」新窗口仍是完整页；
  - 旧会话 `localStorage.maptab === 'olibTopo'` 由 `curMap()` 的兜底回落到第一页
    （Alarm），不做额外迁移。

**团队门户。** 页签搬了家，可见性**不换域**：`patch_team_portal.py` 的 `qa-filter`
钩子按矩阵 **map 域的 `olibTopo` 子键**（fo / bo / flm 勾了）放行 QA 的 `topology`
页签，不在 qa 域另立键 —— 谁原来看得到 IP，现在就看得到 Topology；smc / cxo 不变。
`map.olibTopo` 子键保留为可见性真源（map-filter 钩子已消费不到它）。生成物已重跑
`patch_team_portal.py` + `sync_team_assets.py`，四道一致性检查全 ✓。

**验收。** 两份 olbr.js / olbr-data.js `node --check` 通过；无头浏览器实测见同日记录
（GIS Map 页签条无 IP、Knowledge Q&A 出现 Topology 且内嵌物理拓扑画布）。

## 九之二十三、2026-11-20 「Topology」改名 MW Topology + 新增 Fiber Topology

**起因。** 用户要求（原话）：「`/v3/olbrportal/` 的 Knowledge Q&A 里面 topology 改为
MW Topology，并增加页签 Fiber Topology，内容为 `?page=olibTopo&view=physical` 的
Logical 的页签下的地图」；同一条要求里还有「`?page=olibTopo&view=physical` 页面去掉
backbone 这个页签」（my_app 侧，见 `apps/my_app/docs/manual/11-feature-guide.md` 8c）。
已与用户确认：**MW Topology 只改名、内容仍是那张 OLIB 物理拓扑原图**（不是
`?page=mwUmeTopology` 那张微波看板）。

**做法（门户壳）。**

- `v3/olbrportal/assets/olbr.js`：
  - `topologyItem()` → **`mwTopologyItem()`**（`no:-9003`，url 不变
    `/myapp/?page=olibTopo&view=physical`），条目标题改为 `MW Topology（物理拓扑）`；
  - 新增 **`fiberTopologyItem()`**（`no:-9004`，url `/myapp/?page=olibTopo&view=logical`，
    同样 `icon: 'share-network'`）；
  - `qaItems()` 的页签键由 `topology` 改为 `mw_topology`，并在其后追加
    `fiber_topology`；两者都**加在末尾**，默认选中仍是 eFlow。旧
    `localStorage.qatab === 'topology'` 由 `curQa()` 的既有兜底回落到 `list[0]`；
  - `qaTabLabel()` 改用 `qa.tabMwTopology` / `qa.tabFiberTopology`（键跟着显示名走，
    不留「键叫 topology、显示是 MW Topology」的第二套口径）；
  - `qaSrc()` 的 `maponly=1` 规则不变（按 `page=olibTopo` 匹配，两张图都命中）：
    iframe 里只留画布，**画哪张图由 url 的 `view=` 决定**。
- `v3/olbrportal/assets/olbr-data.js`：`qa.tabTopology` 改名为 `qa.tabMwTopology`
  （值 `MW Topology`），新增 `qa.tabFiberTopology`（值 `Fiber Topology`），中英两份字典
  同值 —— 页签名是用户点名的写法，不翻译。
- `v3/olbrportal/assets/olbr.css`：**本栏标题条改两行**（页签独占第二行），见下条「踩到的坑」。

**my_app 侧（同一需求的后半截，缺了它 Fiber 页签会"看着像改名没生效"）。**

- `NetworkTopology.tsx` 的 `maponly` 分支此前**写死物理图**，现改为认 `?view=`
  （`physical` / `logical`，非法值回落物理图）；
- 同日按用户要求**去掉「骨干示意（core）」页签**：`TopologyViewer` 新增 `views` 参数
  （缺省三档），本页只声明 `['physical','logical']`；`CoreSchematic.tsx` 与
  `CORE_NODES` / `CORE_LINKS` **不删** —— v2（`?page=olibTopo_v2`）的「骨干核心」视图
  仍在用；`?view=core` 旧链接按物理图兜底。

**踩到的坑（值得记住）。** 加第 5 个页签后，QA 栏 1600px 下的标题条实测：
标题 135 + 页签内容 571 + 工具基准 0 = 706 < 可用 732，于是 flex 判定「不用收缩」；
而 `.map-tools` 的基准是 0（吃剩余空间的弹簧），只剩 12px → 它分到 2px，
「重新加载 / Open Link」两颗按钮溢出自己的盒子、**按 DOM 顺序画在第 5 个页签上**。
无头浏览器命中测试：Fiber 页签中心点命中的是 `#qaOpen` 的图标，真实鼠标点下去
切不到该页签。修法是把本栏 `.p-head` 改成两行（页签 `flex:1 1 100%`、工具
`order:2; flex:0 0 auto`），5 个页签始终可见；**没有**改成「页签横向滚动」——
`.map-tabs` 隐藏了滚动条（`scrollbar-width:none`），鼠标用户够不着第五个页签。

> ⚠️ 同类缺陷在 GIS Map 栏**仍然存在（本次未修，属既有问题）**：该栏也是 5 个页签，
> 视口 ≤1280px 时 `.map-tools` 同样被压到 70px 左右，末页签「Packet Loss」被
> 「Open Link」压住（实测 1280px 命中 `gb gb--t`）。要修就照 QA 栏这两行 CSS 搬，
> 或把 `.map-tools` 的 flex 基准从 0 改成 `0 0 auto` 让页签条自己滚。

**团队门户。** 两个页签**同进同出**：`patch_team_portal.py` 的 `qa-filter` 钩子仍只判
矩阵 **map 域的 `olibTopo` 子键**（fo / bo / flm 勾了），命中时两个都放行、不命中时
两个都置 null（`if (!SCOPE.ok('map','olibTopo')) { mwTopo = null; fiberTopo = null; }`）。
生成物已重跑 `patch_team_portal.py` + `sync_team_assets.py`，`npm run check:team-scope`
四道全 ✓。

**验收（无头浏览器，1600×1000，`npm run build` 后）。**

| 检查 | 结果 |
| --- | --- |
| QA 页签条（5 个，名称为当时版本；2026-12-09 已改为 `TT Analysis · RAG(Q&A)`） | TT/Alarm Analysis · RAG · Master Site · **MW Topology** · **Fiber Topology**，1440/1280/1024/820 四档下**每个页签中心都命中自己**（可点） |
| MW Topology iframe | `?page=olibTopo&view=physical&embed=1&maponly=1&lang=zh`，画布内 `physical.svg` |
| Fiber Topology iframe | `?page=olibTopo&view=logical&embed=1&maponly=1&lang=zh`，画布内 `logical.svg` |
| 真实鼠标点击 | 命中 `BUTTON.tab`，`aria-selected=true`，iframe 切到逻辑图 |
| 页面 JS 报错 | 0 条 |
| `?page=olibTopo` 直链 | 视图页签只剩「原图 · 物理拓扑 / 原图 · 逻辑拓扑」两个，backbone 已下线 |


## 九之二十四、2026-11-23 `/v3/olbrportal/` 新增「关键业务」行（#keybiz）

**需求原话。**「V3 门户新建一行，位置在 Network Status 的上面，标题是『关键业务』」，
六项：VIP 站点的告警（点击进 `?page=gis`，2026-11-30 起改为 `?page=vip_gis`）/ VIP 链路（当日为占位；2026-12-01 起改为 VIP 链路状态，见九之二十六）/
VIP FTTH 的状态（占位）/ VLR Subscribers / Voice Traffic(Erl) /
Data Subscribers · 4G —— 后三项要求显示波动百分比、超过 5% 标红。

**落点。** 在 `#band` 与 `#kpi` 之间新增 `<section class="band" id="keybiz">`，
渲染入口 `renderKeybiz()`，与 `renderKpi()` 平级、互不重写对方的 innerHTML。
没有塞进 `#kpi`：两行的数据源、刷新节奏、团队可见性都不同，塞在一起会让
`renderKpi` 每次重画都连带重画关键业务行。

**数据口径（唯一真相源在 `olbr-data.js` 的 `KEYBIZ` 与 `olbr.js` 的 kbCnPoint）。**

| 卡片 | 来源 | 口径 |
| --- | --- | --- |
| VIP 站点的告警 | `/api/gis/realtime/sites`（与 GIS 地图同一份实时告警站点） | 只取 `vip_site` 为真（Y/YES/1/TRUE 归一）的站点，`rt_alarm_count` 求和；>0 时大数字与徽章标红 |
| VIP 链路的容量利用率 | —（占位，2026-12-01 起已替换，见九之二十六） | 当日：大数字 `—`、徽章「占位」、不可点（`.is-static`） |
| VIP FTTH 的状态 | —（占位） | 同上 |
| VLR Subscribers | `/api/cn-kpi-15mins/cs/overview` 的 `cs_15m_vlr` | 最新 **D0** 点为最新值；波动 =（D0 最新 − D1 同一 HH:MM）/ D1 × 100 |
| Voice Traffic(Erl) | 同上的 `cs_15m_voice` | 同上，2 位小数 |
| Data Subscribers · 4G | `/api/cn-kpi-15mins/ps/overview` 的 `ps_15m_data_subs_4g` | 同上，0 位小数 |

- **为什么锚「昨日同一时刻」**：15 分钟点在一天内有 96 个，相邻两点的抖动主要是
  采样噪声；同钟点对比才回答「今天这个时段比昨天这个时段如何」，也与 my_app
  `?page=cs_cn_kpi_15mins` / `?page=ps_cn_kpi_15mins` 把 D0/D1/D7 叠在同一根
  时刻轴上的读法一致。D1 缺那一格时退到该时刻之前最近的一格，实际对比时刻
  写在卡片 tooltip 里。
- **±5% 只染百分比**，不染大数字：大数字是量级，本次要判断的对象是波动。
- **VIP 告警为什么取全量再前端归一**：`?vip_site=Y` 比的是 `master_site_db` 的
  原始值（当前 Y/N），值域一旦变成 Yes/1 会静默回 0，卡片就成了「永远没有
  VIP 告警」；前端归一后判真与 GIS 地图的站点集合同源。

**刷新节奏。** VIP 告警跟 QC 告警那一档（5 分钟）；三条 15 分钟指标单独
15 分钟一档（`KEYBIZ_CN_MIN`，偏移 `KEYBIZ_CN_OFFSET=120s` 留落库时间），
不搭 5 分钟档以免白拉同一批数据。

**团队门户。** `#keybiz` 同时写进 `v3/team_portal/index.html`，可见性按 **kpi 域整体**
（`window.OLBR_SCOPE.ok('kpi')`，与 `wantCxortGroup` 同一写法，不引用 patch 注入的
`SCOPE` 变量）；矩阵里没有任何 kpi 子项时整行不显示。相关配套：
`block-manifest.json` 登记 `keybiz`（dom=kpi，probe `s.ok('kpi')`）、
`patch_team_portal.py` 的 `scope-refresh` 钩子补调 `loadKeybiz()`、
`team-layout.js` 的 `BLOCKS` 加 `keybiz` 并为老布局补位（否则会排到页尾）。

**登录闸门漏藏（2026-11-23 同日修复）。** 首版上线后用户报「登录界面也能看到关键业务」。
两个原因叠加：
1. `mainLocked()` 的静态清单里没有 `#keybiz`（它列举的是原版区块），登录时根本没被藏；
2. 即便加进清单也不够 —— `renderKeybiz()` 每次异步渲染都会写 `box.hidden = false`，
   把 `mainLocked(true)` 刚设上的 hidden 又解掉。

修法：`#keybiz` 进 `mainLocked()` 清单；`mainLocked()` 额外记 `state.mainLocked`
（让「锁定」成为渲染函数能读到的状态，而不是一次性的 DOM 赋值）；`renderKeybiz()`
每次按 `state.mainLocked` + `kbWantRow()` 重算 hidden（内容照常生成，解锁时直接是骨架屏）；
`mainLocked(false)` 末尾补调 `renderKeybiz()`（`closeGate()` 只调解锁、不调 `render()`，
不补这一下取消登录后要等下一次数据刷新才回来）。`patch_team_portal.py` 的
`mainlocked-complaint` 钩子同步加 `#keybiz`，团队门户同样不会漏。
**实测**：未登录（拦截 `/api/auth/me`）/ 已登录主动开门户 / 登出后 `#keybiz` 均 `hidden=true`；
取消闸门与登录后恢复显示；0 条 JS 报错。

**回归（无头浏览器，真实页面 `https://localhost/v3/olbrportal/`）。**

| 检查 | 结果 |
| --- | --- |
| 区块位置 | `#keybiz` 在 `#kpi` 之上（`aboveNetwork=true`） |
| 卡片数 / 列数 | 6 张；1680/1200/390 三档分别 6 / 3 / 2 列 |
| 数据卡 | VLR / Voice / Data 均显示最新值与波动；Voice +31.8%（>5%）徽章为 `is-hot` 红 |
| 占位卡 | VIP 链路 / VIP FTTH 大数字 `—`、徽章「占位」、`cursor:default` |
| 文本截断 | 三档尺寸 + 英文界面下卡名 / 数值 / 口径行 / 页脚均无省略号；页面无横向溢出 |
| JS 报错 / 控制台错误 | 0 条 |
| 守卫 | `npm run check:team-scope`（4 项）、`npm run check:i18n`、`npm run check:docs`、`npm run lint` 全通过 |

**改动文件。** `v3/olbrportal/{index.html,assets/olbr.js,assets/olbr-data.js,assets/olbr.css}`；
`v3/team_portal/{index.html,assets/olbr.js,assets/olbr-data.js,assets/olbr.css,assets/team-layout.js,block-manifest.json}`；
`scripts/patch_team_portal.py`（钩子同步）。占位两卡的后续数据源接入时，只改
`KEYBIZ` 的 kind 与取数函数即可，卡片外壳与布局无需改动。

## 九之二十五、2026-11-30 「关键业务」VIP 告警卡改为下钻进 VIP 站点地图（`?page=vip_gis`）

**需求原话。**「/v3/olbrportal/ 页面的 Key Business 里面的 VIP site alarm 点击后跳转到
`/myapp/?page=gis&lang=en`，能不能新建一个页面 `/myapp/?page=vip_gis`，里面全部是 VIP 站点
过滤后的结果。」

**门户侧改了什么（三处副本一起改，`check:team-scope` 会比对）。**

| 文件 | 改动 |
| --- | --- |
| `v3/olbrportal/assets/olbr-data.js`、`v4/olbrportal/assets/olbr-data.js` | `KEYBIZ` 里 `{id:'vip'}` 的 `page` 由 `'gis'` 改为 `'vip_gis'`；新增 `keybiz.vipMap`（中「VIP 站点地图」/ 英「VIP site map」）；`keybiz.vipTip` 的中英文案改为「点击打开 VIP 站点地图（只显示 VIP 站点）」 |
| `v3/olbrportal/assets/olbr.js`、`v4/olbrportal/assets/olbr.js` | `kbVipCard()` 的 tooltip 用 `keybiz.vipMap` 代替 `keybiz.drillGis`；页脚「下钻」格由 `GIS` 改为 `VIP`（卡片上的字与真实落点不能再对不上） |
| `v3/team_portal/assets/*` | 由 `scripts/sync_team_assets.py` + `scripts/patch_team_portal.py` 从 v3 重新生成，不手改 |

**my_app 侧。** 新增页面键 `vip_gis`（`App.tsx` 的 `PageKey` / `VALID_PAGES` / `PAGE_META` /
`DEFAULT_GROUPS` 的 `grp_network`（排在 `gis` 之后）/ `AR_PAGE_DEFAULTS`（300s）/ 路由
`<GISMap vipOnly />`），复用 GIS 地图组件。**过滤发生在取数入口**（`loadSites` 的 `setSites`
之前）：`/api/gis/sites` 的全量响应按 `pages/gismap/types.ts::isVipSite()` 收窄到
`vip_site` 归一化为真（`Y` / `YES` / `1` / `TRUE`）的站点 —— 与门户 `kbIsVip` 同口径，
因为下游所有派生量（统计卡、图例、县块、排名、抽屉、导出）都从 `sites` 派生，收窄一次即全页一致。
没有给后端加 `vip_only` 参数：站点表本来就要全量取回算 TT/WO/历史告警，加参数省不下带宽，
却要重启生产后端（7038 常驻进程）。

**页面上的标识。** 工具栏「站点总数」旁一枚紫色「仅 VIP 站点」Tag（状态常驻）；顶部一条默认收起的
「VIP 站点口径说明」（`CalcChainNote`，属「怎么算的」→ 收起）；高级筛选里去掉「VIP 站点」这一档
（范围已固定，留着只会让人选 `N` 得到空地图）；一条 VIP 站都取不到时顶部常驻黄色提示
（`vip_site` 列缺失 / 取值域变化，属「算不全」→ 常驻）。

**顺带修的口径分叉。** `siteLegendKey()` 原来把 VIP 判定写成 `vip_site === 'Y' || 'Yes'`，
与门户 `kbIsVip`（还认 `1` / `TRUE`）不一致；现统一走 `isVipSite()`，图例紫色分档与专页取数
不会各判一套。

**验证。** `cd apps/my_app && python tests/test_doc_consistency.py`（18 用例全过，页面数 99 /
页面指南 82）；`cd apps/my_app/frontend && npm run check:i18n`、`npx tsc --noEmit`、`npm run docs`、
`npm run build`；`cd apps/portal && node scripts/check-team-scope.mjs`（4 项）、
`node scripts/check-v3-team-i18n.mjs`、`node scripts/check-doc-consistency.mjs`。

**改动文件。** `v3/olbrportal/{index.html,assets/olbr.js,assets/olbr-data.js}`、
`v4/olbrportal/{index.html,assets/olbr.js,assets/olbr-data.js}`、`v3/team_portal/assets/*`（生成物）；
my_app：`frontend/src/{App.tsx,i18n.tsx}`、`frontend/src/pages/{GISMap.tsx,pages/gismap/types.ts}`、
`frontend/src/pages/helpContent.ts`、`docs/manual/{01-overview,11-feature-guide,README,15-user-help*}.md`、
`frontend/public/manual.html`（生成物）。

## 九之二十六、2026-12-01 「关键业务」VIP 链路卡改为 VIP Link Status

**需求。** Key Business 里的 VIP Link Capacity Utilization 改名为 VIP Link Status，
点击打开 `/myapp/?page=prtg_links&view=key`（与本机 `https://localhost/myapp/?page=prtg_links&view=key` 同一页）。
卡面要能看到当前有多少条链路，以及跟上一个时间粒度相比、持续波动超过 20% 的链路数。

**口径在后端，不在门户里重算。** `backend/services/prtg/key_link.py` 的 `assemble_key_link()`
在原有 `count`（地图 control1 上的流量图条数，即当前链路数）之外增加 `swing`：

| 字段 | 含义 |
| --- | --- |
| `grain_seconds` | 60，与 Key Link 页 historicdata 的 avg 相同 |
| `threshold_pct` | 20。严格大于才算，正好 20% 不算 |
| `sustained_steps` | 3。最近连续 3 步都超过阈值才算「持续」 |
| `sustained_count` | 持续波动的链路数 |
| `latest_count` | 只有最新一跳超过 20% 的链路数（单步尖峰也在这里） |
| `uncompared` | 没有可对比的上一粒度（缺桶、上一格为 0、或没有采样） |
| `latest_at` | 各链路最新 Traffic In 样本里最晚的那个时刻 |
| `series` | `in`。只看 Traffic In，与 Key Link 页 Min/Max 同一条曲线 |

缺桶的判定是相邻两点间隔超过 1.5 个粒度。上一格为 0 时不算百分比，连续被打断。
两小时窗口里更早的尖峰不算，只看现在还在抖。

**卡面。** 大数字是当前链路数，不因波动染红。徽章在 `sustained_count > 0` 时为红色
「N 条持续波动 >20%」，否则为绿色「未持续超过 20%」。页脚三格：持续波动（连续步数）、
最新一跳（相对上一分钟）、下钻 Key。取不到 `swing` 时大数字是 `—`，不补 0。
采样时刻按 UTC 字段显示，与 Key Link 页同一条，避免浏览器再挪一次时区。

**跳转。** 相对路径 `/myapp/?page=prtg_links&view=key`，再带门户既有的 `&lang=`。
不写死 `https://localhost`，生产主机不是 localhost。

**刷新。** 跟 VIP 告警的 5 分钟档，不进首屏那条 15 分钟查询。每次取数要向 PRTG 拉
整张地图 2 小时历史，服务端缓存 60 秒，按 1 分钟粒度去打会把上游打穿。

**改动文件。** `apps/my_app/backend/services/prtg/key_link.py`、`apps/my_app/tests/test_prtg_key_link.py`；
`v3/olbrportal/{index.html,assets/olbr.js,assets/olbr-data.js,assets/olbr.css}`；
`v3/team_portal/assets/*` 由 `sync_team_assets.py` + `patch_team_portal.py` 重新生成，不手改。
VIP FTTH 仍是占位。

## 九之二十七、2026-12-02 GIS Map 的 Alarm 页签改用实时告警地图

**需求。** `/v3/olbrportal/` 的 GIS Map 使用 `/myapp/?page=realtime_alarm` 的地图，
而不是原来的 `/myapp/?page=gis`（同一组件的 `mode='all'`）。

**做法。** 页签 id 仍是 `gis`（团队矩阵子键、改名记录、`olbr.maptab` 都认它）。
`MAP_TABS` 增加 `embedPage: 'realtime_alarm'`，`mapItems()` 的 iframe `?page=` 取它。
Open Link 剥掉 `mwembed` / `embed` / `gisShift` 后打开的就是实时告警完整页。
直开 `?page=gis` 不变。

实时告警页在 my_app 里是「左统计列 + 右地图」。门户只要地图：`MAP_TAB_CSS.realtime_alarm`
在共用剥离样式上再藏掉不含 Leaflet 的那一列。这份 CSS 只注入门户 iframe。

**改动文件。** `v3/olbrportal/assets/olbr-data.js`、`v3/olbrportal/assets/olbr.js`；
`v3/team_portal/assets/*` 由 `sync_team_assets.py` 重新生成，不手改。

## 九之二十八、2026-12-02 Knowledge Q&A 地图页签增加「滚轮缩放锁」

**需求（用户原话）。** 「Knowledge Q&A 里面有地图页签也添加个锁吧，参考 GIS Map 的锁」。

**范围。** 本栏五个页签里只有 **MW Topology / Fiber Topology** 是地图：两者都内嵌
`/myapp/?page=olibTopo`（物理图 / 逻辑图，`TopologyViewer` 把滚轮当缩放用）。
锁按钮只在这两个页签出现 —— O&A（跨域 RAG）与 Master Site（表格）上没有可作用的
对象，放上去就是一颗点了没反应的死按钮。

**做法。** 复用九之十二那套 `applyMapWheelLock` 拦截实现，新增的只有接线与锁态：
- 锁态 `state.qaWheelLock`，持久化到 `olbr.qawheellock`，**默认锁定**；
  **不**复用 `state.mapWheelLock` —— 两栏看的是两类图，共用一项会"锁地图顺手把拓扑也锁了"。
- 工具条抽出 `qaToolsHtml(cur)`（切页签整块重画、切锁只换这一小段，与 `mapToolsHtml()` 同构）。
- 施加时机：骨架渲染 + iframe `load`（`armQaWheelLock`），QA 栏不跑 `stripFrame`，
  所以没有 0/1.4/3.4s 那三拍；`load` 覆盖切页签 / 刷新 / 主题重设 src 三种重建。
- **监听器改为读 document 上的 `__olbrWheelLocked`**（每次 `applyMapWheelLock` 写入），
  不再直接读 `state.mapWheelLock` —— 否则两栏的锁会串成一个。
- my_app 侧零改动：滚轮监听在 `TopologyViewer` 的 React 里，门户改不到；
  在同源 iframe 的 document 上 capture 拦截是既有 GIS Map 锁验证过的路子。

**验证（`TMP/_probe_qa_lock*.py`，真浏览器 + 真实滚轮，2026-12-02）。** ① 默认页签
无锁按钮；② 切到 MW Topology 后锁按钮出现、`aria-pressed=true`、内层
`data-olbr-wheel-lock=1`；③ 锁定态滚轮：外层 `scrollY 1939→2339`（页面照常下滑）；
④ 解锁后同一位置滚轮：外层不动（内层消费，缩放生效）；⑤ 点锁两态图标 / title /
aria 同步切换；⑥ 切回 O&A 按钮消失；⑦ 刷新后仍保持锁定。

**团队门户。** `v3/team_portal/assets/*` 由 `patch_team_portal.py` / `sync_team_assets.py`
重新生成，`npm run check:team-scope` 已通过；不手改。

## 九之二十九、2026-12-02 「关键业务」VIP 告警卡无告警时徽章改为「无告警 / No Alarm」

**需求（用户原话）。** 「/v3/olbrportal/ 里面的 Key Business 的 VIP site alarm 如果没有告警就是
'No Alarm'，不用显示 'No VIP Alarm'」。

**改动。** 只动文案，不动取数与判定：`kbVipCard()` 在 `alarms === 0` 时仍走
`keybiz.vipClear` 那枚 `is-ok` 徽章，只是字典值
中「无 VIP 告警」→「无告警」、英「No VIP alarms」→「No Alarm」——
卡片标题本身已经是 VIP Site Alarms，徽章不必再重复 VIP。`alarms > 0` 时的
「{n} 个告警站点」不受影响。

**波及副本。** `v3/olbrportal/assets/olbr-data.js` 为唯一手改处；
`v3/team_portal/assets/*` 由 `scripts/sync_team_assets.py` 重新生成（不手改），
`node scripts/check-team-scope.mjs` 通过。v4 是切换前旧线，本次未动。

## 九之三十、2026-12-03 Knowledge Q&A：Reload 只留图标，缩放锁常驻但对地图生效

**需求（用户原话）。** 「Knowledge Q&A 的 reload 只显示图标，不要备注说明，参考 GIS Map。
Knowledge Q&A 添加个锁，是对地图生效。同样的参考 GIS Map」。

**Reload。** `qaToolsHtml()` 里的刷新按钮去掉可见文字 `<span>`，与 GIS Map 的
`map-reload` 一样只留箭头图标；`title` 与 `aria-label` 仍用 `map.reload`，
读屏不会只剩「按钮」。Open Link 当时仍带文字（2026-12-08 已一并改成纯图标，
见九之三十六）。纯图标的左右间距写在
`#qaSlot .map-tools [data-act="qa-reload"]`，与缩放锁、GIS Map 那两颗同一档。

**锁。** 按钮改成常驻在 Knowledge Q&A 工具条（不再只在 MW / Fiber Topology 出现），
外观与 GIS Map 的缩放锁相同：纯图标、锁定/解锁两态、同一组 `map.zoomlock*` 文案。
拦截范围不变，仍然只对带 `mapTab` 的页签施加（`applyQaWheelLock` 在非地图页签直接返回），
所以在 O&A / Master Site 上点锁只改记忆态，切到拓扑页签才拦住滚轮。
另外把 QA 地图页签接进 GIS Map 那条 2 秒补施加（`sweepQaWheelLock`），
避免「按钮已锁定、拓扑图滚轮照样缩放」。

**团队门户。** `v3/team_portal/assets/*` 由 `patch_team_portal.py` / `sync_team_assets.py`
重新生成，不手改。

## 九之三十一、2026-12-03 「关键业务」改为五张卡（去 VLR/Voice/Data，加 5G，VIP FTTH→DWDM，新增 IPCORE）

**需求（用户原话）。**「/v3/olbrportal/ 页面的 Key Business：1，去掉卡片
VLR Subscribers/Voice Traffic(Erl)/Data Subscribers - 4G。2，在 VIP site alarm
的右边添加卡片显示 5G 站点数据和当前告警数。5G 告警统计项目里面有。
3，vip ftth 这个卡片改为 DWDM。4，新增一个 IPCORE 卡片占位」。

**结果。** `#keybiz` 从六卡改为五卡，顺序：
VIP 站点的告警 → 5G 站点 → VIP 链路状态 → DWDM（占位）→ IPCORE（占位）。
VLR / Voice / Data 三张 15 分钟卡与它们的整套取数（`loadKeybizCn`、
`kbCnPoint` / `kbCnMap` / `kbCnCard` / `kbPctText`、`KEYBIZ_CN_MIN` /
`KEYBIZ_CN_OFFSET`、`keybiz.cnTip` / `boardCs` / `boardPs` 等字典）一并删除，
不保留兼容分支（AGENTS.md 第三节第 10 条）。

**5G 卡的数据源（两路，互不相加）。**

| 数字 | 来源 | 判据 |
| --- | --- | --- |
| 大数字：5G 站点数 | `GET /api/tables/cm_site_summary/data` 的 `total` | `col_filters: {Tech: {op:'equals', value:'5G'}}`；实测 34 |
| 徽章 / 页脚：当前 5G 告警数 | `GET /api/tables/realtime_alarm/data` 的 `total` | `col_filters: {restypename: {op:'contains', value:'GNODEB'}}`；与 5G 派单任务的 `restype=zte.ran.gnodeb` 同一口径 |

两次请求都带 `page_size=1`，只读 `total`，不拉全表；同一张卡上的两个数
必须一起成功，任一失败整卡沿用上一次的值并在行内报错（避免出现
「新的站点数 + 旧的告警数」）。**刻意不把两个数拼成「5G 告警站点」**：
站点数回答「网络里有多少 5G 站」，告警数回答「现在有多少条 5G 告警」，
不是同一集合的分子/分母。卡面大数字是站点数，告警数放在徽章与页脚；
告警 > 0 时只染「当前告警」那一格，不染站点数。

**下钻。** 5G 卡进 `/myapp/?page=alarm`（告警看板，5G 告警统计所在页）；
VIP 卡仍进 `?page=vip_gis`；VIP 链路仍进 `?page=prtg_links&view=key`。
DWDM / IPCORE 本次只占位，`is-static`、无 href（2026-12-05 已改为可下钻，
见九之三十二）。

**布局。** `.qc-grid` 出厂是六列，五张卡会在最右空一格；在 `olbr.css`
用 `#keybiz .qc-grid` 单独收到五列，并在 1200px / 760px 两档用同样带
`#keybiz` 的规则覆盖回 3 / 2 列（否则会被通用 `.qc-grid` 媒体规则压回 6 列）。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr-data.js`：`KEYBIZ` 五条、中英字典、
  删除 15 分钟相关键与导出；
- `apps/portal/v3/olbrportal/assets/olbr.js`：`state.keybiz` 改三路、
  `kb5gCard` / `loadKeybiz5g` / `kbTableTotal`、删除 `loadKeybizCn` 等；
  5G 与 VIP / 链路同挂 5 分钟档（`qcLoopAlarm` / `startHeavy`）；
- `apps/portal/v3/olbrportal/assets/olbr.css`：五列布局、`.kb-alarms.is-hot`；
- `apps/portal/v3/olbrportal/index.html`：容器注释；
- `apps/portal/v3/team_portal/assets/*`：由 `sync_team_assets.py` +
  `patch_team_portal.py` 重新生成，不手改；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-03，真浏览器 1600×1000）。** Playwright 打开
`https://localhost/v3/olbrportal/`，等取数完成后实测：`#keybiz .qc-grid`
恰好 5 个子项、`grid-template-columns` 为 5 列；卡片依次为
「VIP 站点的告警 / 5G 站点 / VIP 链路状态 / DWDM / IPCORE」；
5G 卡大数字 34、页脚「5G 站点 34 个 / 当前告警 0 条 / 下钻 5G 告警看板」、
徽章「无告警」；DWDM 与 IPCORE 均为「占位 / 下钻暂无数据」。
`node --check` 两份 JS 通过。**没有改后端、没有重启生产服务**：
5G 卡只调用既有只读接口。v4 是切换前旧线，本次未动。

## 九之三十二、2026-12-05 「关键业务」DWDM 卡下钻 Weathermap、IPCORE 卡下钻 NMS 拓扑

**需求（用户原话）。**「`/v3/olbrportal/` 的关键业务的 DWDM 卡片点击后打开
`http://localhost/myapp/?page=ipranTopo&view=weathermap&source=all&layer=dwdm`，
IPCORE 卡片点击后打开 `...&layer=ipcore`」；
同日追加：「IP CORE 的用这个 `layer=ipcore&lang=zh&layout=nms`」。

**结果。** 两张卡从 `kind='placeholder'`（`is-static`、无 href）改为
`kind='topo'`，由新函数 `kbTopoCard` 渲染成 `<a target="_blank">`：

| 卡 | 点开后打开 |
| --- | --- |
| DWDM | `/myapp/?page=ipranTopo&view=weathermap&source=all&layer=dwdm` |
| IPCORE | `/myapp/?page=ipranTopo&layer=ipcore&lang=zh&layout=nms` |

链接由 `kbPageHref(spec)` 统一拼：DWDM 是 `page` → `view` → `source` → `layer`，
IPCORE 是 `page` → `layer`；末尾照旧 `langQs()` 带 `&lang=zh|en`（与 VIP / 5G /
Key Link 三张卡同一条，语言选择显式交给 my_app），IPCORE 再把 `layout=nms`
接在 `lang` 之后。`source=all` 只在 DWDM 的 Weathermap 深链上保留，**原样透传**，
门户不解释也不重写。my_app 的 `IpranTopo` 本来就读 URL 的 `view` / `layer` 做深链
（`isLayerKey` 白名单：`ipran|ipcore|metro|dwdm`），2026-12-05 的在途改动又让
`layout=nms|geo|tier` 可深链 —— 但 `layout` 初始化的是拓扑视图的 `layoutKey`，
Weathermap 用的是独立的 `wmLayout`（默认 `force`）。所以 **IPCORE 走 NMS 拓扑
视图、不再带 `view=weathermap`**：否则 `layout=nms` 在 Weathermap 里不生效，
要等点「返回拓扑」才看到 NMS 布局。这一点 2026-12-05 与用户确认过。

**卡面。** 门户不为这两张卡取数（层内网元/链路统计只在 my_app 里看，
门户再打一次 UME 是重复负载）。所以大数字保持 `—`（取不到不写 0，
与门户其余卡同一条），口径行分别写「点击打开 Weathermap 流量视图」/
「点击打开 NMS 拓扑视图」，徽章 `Weathermap` / `NMS 拓扑`，页脚
「拓扑层 / DWDM|IPCORE / UME」+「下钻 / 打开 / Weathermap|NMS 拓扑」。
`kbPlaceholderCard` 保留为未知 kind 的兜底，不再被这两张卡命中。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr-data.js`：`KEYBIZ` 两条改 `kind:'topo'`
  并加 `source` / `layer` / `layout` / `tipKey` / `viewKey` / `asofKey`；
  中英字典改 `keybiz.sub` 与两条 Tip，新增 `keybiz.topoAsOf` /
  `topoNmsAsOf` / `topoLayer` / `topoSource` / `weathermap` / `nmsView` / `open`；
- `apps/portal/v3/olbrportal/assets/olbr.js`：`kbPageHref` 支持 `source` / `layer` /
  `layout`，新增 `kbTopoCard`，`kbCardFor` 注册 `kind==='topo'`；
- `apps/portal/v3/olbrportal/assets/olbr.css`：只改注释（`is-static` 规则保留，
  给无下钻的兜底卡用）；
- `apps/portal/v3/olbrportal/index.html`：容器注释；
- `apps/portal/v3/team_portal/assets/*`：由 `sync_team_assets.py` +
  `patch_team_portal.py` 重新生成，不手改；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-05，真浏览器 1600×1000，Playwright；生产 80/443）。**
- `/v3/olbrportal/` 的 `#keybiz` 仍是五卡；DWDM / IPCORE 卡各 1 个 `<a>`，
  href 分别为 `...&source=all&layer=dwdm&lang=zh` /
  `...&layer=ipcore&lang=zh&layout=nms`；实点两卡各弹新窗口，落到对应 URL。
- DWDM 落页：Weathermap 视图（「返回拓扑」按钮在）、层选中 `DWDM`、
  地址栏保留 `source=all`；IPCORE 落页：层选中 `IP Core`、布局选中「网管」、
  出现网管视图图例，地址栏为 `...&layout=nms&view=topo`（my_app 自己补
  `view=topo`），两页均无 error alert。
- `node --check` 两份 JS、`npm run lint`、`npm run lint:shells`、`check:i18n`、
  `check:v3-i18n`、`check:team-scope`、`check:docs` 全通过。
- **没有改后端、没有重启生产服务**：只改 nginx 直接 alias 的静态资产。
  IPCORE 的 NMS 视图依赖 my_app 侧的 `layout=nms`（同日随 IP Core 拓扑改动
  构建，已在 `apps/_fe_dist` 生效）；`source=all` 只出现在 DWDM 的深链上，
  my_app 当前没有消费方，按用户给定深链原样保留。

## 九之三十三、2026-12-06 「关键业务」改名 Key Services Monitoring，VIP 卡改站点数，调整 GIS Map 页签顺序

**需求（用户原话）。**「`https://localhost/v3/olbrportal/` 页面的 Key Business 改为
"Key Services Monitoring"，VIP Site 卡片的 0 alrm 改成 VIP 站点的数量，跟其他卡片一致，
如 5G 的卡片。5G Sites 名字改成 5G Site Perfermence，卡片 DWDM 名字改成
DWDM Optical Power Status，IP CORE 改成 IP Core Links Ultilaztion。GIS Map 的页签
顺序调整为 Alarm/person/power/MW/ip/packet loss/coverage」。
用户原话里的 Perfermence / Ultilaztion 按正确拼写 Performance / Utilization 落地。
**追加需求（用户原话）。**「DWDM 也改成NMS的图吧」——DWDM 卡的下钻从
Weathermap 流量视图改为 NMS 拓扑视图，与 IP Core 一致。

**卡片口径。**
- VIP：大数字改为 VIP 站点数（`master_site_db` 里 `vip_site` 取 Y / Yes / 1 / TRUE
  的 total，实测 50），徽章 / 页脚改为 VIP 站点上的当前告警数
  （`/api/gis/realtime/sites` 里 VIP 站点的 `rt_alarm_count` 之和），与 5G 卡同构：
  大数字 = 站点数、徽章 / 页脚 = 告警数。两路都成功才更新，任一失败整卡保留旧值
  （与 `loadKeybiz5g` 同一条）。`kbTableTotal` 同时核对响应 `columns`：
  列不存在就报错，避免后端「未知列静默忽略」把全表 883 站当成 VIP 数。
- 卡名：VIP Site Alarms → VIP Sites；5G Sites → 5G Site Performance；
  DWDM → DWDM Optical Power Status；IPCORE → IP Core Links Utilization。
- 行标题：Key Business → Key Services Monitoring（中文「关键服务监控」）。
- 下钻（2026-12-06 追加）：DWDM 也改开 NMS 拓扑视图，与 IP Core 一致；
  链接由 `?page=ipranTopo&view=weathermap&source=all&layer=dwdm` 改为
  `?page=ipranTopo&layer=dwdm&lang=zh|en&layout=nms`。`kbPageHref` 不再输出
  `source` 参数；`keybiz.weathermap` / `keybiz.topoAsOf` 两条词条随之删除。
- GIS Map 页签顺序：Alarm / Person / Power / MW / IP / Packet Loss / Coverage&User。
  页签 id、目标页、团队矩阵子键都没变，只改 `MAP_TABS` 数组顺序。

**同时修复的布局回归。** 页签增至 7 个后，单行标题条放不下：1680px 视口下地图面板
可用宽 771px，页签内容宽约 590px，`.map-tools` 只分到 81px 而三颗按钮约 160px，
缩放锁图标溢出盖住最后一个页签（命中测试拿到 `.ph-lock`，点不动）。
按 Knowledge Q&A 的既有做法，把 `#l0Map .p-head` 改成两行（标题 | 工具 + 页签独占
第二行），`.map-tools` 改 `flex:0 0 auto`，页签条 `flex:1 1 100%`。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr-data.js`：中英字典改名、VIP 口径说明、
  `KEYBIZ` 的 VIP 单位改 `siteUnit`、DWDM / IP Core 增加 `layerKey`（页脚
  「拓扑层」不再拿卡名当层名）、`MAP_TABS` 顺序；
- `apps/portal/v3/olbrportal/assets/olbr.js`：`kbVipCard` 改为站点数 + 告警徽章 / 页脚，
  `loadKeybizVip` 增加 `master_site_db` 的 total 一路，`kbTopoCard` 页脚用
  `layerKey`；DWDM 改走 NMS 深链后 `kbPageHref` 去掉 `source` 参数，相关注释同步；
- `apps/portal/v3/olbrportal/assets/olbr.css`：删除只服务旧 VIP 页脚的
  `.kb-scope` / `.kb-crit`，`#l0Map` 标题条改两行；
- `apps/portal/v3/olbrportal/index.html`：`aria-label` 与首屏标题改
  Key Services Monitoring / 关键服务监控，容器注释同步；
- `apps/portal/v3/team_portal/assets/*`：由 `sync_team_assets.py` +
  `patch_team_portal.py` 重新生成，不手改；
- `apps/portal/v3/team_portal/block-manifest.json` / `index.html`：块标题与
  `aria-label` 同步（这两个是团队门户专有文件，不自动同步）；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-06，真浏览器 1680×1050，Playwright；生产 80/443 静态资产直读）。**
- 中文界面：`#keybiz` 五卡标题为「VIP 站点 / 5G 站点性能 / VIP 链路状态 /
  DWDM 光功率状态 / IP Core 链路利用率」，VIP 大数字 50（站点数）、5G 34、
  VIP 链路 24；行标题「关键服务监控」；`aria-label="Key Services Monitoring"`。
- 英文界面：标题 `Key Services Monitoring`，卡名为 `VIP Sites / 5G Site Performance /
  VIP Link Status / DWDM Optical Power Status / IP Core Links Utilization`，
  VIP 卡 50 sites + `No Alarm`。
- GIS Map 页签 DOM 顺序为 `Alarm / Person / Power / MW / IP / Packet Loss /
  Coverage&User`；逐个点击 7 个页签，`aria-selected` 都跟着切换，Coverage 的
  iframe `data-src` 为 `/myapp/?page=coverage&mwembed=1&embed=1&lang=zh`；
  最后一页签中心点的命中测试返回 `.tab`（修复前是 `.ph-lock`）。
- DWDM / IP Core 两张卡的 href 分别为
  `/myapp/?page=ipranTopo&layer=dwdm&lang=zh&layout=nms` 与
  `/myapp/?page=ipranTopo&layer=ipcore&lang=zh&layout=nms`；DWDM 实测打开后
  落到 `view=topo`、层选中 `DWDM`、布局选中「网管」，HTTP 200。
- `node --check` 两份 JS、`npm run lint`、`npm run build`、`check:team-scope`、
  `check:v3-i18n`、`check:docs` 全通过；`node ops/deploy/agent-done-check.mjs`
  快检六道守卫通过（它列出的「my_app 前端构建」未执行，本次未改 my_app）。
- **没有改后端、没有重启生产服务**：只改 nginx 直接 alias 的静态资产。
  团队门户生成物已重跑，`check:team-scope` 显示「团队门户生成物全部与上游一致」。

## 九之三十四、2026-12-06 所有组件的 Reload 统一为纯图标（Auto Report / CCH / QC / KPI）

**需求（用户原话）。**「`https://localhost/v3/olbrportal/` 门户页面的组件里面的 reload
都是只要图标，为什么 Auto Report 等还是显示文字呢」。

**为什么此前只有两颗是纯图标。** 2026-11-11 用户点名的是「GIS Map 的 zoom lock 与
reload」，2026-12-03 又点名「Knowledge Q&A 的 reload」；两次都只改了被点名的按钮
（`map-reload` / `qa-reload`），CSS 注释里还写着「其它面板的 Reload 不在这里，别扩大
选择器」。Auto Report（`email-reload`）、CCH（`cch-reload`）、QC（`qc-reload`）、
KPI（`kpi-reload`）四颗仍在各自 HTML 里拼 `<span>刷新 / 重试</span>`，所以照旧显示文字。
Auto Report 那颗还直接挂在 `.p-head` 下、没有 `.map-tools` 包裹，连 GIS Map 那条
按容器限定的规则都碰不到。

**改动。** 四颗按钮的文字从 DOM 去掉（与地图 / Q&A 同一做法，不用 CSS 藏字，
宽窄屏口径一致），`title` + `aria-label` 保留可访问名称：QC 报错态用 `qc.retry`
（动作是「重试」），QC 正常态用 `qc.reload`，KPI 用 `kpi.retry`，CCH / Auto Report
用 `map.reload`。`olbr.css` 用 `data-act` 直接点名四颗，把左右内边距收到 8px，
与纯图标那四颗同一档；Open Link 当时仍带文字（2026-12-08 已一并改成纯图标，
见九之三十六），不进选择器。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr.js`：四颗 Reload 的 HTML；
- `apps/portal/v3/olbrportal/assets/olbr.css`：纯图标内边距规则与注释；
- `apps/portal/v3/team_portal/assets/*`：由 `patch_team_portal.py` +
  `sync_team_assets.py` 重新生成，不手改；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-06，真浏览器 Playwright，1680×1050）。**
- `https://localhost/v3/olbrportal/` 上 Auto Report / CCH 的 `.p-head` 截图只剩
  箭头图标（当时 Open Link 还带文字，2026-12-08 已一并改掉，见九之三十六）；
  `[data-act$="-reload"]` 的四颗可见按钮
  `textContent` 全为空、`aria-label` 为「重新加载 / Reload」。
- QC / KPI 两处在未登录态不渲染（`#band` 为空），以代码与 `node --check` 为准。
- `node --check` 两份 `olbr.js`、`check:team-scope`、`check:docs`、`check:i18n`、
  `agent-done-check` 快检通过。只改 nginx 直接 alias 的静态资产，未改后端、
  未重启生产服务。

## 九之三十五、2026-12-07 GIS Map 的 MW 页签改为直连地图页（跳过 React 外壳）+ 首屏 12s 闸门回归修复

**报障原话。**「`https://localhost/v3/olbrportal/` 的 GIS Map 里面的 MW 页签加载地图，
是先加载整个页面然后才是地图，这个有办法优化成直接显示地图吗」。

**两个独立成因，都不是地图本身慢。**

1. **首屏 12s 闸门退化成了唯一路径。** `state.lcpGate` 初值为 `true`，`armEmbed()` 在
   闸门未放行前不给 iframe 赋 `src`；放行只靠 `startHeavy()`。2026-12-01 引入时，
   `start()` 会先发 `loadKeybizCn()`，它 `done` 里调 `startHeavy()` 提前放行，12s 只是兜底。
   2026-12-03 批次（`f07a087`）用 5G 卡替换 CN 三指标时删掉了 `loadKeybizCn()`，
   **连带删掉了那个 `startHeavy()` 调用点**，于是 `setTimeout(startHeavy, 12000)` 成了唯一入口。
   实测（无头浏览器，1600×1000）：4s 点 MW，`#mapFrame` 的 `src` 直到 **13.1s** 才出现；
   也就是说用户点完页签先看 9 秒空画布，然后才开始加载。
2. **MW 是三层 iframe，外层那层 React 外壳对「只看地图」没有贡献。**
   `门户 → /myapp/?page=mwRealTime（React 外壳，入口与共享 chunk 合计 2.89MB）→ mw_real_time.html`。
   即使闸门放行，还要先挂载 React/antd/i18n、再由 `LegacyToolFrame` 加载内层页；
   用户看到的就是「先整个页面、再地图」。

**改动。**

| 文件 | 改什么 | 为什么 |
| --- | --- | --- |
| `v3/olbrportal/assets/olbr-data.js` | `MAP_TABS` 的 `mwRealTime` 增加 `legacySrc: 'mw_real_time.html'` | 声明「这个页签直接内嵌 my_app 的静态页」，不写死在 `olbr.js` 里 |
| `v3/olbrportal/assets/olbr.js` | `mapItems()` 按 `legacySrc` 拼 `/myapp/mw_real_time.html?mwembed=1&embed=1&page=mwRealTime&_=<本次加载戳>&theme=&lang=`；同时给出 `openSrc` | `page=` 只给门户自己 `framePage()` 反查取景档位；`openSrc` 保证 Open Link 仍是完整页 |
| 同上 | `keepOnlyMap()` 对直连页在 `depth 0` 也调用（新增 `isLegacyMapFrame()`） | 该页自带的 `@media (max-width:768px)` 会把 `#topo-wrap` 钉成 320px 高；门户 iframe 只有 730px 宽，不剥就是「地图只占上半截」 |
| 同上 | `wireMap()` 的 `stripFrame` 补 6s / 10s 两拍 | 直连后地图要等 `/api/mw-ume/realtime` 回来才挂载，原来 0/1.4/3.4s 三拍常常都早于它，取景/放大不会跑 |
| 同上 | `tellEmbed()` 对直连页补发 `myapp-locale` | 没有 React 外壳替它把门户语言落进 `localStorage['app-locale']` |
| 同上 | `start()` 先发 `loadKeybiz5g()`；其 `done` 里（清 busy 之前）调 `startHeavy()` | 恢复「首屏关键查询 settle 即放行」，12s 退回兜底；清 busy 前调用可避免同一份数据发两次 |
| 同上 | 页签点击后 `armEmbed(..., true)` | 用户主动点页签不该被首屏闸门挡住；否则开页 12s 内点什么都是空画布 |
| `my_app/frontend/public/mw_real_time.html` | 启动时读 `?lang=` 并写回 `app-locale` | 直连没有 React 外壳落这个键，英文门户会先按旧语言画一帧再被 postMessage 翻过来（可见的闪一下） |

**验证（2026-12-07，Playwright，1600×1000，真实 `https://localhost`）。**

- 闸门：滚动到 GIS Map 后**不点任何页签**，Alarm 的 iframe `src` 在 **2.1s** 出现（改前 12.97s）。
- MW：3.18s 点页签，`src` **同一拍**变成
  `/myapp/mw_real_time.html?mwembed=1&embed=1&page=mwRealTime&_=…&lang=zh`；
  Leaflet 在 6.46s 挂载、6.86s 被 `keepOnlyMap` 拉成 **730×1030**（等于 iframe 内容盒），
  `header` / `#right` 高度均为 0；`refitLeaflet` 的 `+1` 只点了一次（计数器 = 1，不累加）。
- Open Link：`https://localhost/myapp/?page=mwRealTime&lang=zh`（深色下带 `&theme=dark`）。
- 语言：清空 `app-locale=zh`、把门户设为 EN 后进 MW，**首帧** `documentElement.lang` 就是 `en`、
  标题为 `MW UME Microwave Real-Time NOC`；`openSrc` 同步带 `lang=en`。
- 主题：门户切深色后 iframe 自动重载为 `dataset.theme=dark`，仍为 730×1030、header 0。
- 旁路：切回 Alarm 页签仍是 `/myapp/?page=realtime_alarm&mwembed=1&embed=1&gisShift=1&theme=dark&lang=zh`，
  Leaflet 正常挂载；`pageerror` 0 条。
- 门禁：`node --check` 两份 `olbr.js` / `olbr-data.js`；`npx tsc -p v3/olbrportal/tsconfig.json`
  只剩 3 条改动前就有的 `__olbrEmbedWatch` / `_embedAway` 报错；`npm run lint`、
  `check:team-scope`（四项 ✓）、`check:docs`、`agent-done-check` 快检均通过。

**团队门户。** `v3/team_portal/assets/{olbr.js,olbr-data.js}` 由
`scripts/patch_team_portal.py` / `sync_team_assets.py` 重新生成，`check:team-scope` 四个 ✓。
团队门户需登录，未做真实点击（与九之二十一同一处理）。

**部署与回滚。** 门户壳是 nginx 直接 alias 的静态资产，改完刷新即生效，未重启任何服务。
`mw_real_time.html` 是 `public/` 静态文件，已同步复制到 `apps/_fe_dist/`（构建对 public 的
动作就是原样复制；没有重跑 `npm run build`，避免把工作区里其他人的在途前端改动一起发布）。
回滚：`git checkout -- apps/portal/v3/olbrportal/assets/{olbr.js,olbr-data.js}
apps/portal/v3/team_portal/assets/{olbr.js,olbr-data.js}
apps/my_app/frontend/public/mw_real_time.html`，再把 `_fe_dist/mw_real_time.html` 从
`git show HEAD:apps/my_app/frontend/public/mw_real_time.html` 覆回。

## 九之三十六、2026-12-08 组件上的 Open Link 全部改为纯图标（含 KPI 组头胶囊）

**需求（用户原话）。**「https://localhost/v3/olbrportal/ 页面的组件上面的 open link，
也全部改成只要图标不要字」。

**改哪几处。** 本页写着「Open Link / 打开链接」的可见入口共五类，全部改为纯图标：

| 位置 | 渲染处 | 原可见文字 |
| --- | --- | --- |
| GIS Map 工具条 `#mapOpen` | `olbr.js` 的 `mapToolsHtml()` | `map.open` |
| Knowledge Q&A 工具条 `#qaOpen` | `olbr.js` 的 `qaToolsHtml()` | `map.open` |
| CCH 工具条 `#cchOpen` | `olbr.js` 的 `cchSectionHtml()` | `map.open` |
| Auto Report 工具条 `#emailOpen` | `olbr.js` 的 `emailSectionHtml()` | `map.open` |
| 每个 KPI 组头胶囊 `.qc-group-go` | `olbr.js` 的 `qcGroupHtml()` | `kpi.grp.go` |

**做法（与 Reload 同一套）。** 文字 `<span>` 从 DOM 删除，**不用 CSS 藏字** ——
宽窄屏口径一致。可访问名不丢：四颗工具条的 `aria-label` + `title` 都用 `map.open`；
`.qc-group-go` 用组级 `tip`（「这些卡点下去都打开「{b}」（本组共 {n} 张）」），
它比"打开链接"更能说清去哪儿。`kpi.grp.go` 键保留在 `olbr-data.js` 的两份字典里
（本页不渲染 ≠ 删文案，同 `email.sub` 的既有约定）。

**CSS。** `olbr.css`：四颗工具条按 id 点名
（`#mapOpen, #qaOpen, #cchOpen, #emailOpen`），与 Reload / 缩放锁同一档
`padding-inline:8px; justify-content:center`；`.qc-group-go` 的 `gap` 3px→0、
`padding` 1px 7px→2px 5px（文字走了，原来给文字留的空白就撤掉）。
窄屏 `@media (max-width:820px)` 里旧的 `.gb--t > span{display:none}` 与
`.gb--t{padding-inline:8px}` 随之删除 —— 本页 `.gb--t` 已全部是纯图标，
不再需要窄屏单独一套。

**刻意没动。** QC 下钻弹窗的 `#qcOpenBoard`（文案 `dr.openBoard` = 打开链接 / Open link）。
它是弹窗按钮排里与「刷新 / 导出 Excel」并列的一颗，不在组件标题条上；
2026-12-06「组件里面的 reload 都只要图标」那次同样没动这颗弹窗按钮，保持同一判断口径。
要它也去文字，得改两边共用的 `MsPortal/assets/qcDrill.css` 或在本页再加一层覆盖，属于另一件事。

**波及副本。** `v3/team_portal/assets/*` 由 `scripts/patch_team_portal.py` /
`sync_team_assets.py` 重新生成（不手改），`node scripts/check-team-scope.mjs` 通过。

**验证（2026-12-08，真浏览器 Playwright，1600×1000）。**
- 未登录时页面被登录门挡住（`#gate` 显示、`main > section` 全 `hidden`），但 DOM 仍可核对：
  五处入口 `textContent` 全为空、`aria-label` / `title` 非空、`.qc-group-go` 各含 1 颗图标；
  computed `padding-inline` = 8px（工具条四颗）/ 5px（组头胶囊）。
- 为看实际长相，在浏览器里临时隐藏 `#gate`、展开被 `hidden` 的 section（只改本地 DOM，
  不动服务端、不用任何凭据）后截图：GIS Map / Knowledge Q&A 的「锁 + 刷新 + Open Link」
  三颗等宽方钮，CCH / Auto Report 的「刷新 + Open Link」两颗，四个 KPI 组头只剩一颗圆形箭头。
- `node --check` 两份 `olbr.js`；`check:team-scope`、`check:docs`、`check:i18n`、
  `agent-done-check` 快检结论见交付记录。
- 只改 nginx 直接 alias 的静态资产（该 location 早已 `Cache-Control: no-cache`），
  刷新即生效；未改后端、未重启生产服务。

**回滚。** `git checkout -- apps/portal/v3/olbrportal/assets/{olbr.js,olbr.css}
apps/portal/v3/team_portal/assets/{olbr.js,olbr.css} apps/portal/docs/architecture.md`。

## 九之三十三、2026-12-08 「关键服务监控」DWDM 卡改为设计值统计（不再是占位下钻卡）

**需求（用户原话）。**「根据 `Optical Attenuation Report_20261028_updated.xlsx`
表里面 Design Value 列判断 Loss dB 是否正常，根据 `?page=ipranTopo&layer=dwdm`
里面多少条链路、多少有问题，这些信息需要在下钻页面显示，并作为
`/v3/olbrportal/` 里 Key Services Monitoring 的 DWDM 的卡片统计数据」。

**结果。** DWDM 卡从 `kind='topo'`（大数字 `—`、只负责下钻）改为
`kind='dwdm'`，由 `kbDwdmCard` 渲染，数据来自 my_app 新端点
`GET /api/ipran-topo/dwdm-attenuation`：

| 卡面位置 | 内容 |
| --- | --- |
| 大数字 | 有设计值的**跨站链路数**（当前 14） |
| 微章 | `{n} 条异常`（超设计 + 无数据），红；全 0 时 `全部正常`，绿 |
| 页脚 | `超设计 {high}` / `无数据 {noData}` / `下钻 NMS` |
| 口径行 | `光功率采样 MM-DD HH:mm · 设计值 YYYY-MM-DD` |
| 点击 | `/myapp/?page=ipranTopo&layer=dwdm&layout=nms&drill=attenuation`（NMS 拓扑 + 光衰明细抽屉直接展开） |

**判定口径（唯一真相源：my_app `backend/services/ipran_topo/dwdm_design.py`）。**
设计值来自报表 `Design Value` 列，按 **Link Name** 固化成
`backend/services/ipran_topo/dwdm_design_values.json`（14 条链路 × 2 个方向；
同一 Link Name 两个方向共用设计值，冲突时生成器报错）。实测衰耗
（本端发光 − 对端收光）**≤ 设计值 = 正常，> 设计值 = 超设计**；没有实测值记
`无数据`（不是 0 dB）。`abnormal = high + noData` —— 只有「实测且在预算内」
才算确认正常。**只判有设计值的 14 条跨站链路**：拓扑里 23 条折叠边中的站内
self-loop 没有设计值，不参与判定（卡面因此不能写「23 条链路」）。匹配按 UME
链路名逐字对齐报表 Link Name（ODC↔Orange 这类同一站点对的并行链路有 40/32 dB
两个基准，不能按站点合并）；方向板卡对匹配不上时，只有站点对唯一的链路才退到
「站点对兜底」并标 `match=span` / `inferred`。

**后端。** `topo_optical.annotate_edges` 在 DWDM 层把
`dwdm_design.assess()` 的结果挂到 `meta.optical.design`，拓扑页与门户卡共用
同一份；`dwdm_design.attenuation()` 带 15 分钟缓存（光功率本身 15 分钟节拍），
门户 5 分钟轮询不会反复拉 UME 拓扑。`drill=attenuation` 由
`IpranTopo.tsx` 首帧读取并打开抽屉；DWDM 层一律带 `?optical=1`，所以深链落地
即有数据。

**改动文件。**
- my_app 后端：新增 `backend/services/ipran_topo/dwdm_design.py`、
  `dwdm_design_values.json`；`topo_optical.py` 接入 `meta.optical.design`；
  `routers/ipran_topo.py` 新增 `/dwdm-attenuation`；`tests/test_dwdm_design.py`。
- my_app 前端：`IpranTopo.tsx`（DWDM 自动取光功率、摘要卡、抽屉、深链）、
  `ipranTopo/types.ts`、`ipranTopo/DwdmAttenuationCard.tsx`、
  `ipranTopo/DwdmAttenuationDrawer.tsx`、`ipranTopo/TopologyDetails.tsx`、
  `api.ts`、`i18n.tsx`、`helpContent.ts`。
- 门户：`v3/olbrportal/assets/olbr.js`（`kbDwdmCard` + `loadKeybizDwdm` +
  `kbPageHref` 支持 `drill` + `state.keybiz.dwdm*`）、`olbr-data.js`
  （`KEYBIZ` 一条 + 中英字典）、`v3/team_portal/assets/*` 由
  `sync_team_assets.py` + `patch_team_portal.py` 重新生成、本记录。
- my_app 文档：`docs/manual/11-feature-guide.md`、`15-user-help*.md`（生成物）。

**验证（2026-12-08，生产 80/443 与 7038 就地重启后）。**
- `GET /api/ipran-topo/dwdm-attenuation` 实测 200 / 2.8s（首取走 UME 拓扑），
  返回 `total=14, normal=6, high=8, noData=0, abnormal=8`，
  `sampledAt=2026-12-08 20:58:00`、`reportDate=2026-10-28`、`topologyLinks=23`；
  `?layer=dwdm&optical=1` 的 `meta.optical.design` 与它逐字段一致。
- 门户（Playwright，1600×1200，拦截鉴权与接口）：DWDM 卡渲染「14 / 条链路 /
  光功率采样 12-08 20:58 · 设计值 2026-10-28 / 8 条异常 / 超设计 8 / 无数据 0」，
  href `/myapp/?page=ipranTopo&layer=dwdm&lang=zh&layout=nms&drill=attenuation`。
- my_app（Playwright，同一份图数据）：DWDM 页右栏摘要卡显示
  「14 条跨站链路 · 8 条异常 · 超设计 8 · 正常 6 · 无数据 0」；
  深链 `&drill=attenuation` 落地即打开明细抽屉，14 行、按偏差降序；
  点 Buchanan↔Botota 链路，抽屉显示「设计值 25.7 dB · 实测 64.6 dB ·
  偏差 +38.92 dB · 超设计」。
- `pytest tests/test_dwdm_design.py tests/test_ipran_topo_optical.py
  tests/test_dwdm_power.py` 21 passed；my_app `npm run build` 通过；
  门户 `check:i18n` / `check:v3-i18n` / `check:docs` / `check:team-scope` 全绿；
  my_app `tests/test_doc_consistency.py` 18/18。

**回滚。** 删除上述新增文件，`git checkout --` 还原被改的 7 个源码文件；
门户回滚 `git checkout -- apps/portal/v3/olbrportal/assets/{olbr.js,olbr-data.js}`
后重跑两个生成脚本。

## 九之三十七、2026-12-08 「关键服务监控」IP Core 卡改为利用率统计（接上交换机性能表后不再占位）

**需求（用户原话）。**「那下钻是不是也可以完成 https://localhost/v3/olbrportal/ 的
Key Services Monitoring 里面的 IP CORE 卡片了」—— IP Core 层的交换机端口流量刚接进
my_app（`IPCORE_SWITCHES`，2 小时 / 15 分钟），卡片应当从「大数字 `—`、只负责下钻」
改成真实统计，与隔壁 DWDM 卡同构。

**结果。** IP Core 卡从 `kind='topo'` 改为 `kind='ipcore'`，由 `kbIpcoreCard` 渲染，
数据来自 my_app 新端点 `GET /api/ipran-topo/link-utilization?layer=ipcore`：

| 卡面位置 | 内容 |
| --- | --- |
| 大数字 | 本层**最忙一条链路**的双向最大利用率（当前 39.5） |
| 微章 | `{n} 条 ≥70%`（红），0 条时 `无高负载`（绿） |
| 页脚 | `有流量 {matched}/{total}` / `最高 {max}%` / `下钻 NMS` |
| 口径行 | `链路采样 MM-DD HH:mm · 覆盖 115/126` |
| 点击 | `/myapp/?page=ipranTopo&layer=ipcore&layout=nms&color=traffic`（NMS 拓扑 + 直接切到流量着色） |

**口径（唯一真相源：my_app `ipran_topo_service.utilization_summary`）。**
直接复用拓扑页 `?traffic=1` 贴到边上的 `rxUtil/txUtil`，**双向取大**（一条链路哪个
方向忙就报哪个），没有数据的边不计入 `matchedEdges`、也不写成 0%；`threshold=70`
与 Weathermap 色阶橙档起点（`trafficScale.ts` 的 70-85%）一致，`critical=85` 对应
红档起点。摘要缓存 5 分钟（门户 5 分钟轮询，不必每次都拉 UME 拓扑）；失败返回
200 + `error`，卡面保留上一次的值并显示「—」，不把整行打红。实测当前
`totalEdges=126, matchedEdges=115, highEdges=0, maxUtil=39.47`，最忙的是
`9000-8EA_SPE01 ↔ 89MW01`（1G 微波链路）。

**改动点。**
- 门户：`v3/olbrportal/assets/olbr.js`（`kbIpcoreCard` + `loadKeybizIpcore` +
  `kbPageHref` 支持 `color` + `state.keybiz.ipcore*`）、`olbr-data.js`（`KEYBIZ`
  一条 + 中英字典 + `keybiz.sub`）、`v3/team_portal/assets/*` 由
  `sync_team_assets.py` + `patch_team_portal.py` 重新生成、本记录。
- my_app：`backend/services/ipran_topo/ipran_topo_service.py`
  （`summarize_edges` 纯函数 + `utilization_summary` 5 分钟缓存）、
  `backend/routers/ipran_topo.py` 新端点、`frontend/src/pages/IpranTopo.tsx`
  支持 `&color=traffic` 深链（地址栏同步 `color`）、`tests/test_ipran_topo_util_summary.py`。

**验证（2026-12-08，生产 7038 就地重启后）。**
- `GET /api/ipran-topo/link-utilization?layer=ipcore` 实测 200 / 2.4s
  （首取），返回 `126/115` 条边、`maxUtil=39.47`、`highEdges=0`、8 张 KPI 表。
- `pytest tests/test_ipran_topo_util_summary.py tests/test_ipran_topo_traffic.py
  tests/test_ipran_topo_optical.py` 30 passed；my_app `npm run build` 通过；
  门户 `check:i18n` / `check:v3-i18n` / `check:docs` / `check:team-scope` 全绿。

**回滚。** 门户还原 `olbr.js` / `olbr-data.js` 后重跑两个生成脚本；my_app 删除
`summarize_edges` / `utilization_summary` 与 `/link-utilization` 路由、还原
`IpranTopo.tsx` 的 `color` 深链即可（不影响拓扑页原有的流量着色）。

## 九之三十八、2026-12-09 「关键服务监控」DWDM 卡改开专用页 `?page=dwdm`（只要地图 + 光衰明细）

**需求（用户原话）。**「新建一个页面 https://localhost/myapp/?page=dwdm 给
https://localhost/v3/olbrportal/ 的 Key Services Monitoring 里面的 DWDM 点击使用，只要
https://localhost/myapp/?page=ipranTopo&layer=dwdm&lang=en&layout=nms&drill=attenuation&view=topo&color=optical
的地图，和 DWDM link attenuation details (design value)，地图默认 DWDM--NMS--By recieved power」。

**结果。** `KEYBIZ` 里 `{id:'dwdm'}` 的 `page` 由 `'ipranTopo'` 改为 `'dwdm'`，并去掉
`layer` / `layout` / `drill`（只保留 `&lang=`，由 `kbPageHref` 拼出
`/myapp/?page=dwdm&lang=zh`）。落点是 my_app 的新页 `?page=dwdm`：左边只有 DWDM 的
**NMS 拓扑画布**（默认 `color=optical`，即「按收光功率」），右边常驻
**「DWDM 链路光衰明细（设计值判定）」表**。层固定 `dwdm`；布局（默认 nms）与着色
（默认 optical）仍可切，地址栏同步 `layout` / `color`，可以分享同一视角。

**为什么不再落在 `?page=ipranTopo&layer=dwdm&layout=nms&drill=attenuation`。** 那是完整的
四层诊断页：层页签、搜索/过滤、统计卡、告警榜、导出全在，光衰明细还得再点开抽屉（抽屉会
盖住地图）。用户要的是「只要地图 + 明细」，所以新开一个专页，把明细表**常驻**在右侧。

**复用，不复制。** 画布（`NmsTopoCanvas` / `TopoCanvas`）、图例、节点/链路详情抽屉、
设计值表格全部复用 `?page=ipranTopo` 的组件。表格本体从 `DwdmAttenuationDrawer.tsx` 拆成
`pages/ipranTopo/DwdmAttenuationTable.tsx`，抽屉与专页各套一层壳 —— 防止出现
「抽屉 14 行、专页 13 行」这类分叉。数据仍只取一次
`GET /api/ipran-topo/graph?layer=dwdm&optical=1`：`meta.optical.design` 同时喂地图与表格，
与门户 DWDM 卡背后的 `/api/ipran-topo/dwdm-attenuation` 是同一份后端计算
（`backend/services/ipran_topo/dwdm_design.py`），页面不重算。

**my_app 侧改动。**
- 新增页面键 `dwdm`：`App.tsx` 的 `PageKey` / `VALID_PAGES` / `PAGE_META` /
  `AR_PAGE_DEFAULTS`（300s）/ `AR_INPLACE_REFRESH_PAGES`（自动刷新原地重取）/
  `MENU_HIDDEN_PAGES`（**不进侧栏**：它是门户下钻视图，侧栏已有完整的 IP RAN 拓扑页）/
  路由 `<DwdmPage/>`；`i18n.tsx` 中英各加 `nav.dwdm`（「DWDM 光衰监控」/「DWDM Attenuation」）。
- 新增 `pages/DwdmPage.tsx`、`pages/ipranTopo/DwdmAttenuationTable.tsx`；
  `pages/ipranTopo/DwdmAttenuationDrawer.tsx` 收缩为 `Drawer` + 表格。
- 顶栏标题与 `document.title` 改走 `itemLabelText(...)`：隐藏页不在 `flatMenuItems` 里，
  原写法会让标题退回「概览」（顺带修好 `coverage` 的同一个问题）。
- 帮助与手册：`helpContent.ts`（`PAGE_LIST` / `PAGE_DOCS` zh+en / `NAV_KEY_MAP` / `CATEGORIES`）、
  `11-feature-guide.md` 新增「8b2. DWDM 光衰专页」、页面计数 101→102 与 84→85、
  `component-api.md` 页面数 92→93；`15-user-help*.md` 与 `frontend/public/manual.html`
  由 `npm run docs` 重新生成。

**验证（2026-12-09，生产 80/443 就地发布静态资产，未改后端、未重启服务）。**
- my_app（Playwright，1600×1000）：`?page=dwdm&lang=zh` 标题「DWDM 光衰监控 - 数据洞察 MVP」，
  默认选中「网管」+「按收光功率」，地址栏自动补成
  `?page=dwdm&layer=dwdm&layout=nms&color=optical`；右栏 14 条链路、展开首行得到
  2 条方向明细（板卡对 / 站点对（推断）· 推断方向）；点画布上的 Orange 打开「聚焦：Orange」抽屉；
  切「力导向」后 URL 变 `layout=force`、画布重画，无 pageerror。
- 英文版 `?page=dwdm&lang=en`：标题「DWDM Attenuation」，右栏标题
  「DWDM link attenuation details (design value)」，与需求里的英文名逐字一致。
- 生产构建（`apps/_fe_dist` 经 7090 预览，即 nginx 发的同一批文件）复核同一页：
  `/api/ipran-topo/graph` 200，`14 条跨站链路 · 8 条异常 · 超设计 8 · 正常 6 · 无数据 0`，
  无 pageerror。`https://localhost/myapp/` 返回的 `index.html` 已引用新入口 hash，且
  `Cache-Control: no-cache`（静态 chunk 为 immutable）。
- 门户（Playwright，`/v3/olbrportal/?lang=en`）：DWDM 卡 `<a>` 的 href 由
  `/myapp/?page=ipranTopo&layer=dwdm&lang=zh&layout=nms&drill=attenuation` 变为
  `/myapp/?page=dwdm&lang=zh`；卡面数字/徽章/页脚不变（未登录时仍是「暂无数据」占位）。
- 守卫：my_app `npm run check:i18n`、`npx tsc --noEmit`、`npm run build`、
  `python tests/test_doc_consistency.py`（18/18）；门户 `check:i18n` / `check:v3-i18n` /
  `check:docs`（6/6）/ `check:team-scope`（4/4）/ `npx tsc --noEmit`。

**回滚。** 门户：`git checkout -- apps/portal/v3/olbrportal/assets/{olbr.js,olbr-data.js}`
后重跑 `python scripts/sync_team_assets.py` + `python scripts/patch_team_portal.py`；
my_app：还原 `App.tsx` / `i18n.tsx` / `helpContent.ts` / `DwdmAttenuationDrawer.tsx`
并删除 `pages/DwdmPage.tsx`、`pages/ipranTopo/DwdmAttenuationTable.tsx`，再 `npm run build`。
前端产物回滚：把 `apps/_fe_dist/index.html` 换回上一版即可（旧 chunk 仍在磁盘上）。

**2026-12-09 追加调整（用户看完落地页后提的两点）。** 原话：「页面的第一行不要显示。只要下面
内容，另外下面的左边图站点宽度和 `?page=ipcore` 页面一致」。改动只在 my_app 的
`DwdmPage.tsx` / `DwdmAttenuationTable.tsx`：
- **去掉顶部工具条卡**（原来第一行是 布局 / 着色 / 重新取数）：页面只剩「左图 + 右表」，
  `Refetch` 与取数时刻收进地图卡标题栏。
- **左图改 3:1 分栏**，与 `?page=ipcore` 用同一组 `flex: 3 1 640px` / `1 1 260px`。两页的
  网管布局都是 1880×1030 坐标系，同样的页宽下画布宽度相同 → 站点图标的屏幕宽度逐像素一致
  （1600×1000 实测两页画布均 1096.25px，站点 25.66px）。
- **右栏变窄后的表格**：`DwdmAttenuationTable` 新增 `compact` 列宽（只有专页传，抽屉仍用
  完整列宽），每行省掉方向子行（展开行里本来就有 `src → dst`），五列都在可视区，不靠横向滚动。
- 布局 / 着色不再有 UI 开关（仍认 `layout` / `color` 深链，非法值回落 nms / optical）；
  `helpContent.ts` 中英两份与 `11-feature-guide.md` 8b2 同步，`npm run docs` 重生成用户帮助。
- **显示名（同日，用户要求）**：页标题由「DWDM Attenuation / DWDM 光衰监控」改为
  **「DWDM Optical Power Status / DWDM 光功率状态」**，与门户「关键服务监控 · DWDM」卡名
  （`keybiz.dwdm`）逐字一致。只改 `i18n.tsx` 的 `nav.dwdm`（中英两处）；页头、浏览器标签、
  站内帮助页面名都取这一个键。路由仍是 `?page=dwdm`，页面内容与数据接口不变。

**验证（2026-12-09）。** Playwright（mock 鉴权 + 真实 `/api/ipran-topo/graph` 数据）在
1600×1000 与 1920×1080、中英两版复核：顶部工具条消失、首行即地图卡；画布宽度与 ipcore 相同、
站点宽度一致；点节点打开「Focus: …」抽屉、`Refetch` 发出 `refresh=1`、展开行仍有方向明细；
无 pageerror。`npx tsc --noEmit`、`npm run check:i18n`、`npm run build`、
`python tests/test_doc_consistency.py`（18/18）通过。回滚：还原 `DwdmPage.tsx` /
`DwdmAttenuationTable.tsx` / `helpContent.ts` 后 `npm run build`。

**2026-12-14 追加调整（用户要求）。** 原话：「`?page=dwdm` 和 `?page=ipcore`，左边的地图占宽度的 2/3，其他 1/3 给右边的组件使用」。两页的 `DwdmPage.tsx` / `IpCore.tsx` 由 `flex: 3 1 640px` / `1 1 260px` 改为共用 `apps/my_app/frontend/src/index.css` 的 `.wh-topo-split`：`display:grid; grid-template-columns:minmax(0,2fr) minmax(0,1fr); gap:12px`，扣掉 gap 后左图:右栏严格 2:1（Playwright 实测 1920 宽：1242 / 621 px；1600 宽：1028.66 / 514.33 px；1280 宽：815.33 / 407.66 px；1024 宽上下堆叠），无横向溢出、无 pageerror。窄于 `xl` 断点（1200px）仍上下堆叠；IpCore 右栏只在有数据时渲染，取数中 / 空数据加 `.wh-topo-split--single` 让地图占满整行。DwdmPage 右栏继续用 `compact` 表格。`helpContent.ts` 中英两份与 `11-feature-guide.md` 8b2 / 8b3 已同步；`npm run docs` 重生成用户帮助。回滚：还原 `DwdmPage.tsx` / `IpCore.tsx` / `index.css` / `DwdmAttenuationTable.tsx`（仅注释）/ `helpContent.ts` / `11-feature-guide.md` 后 `npm run build`。

## 九之三十九、2026-12-09 打开页面时三个组件固定落在默认页签；Knowledge Q&A 的 RAG 页签改名

**需求（用户原话）。**「打开 https://localhost/v3/olbrportal/ 页面的时候 GIS Map
默认加载 ALARM 地图，Knowledge Q&A 默认加载 TT/ALARM Analysis。Knowledge Q&A
里面的 Q&A 改成 RAG，Customer Complaint Handling 默认加载 CDR」。

**做法。**
- **默认页签固定**（`v3/olbrportal/assets/olbr.js` 的 `state.mapTab / qaTab / cchTab`）：
  由「读 `localStorage`、跨会话记住上次点的那一个」改为**每次打开页面都落在
  第一项**：`gis`（Alarm）/ `eflow`（TT Analysis）/ `cdr`（CDR）。
  同时删掉三个页签点击处的 `ss('olbr.maptab'|'olbr.qatab'|'olbr.cchtab', …)`
  写入，并在启动时 `purgeLegacyTabPrefs()` 清掉老版本留在用户浏览器里的这三把键
  —— 只清这三把，主题 / 语言 / 两把滚轮锁的偏好不动。
  为什么必须清：这三栏的页签是「打开时看哪一页」的唯一入口，旧版本正是用
  `ls('olbr.maptab'|'olbr.qatab'|'olbr.cchtab', 默认值)` 读它们 —— 用户机器上的
  旧值会直接顶掉代码里的默认。新版把 localStorage 预置成
  coverage / fiber_topology / location 再打开，仍落在三个默认页签且键被清空。
- **改名**：`v3/olbrportal/assets/olbr-data.js` 的 `qa.tabRag` / `qa.tabEflow`
  中英两份字典同值，最终显示名为 `'RAG(Q&A)'` 与 `'TT Analysis'`（当天先改成
  `'RAG'`，用户随后又要求 `'RAG(Q&A)'`、并把 `TT/Alarm Analysis` 简化为
  `TT Analysis`；键名 `tabRag` / `tabEflow` 与条目识别条件不变，它对应
  **条目来源** Open WebUI，不是显示名）。页签的 title / aria-label 仍是
  目录全称（`qaTabTitle`），悬停可见。
- 团队门户副本由 `sync_team_assets.py` + `patch_team_portal.py` 重新生成，不手改。

**验证（2026-12-09，真浏览器 Playwright，未登录也能读到页签骨架）。**
- 全新 profile：选中项 `Alarm / TT Analysis / CDR`；QA 页签条为
  `TT Analysis · RAG(Q&A) · Master Site · MW Topology · Fiber Topology`。
- 预置旧值 `olbr.maptab=coverage, olbr.qatab=fiber_topology, olbr.cchtab=location`
  再打开：仍选中 `Alarm / TT Analysis / CDR`，三把键均已被清空。
- 切到 EN：页签显示 `RAG(Q&A)`（两本字典同值），其余选中项不变。

**回滚。** 还原 `olbr.js` / `olbr-data.js` 三个页签的初始化与 `ss()` 写入、
去掉 `purgeLegacyTabPrefs()`，再重跑两个生成脚本即可。

## 九之四十、2026-12-09 「关键服务监控」IP Core 卡大数字由利用率百分比改为链路数

**需求（用户原话）。**「`https://localhost/v3/olbrportal/`的Key Services Monitoring
里面的IP CORE的统计百分比，换成链路数。」

**口径。** 数据源与后端一个字节都没改（my_app `GET /api/ipran-topo/link-utilization?layer=ipcore`，
唯一真相源仍是 `ipran_topo_service.utilization_summary`），只换卡面主数字：

| 卡面位置 | 改前 | 改后 |
| --- | --- | --- |
| 卡名 | `IP Core 链路利用率` / `IP Core Links Utilization` | `IP Core 链路数` / `IP Core Links` |
| 大数字 | 最忙一条链路的双向最大利用率（`maxUtil`，%） | 本层链路总数（`totalEdges`，`126 条`） |
| 徽章 | ≥70% 的链路条数；0 条时绿色「无高负载」 | 同左；**但一条都没采到流量时改中性「暂无数据」** |
| 页脚三格 | 有流量 `115/126` / 最高 `47.4` / 下钻 `NMS` | 有流量 `115` / 最高 `47.4%` / 下钻 `NMS` |
| 口径行 | `链路采样 MM-DD HH:mm · 覆盖 115/126` | 不变（覆盖率的唯一出口） |
| 下钻 | `/myapp/?page=ipcore&lang=zh|en` | 不变 |

几个必须写清的选择：

- **大数字用 `totalEdges`（126），不是 `matchedEdges`（115）。** 「链路数」问的是这一层
  有多少条链路，那是拓扑事实；11 条暂时没有端口流量数据的链路仍然存在，只是不参与
  利用率统计 —— 覆盖率由口径行和页脚「有流量 115」交代，不能把它们从链路数里抹掉。
  这也与 DWDM 卡「大数字 = 有设计值的跨站链路数」的量级语义一致。
- **利用率没有删，退到页脚「最高」。** 用户要换的是主统计量，不是把利用率这个维度扔掉；
  `47.4%` 仍是同一次 `maxUtil`，页脚补了 `%`（卡面单位改成「条」后，不能只写裸数字）。
- **徽章在无流量数据时改「暂无数据」。** 改前 `matchedEdges=0` 时大数字是 `—`、徽章却
  仍按 `highEdges=0` 染绿「无高负载」——把「没采到」说成「没问题」。既然现在大数字固定
  显示链路总数，这个歧义会更容易被误读，故一并收口（`keybiz.noData`，中性色）。
- 卡名与数字必须同一件事：仍叫「利用率」却摆一个「126 条」，是比不改更糟的口径错误。

**一并修复（代码核对发现，不是用户报障）。** IP Core 卡自 2026-12-08 上线起，
`loadKeybizIpcore()` 只被 `loadKeybiz()` 带到，而 `loadKeybiz()` 只挂在
`visibilitychange` 上 —— 首屏放行的 `startHeavy()` 与 5 分钟告警档 `qcLoopAlarm`
**都漏了这张卡**。表现是新开标签页时卡片一直停在骨架屏，切走再切回才出数；这与
2026-12-08 记录里「跟 QC 告警 5 分钟档」的说法也不一致。本次把
`loadKeybizIpcore()` 补进这两处，验证时首屏（不切页签）直接出数。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr-data.js`：中英卡名 / `keybiz.sub` /
  `keybiz.ipcoreTip`，`KEYBIZ` 里 ipcore 的 `unit` 由 `keybiz.unitPct` 改
  `keybiz.unitLink`；
- `apps/portal/v3/olbrportal/assets/olbr.js`：`kbIpcoreCard`（大数字、页脚、无数据徽章）、
  `startHeavy()` / `qcLoopAlarm()` 补 `loadKeybizIpcore()`，相关注释；
- `apps/portal/v3/olbrportal/index.html`：`#keybiz` 容器注释；
- `apps/portal/v3/team_portal/assets/*`：由 `sync_team_assets.py` +
  `patch_team_portal.py` 重新生成，不手改；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-09，生产静态资产 + Playwright）。**
- 生产 7038 实测 `GET /api/ipran-topo/link-utilization?layer=ipcore`：
  `totalEdges=126, matchedEdges=115, highEdges=0, maxUtil=47.36,
  sampledAt=2026-12-09 19:30`。
- 真页面 `https://localhost/v3/olbrportal/`（1680×1050；Playwright 路由拦截**只**用于
  伪造登录态与回放上面这份 payload，不写服务端）**首屏不切页签**的第 5 张卡：
  - zh：`IP Core 链路数` / `126 条` / `链路采样 12-09 19:30 · 覆盖 115/126` /
    `无高负载` / `有流量 115 条链路` / `最高 47.4% 双向取大` / `下钻 NMS`；
    href `/myapp/?page=ipcore&lang=zh`；
  - en：`IP Core Links` / `126 links` / `Link sample 12-09 19:30 · coverage 115/126` /
    `No high load` / `With traffic 115 links` / `Peak 47.4% larger direction`；
    href `/myapp/?page=ipcore&lang=en`；
  - 两种语言 `pageerror` 均为 0；截图留在 `apps/portal/TMP/_ipcore_links_{zh,en}.png`
    （TMP 已被 `.gitignore` 覆盖，不入库）。
- 无流量数据态（把同一份 payload 的 `matchedEdges` 改 0、`maxUtil` 改 null 回放）：
  大数字仍是 `126 条`，徽章 `暂无数据`（中性色），页脚 `有流量 0 条链路` / `最高 —`。
- `node --check` 两份 `olbr.js`；`patch_team_portal.py --check` 与
  `sync_team_assets.py --check` 均显示与上游一致。

**回滚。** 还原 `olbr.js` / `olbr-data.js` / `index.html`，重跑
`sync_team_assets.py` + `patch_team_portal.py`；`loadKeybizIpcore()` 的两处调用属于
独立修复，可保留（回滚后卡面会回到 2026-12-08 的利用率口径）。

## 九之四十一、2026-12-14 「数据库统计不可用: HTTP 401」：主门户也改为 Cookie 换 myapp_session + 401 自愈

**现象。** `http://127.0.0.1/v3/olbrportal/` 的 Daily Operation 六张卡报
「数据库统计不可用: HTTP 401」，同一浏览器的 `https://localhost/v3/olbrportal/`
与 `https://192.168.100.20/v3/olbrportal/` 正常。nginx access log 对照：
`http://127.0.0.1` 下 `GET /uniplam/api/auth/me` 是 200（门户 Cookie 有效），
但 `GET /api/auth/me`、`GET /api/portal-qc/summary` 等全部 401，且**没有**
`POST /api/auth/portal-login`。

**根因。** 门户登录态 `olbr_token`（HttpOnly）与 my_app 数据接口认的
`myapp_session` 是两个独立 Cookie；`127.0.0.1`、`localhost`、`192.168.100.20`
各有自己的 Cookie 罐，不能互相补位。2026-12-09 门户会话迁到 Cookie 后，
主门户 `/v3/olbrportal/` 仍是旧链路：`probe()` 认到门户用户就直接 `start()`
取数，从不换 `myapp_session`。当时只有团队门户引 `team-session.js` 做会话预热，
主门户没引；于是「有门户会话、但没有/过期 my_app 会话」的 origin 上首屏
`/api/*` 全部 401（不只 QC，目录、KPI、关键服务等同样失败）。另两个 origin
正常只是那里此前已有有效的 `myapp_session`（或内嵌 iframe 慢一拍补种过），
不是 host/scheme 的差异。

**修复（只改静态门户壳，不重启后端/nginx，不改数据库与 Cookie 属性）。**

- `v3/olbrportal/assets/team-session.js` 提升为主门户与团队门户共用的上游资产，
  `sync_team_assets.py` 的 `PLAIN_SHARED` 负责复制到 `team_portal/assets/`。
  它不再读 `localStorage['liberia_noc_auth_v1']`（旧副本可能已死，塞进 body
  会顶掉仍有效的 Cookie），统一 `POST /api/auth/portal-login`、body `{}`，
  由后端 `portal_auth.portal_login` 回落到 `olbr_token` Cookie；
  并发去重、8s 超时；`retryOn401()` 只在明确 `HTTP 401` 时强制换一次会话并重试一次。
- 两处 `index.html` 都在 `assets/olbr.js` 之前加载该文件（团队门户原本已加载）。
  `v3/olbrportal/assets/olbr.js` 的 `boot()` 并行 `probe()` 与 `ensure()`，
  有有效门户用户后才 `envBadge()` + `start()`；`api()` 统一走 `retryOn401`；
  主门户登录成功后的回调补一次 `envBadge()`，避免首屏未登录时留下的红点不消失。
- `scripts/patch_team_portal.py` 删除旧的 `session-api-retry` /
  `session-boot-prewarm` 两个团队专有钩子：上游现已内置同一套逻辑，团队门户
  重新生成后直接用上游实现，避免双包/漂移；`globals.d.ts` 补 `OLBR_SESSION` 声明。
- 新增 `v3/portalSession.test.ts`（已登记进 `apps/portal/package.json` 的
  `npm test`）：Cookie-only 换会话、并发去重、失败重试、401 只重试一次、
  非 401 不重试、换不到会话不二次请求、bfcache、两处脚本加载顺序。

**验证（2026-12-14 17:41 UTC，生产静态资产 + 真实 Chrome 登录态）。**

- `http://127.0.0.1/v3/olbrportal/` 新开标签页：`/api/auth/me` 预热前仍为 401，
  随后 `POST /api/auth/portal-login` 返回 200，`GET /api/portal-qc/summary`、
  `/summary?only=alarm`、`/trend`、`/history`、`/api/portal-catalog` 等全部 200；
  Daily Operation 六张卡正常出数（Alarm 28 / TTs 24 / WOs 6 / CRs 9 / PMT 155 / SPMS 26），
  顶栏环境点为绿色，页面无「数据库统计不可用」。
- `POST /api/auth/portal-login` 空 `{}` 且无 Cookie 实测回 400「缺少门户 token」
  （不是 422），证明空对象可被接口接受、无 Cookie 时也不会发会话。
- `cd apps/portal && npm test`：94/94 通过（含本次新增 9 个用例）；
  `npm run lint` 通过；`npm run check:team-scope` 4 项全部通过；
  两份 `olbr.js` / `team-session.js` 的 `node --check` 通过。

**回滚。** 还原 `v3/olbrportal/assets/{olbr.js,team-session.js}`、两处 `index.html`、
两处 `globals.d.ts`、`scripts/{patch_team_portal.py,sync_team_assets.py}`、
`package.json` 并删除新增测试；重跑 `sync_team_assets.py` + `patch_team_portal.py`。
仅静态资产，无数据/结构迁移；回滚后旧页面刷新即回到旧行为（不换会话、不重试）。

## 九之四十二、2026-12-14 Benchmark 放大后按内容折行

Chrome 放大后，原 `.bf-row` 的两列 grid 把说明列压窄，而说明的 `nowrap`
继续向左溢出，遮住 `138.8` / `100.0` 等读数。改为可换行的 flex，品牌和
读数保持完整，说明按自然宽度申请空间，放不下就整块换行，极窄处仍可折行。
`.qc-card--bf .bf-spark-wrap` 用剩余空间沉到页脚上方，并保留 8px 内边距，
保持同排走势图对齐。仅改变布局，不改取数、口径或链接。

本机可复用诊断脚本 `TMP/_check_benchmark_layout.py` 使用实际门户 CSS 与六张
Benchmark 示例卡，在不访问业务接口的 Chrome 中核对文字矩形、卡片边界、
横向溢出及同排图位置。常规矩阵为 320～2560px 的 23 档 × 中英 × 明暗，
共 92 组；`--hd` 另模拟 1080P 下 100% / 125% / 150%，共 12 组。
这是隔离布局检查，不能替代生产业务或真实屏幕缩放验收。

## 九之四十五、2026-12-15 GIS Map「IP」页签收成纯地图

**需求（用户原话）。**「`https://192.168.100.20/v3/olbrportal/` 的 FIS MAP 的 IP
页签里面要只显示地图组件，其他都不要显示」。线上该栏标题即 `GIS Map`（`FIS MAP`
为用户笔误）；「IP」指 `olibTopo_v2` 的 Geographic map 页签。

**改前现状。** IP 页签只隐藏了页面里的四视图 Segmented（`OLIBV2_IP_ONLY_CSS`），
其余仍是 `?page=olibTopo_v2` 的完整业务页：顶部工具栏（站点/链路统计、PDF 链路
与只看有流量两个开关、重置视图按钮）、右侧「站点查询 / 站点详情 / 图例」整列、
底部口径说明入口都在。730×858 的 iframe 里地图卡只有 730×601，右侧栏被窄屏
`@media` 折到地图下方，页面总高 1955px、需在 iframe 内滚动。

**做法（只改门户静态资产，my_app 一行未动、无需重新构建前端）。**
`v3/olbrportal/assets/olbr-data.js` 的 `MAP_TAB_CSS['olibTopo_v2']` 改用重写的
自包含样式 `OLIBV2_MAP_ONLY_CSS`（原变量名 `OLIBV2_IP_ONLY_CSS`）：

1. 隐藏 `.olibv2-toolbar`、`.olibv2-pane-side`（站点查询、详情、图例）与
   `.olibv2-foot`（口径说明入口）；它们里面的按钮、开关、文字一并不可见。
2. 照 `PL_MAP_ONLY_CSS` 的既有做法不依赖 flex 高度链：`main#main-content` 与
   地图卡逐层 `position:absolute; inset:0` 钉满，`.olibv2-map-wrap` 与
   `.leaflet-container` 同样铺满；窄屏页面自带的 `@media`（height:auto、
   62vh 下限）因此不再影响嵌入形态。
3. 保留地图组件本体：底图、县界、站点、链路、Leaflet 自带缩放按钮与署名；
   点站点 / 点链路的原有交互不变。不套 `MAP_STRIP_CSS`（那份为 gis / person
   等旧页结构而写，含 Alarm 专属位移与浮层规则）。

只注入门户 iframe 的 document（`frameCss()` → `#olbrStrip`，仍走既有
`wireMap` 的 load + 定时重放时序）；直开 `/myapp/?page=olibTopo_v2` 仍是完整业务页。
`v3/team_portal/assets/olbr-data.js` 由 `sync_team_assets.py` 同步（团队门户的
可见范围仍由团队矩阵过滤）；`olbr.js` 未改，无需重跑 `patch_team_portal.py`。

**验证（2026-12-15，本机回环 127.0.0.1:7090 的真实 my_app 构建产物）。**
把 `olbr-data.js` 实际求值出的 `MAP_TAB_CSS['olibTopo_v2']` 注入同源文档，模拟
门户 iframe 的样式注入，四档视口 730×858 / 885×858 / 560×700 / 1100×800 全部通过：
`.leaflet-container` 的矩形恰为整张视口（四档分别为 730×858、885×858、560×700、
1100×800），`.olibv2-toolbar` / `.olibv2-pane-side` / `.olibv2-foot` 均
`display:none`、矩形为 0；文档滚动尺寸等于视口，无内部滚动；缩放按钮两颗、
缩放控件与瓦片可见；可见文字只剩县名、站名、缩放与 Leaflet 署名。
`node --check`（上游与团队门户两份 `olbr-data.js`）、
`npm run check:team-scope`、`check:docs`、`check:v3-i18n`、`check:i18n`、
`npm run lint` 与 `agent-done-check`（默认与 `--full`；其中 4 条 my_app 既有
失败与本改动无关，已在任务 worktree 的本地基线中登记）通过。未使用真实登录态访问
`/v3/olbrportal/` 页面（无可用门户会话）；门户壳注入路径与既有 2026-12-03
版本相同，只替换 CSS 字符串。

**回滚。** 还原上游 `olbr-data.js` 的 `OLIBV2_MAP_ONLY_CSS` 定义及
`MAP_TAB_CSS['olibTopo_v2']` 引用，重跑 `sync_team_assets.py`；只改 nginx
直接 alias 的静态资产，不涉及数据库、nginx 配置或服务重启。

## 九之四十三、2026-12-14 内嵌内容提供加载入口与状态反馈

**确定的空白原因。** 知识问答为节省内存，初始只写 `data-src`，等用户主动
进入才加载；原来的激活器监听父面板 `pointerdown`，而 iframe 内部的点击
不会冒泡给父文档，点击白区不能激活。地图、报告、CCH 也沿用同一内存闸门，
未加载或回收时需要可理解的状态，不能留一个没有说明的空文档。

**实现边界。** 新增共享资产 `embed-state.js`，两处 HTML 在 `olbr.js` 前加载，
由 `sync_team_assets.py` 同步。`armEmbed` 在延迟闸门前登记状态层，原生按钮
支持鼠标、Enter、Space；保留 LCP 闸门、15 秒离屏回收以及已使用问答/CCH 的
粘滞策略。状态层是 iframe 的兄弟节点，不移动或替换 iframe，CCH 的双页签
仍在原有 `.cch-pane` 中。加载时使用原生 `progress`，30 秒仍未就绪则提示
可继续等待或重试，不自动重试或取消原请求；同源 React 空 `#root` 等挂载后
才移开状态层，慢请求稍后成功也能继续显示。仅用户在状态层操作时移交焦点，
后台自动加载不抢焦点；中英状态文案随语言更新。

**验证边界。** 本机 `python TMP/_check_embed_states.py` 离线提取实际
`armEmbed`、QA 父监听器和 `cchPaneHtml`，用实际共享脚本、CSS、双语字典测试
13 组行为：鼠标、两种键盘激活、不重复加载、慢加载与晚到挂载、重试、合成
error 事件、切语言、四类自动装载、报告回收后返回，以及问答输入现场保留。
脚本与截图只留本机 TMP，不入库。iframe 的 `load` 事件不能证明 HTTP 200、
认证成功或业务接口就绪，跨域内容也不能读取；合成 error 检查仅证明状态分支，
不得写成真实权限/网络故障已修复。生产各业务页仍需独立验收。

**回滚。** 还原本次上游 JS/CSS/字典、两份 HTML 和同步清单，重跑
`patch_team_portal.py` 与 `sync_team_assets.py`；不涉及数据库、nginx 或服务重启。

## 九之四十四、2026-12-15 「关键服务监控」IP Core 卡名改为 IP Core Links Utilization

**需求（用户原话）。**「`https://192.168.100.20/v3/olbrportal/`的 Key Services Monitoring
里面 IP CORE 的卡片名字改成”IP Core Links Utilization“」。

**改动。** 只改 IP Core 卡的显示名（`keybiz.ipcore`）：
英文 `IP Core Links` → `IP Core Links Utilization`，中文 `IP Core 链路数` →
`IP Core 链路利用率`（沿用 2026-12-06 首次改名的中文译名）。卡片数据口径与下钻均未改动：
大数字仍是本层链路总数（`totalEdges`），利用率仍在页脚「最高」，徽章仍是 ≥70% 的链路条数。

**改动文件。**
- `apps/portal/v3/olbrportal/assets/olbr-data.js`：中英 `keybiz.ipcore` 卡名与相关注释；
- `apps/portal/v3/olbrportal/assets/olbr.js`：注释中的卡名同步（无逻辑改动）；
- `apps/portal/v3/olbrportal/index.html`：`#keybiz` 容器注释同步；
- `apps/portal/v3/team_portal/block-manifest.json`：块标题同步；
- `apps/portal/v3/team_portal/assets/olbr-data.js` / `olbr.js`：由
  `sync_team_assets.py` + `patch_team_portal.py` 重新生成，不手改；
- `apps/portal/docs/architecture.md`：本记录。

**验证（2026-12-15，生产 80/443 静态资产 + 本地字典求值）。**
- `https://192.168.100.20/v3/olbrportal/` 与 `assets/olbr-data.js` 均返回 HTTP 200；
  live 响应同时含 `'keybiz.ipcore': 'IP Core Links Utilization'` 与
  `'keybiz.ipcore': 'IP Core 链路利用率'`。
- Node 求值 `window.OLBR_DATA.S`：zh = `IP Core 链路利用率`，en = `IP Core Links Utilization`；
  `KEYBIZ` 的 ipcore 条目仍为 `kind='ipcore'`、`unit='keybiz.unitLink'`、`page='ipcore'`。
- 主门户与团队门户的 `olbr-data.js` 哈希一致；`node --check` 四份静态 JS 通过。
- `npm run check:v3-i18n`、`check:team-scope`、`check:docs`、`check:i18n`、`lint` 通过；
  `node ops/deploy/agent-done-check.mjs` 六道快守卫通过。

**回滚。** 还原上述源码文件，重跑 `sync_team_assets.py` + `patch_team_portal.py`；
只改 nginx 直接 alias 的静态资产，不涉及后端、nginx 配置或服务重启。

## 九之四十六、2026-12-15 CXO 门户：GIS MAP 仅 Packet Loss / MW / Coverage&User，Knowledge Q&A 换成 Customer Complaint Handling 并与 GIS MAP 同一行

**需求（用户连续确认，最终口径）。**「`https://192.168.100.20/v3/cxo_portal/` 的 GIS MAP
去掉 Person 和 Person，Knowledge Q&A 换成 Customer Complaint Handling，GIS MAP 和
Customer Complaint Handling 要放到一行」；随后先明确「GIS Map（只要 3 个）：Alarm、MW、
Coverage&User」，最终再次改为「GIS MAP 现在只有 3 个页签换成 Packet Loss，MW、
Coverage&User」。线上最初实测 GIS MAP 有 Alarm / Person / Power / MW / Coverage&User，
后来其它并行任务又给 cxo 勾上了 IP（`olibTopo_v2`）与 Packet Loss；本次按**最新**口径
只保留 `packet_loss`（页签显示 Packet Loss）、`mwRealTime`（MW）、`coverage`
（Coverage&User）三项，Alarm（`gis`）也被移除；视觉顺序按用户点名固定为
**Packet Loss → MW → Coverage&User**。
Knowledge Q&A 整块不显示，Customer Complaint Handling 接替 Knowledge Q&A 原来在地图
右侧的位置，与 GIS MAP 同一行。其它团队不受影响。（中间几轮曾落成「QA 隐藏 + CCH
独占一行」与「QA 与 CCH 并排」，均已被本最终版取代。）

**可见性矩阵（只动 cxo）。**

- `v3/team_portal/scope-map.json` 的 `matrix`：cxo 的 `map` 域只留 `packet_loss`、
  `mwRealTime`、`coverage`；`map.gis`、`map.person`、`map.ipt_power`、`map.olibTopo`、
  `map.olibTopo_v2` 都不含 `cxo`；`cch.cch` 追加 `cxo`；
  `qa` 域全部子键去掉 `cxo`（`rag` / `assistant` 原先包含，`eflow` / `master_site`
  保持不含）。任何 `qa` 子键残留 cxo 都会让 `SCOPE.ok('qa')` 为 true，问答面板与
  右下角 Quick Q&A 助手都不会隐藏。
  重跑 `gen_team_matrix.py` 更新静态生成物 `team-matrix.js`。
- 运行时矩阵以 SQLite 的 `team_scope` 为准。事务内改写 `.20` 的
  `apps/portal/auth-data/portal-auth.db`（改前用 SQLite backup API 备份到
  `auth-data/backups/`）：map 域只让 packet_loss / mwRealTime / coverage 保留 cxo，
  清掉 gis（Alarm）以及 person / ipt_power / olibTopo / olibTopo_v2；
  cch.cch 追加 cxo；qa 域全部子键去掉 cxo，**包括运行时库残留、已无渲染点消费的旧键
  `qa.vmax`**。不重启 9267，刷新页面即生效。

**布局（纯 CSS，CXO 专有）。** 矩阵只管显隐；DOM 里 `#qaSlot` 在 `.maprow` 第二列
（与地图同行），`#cchSlot` 在 `.qarow > .qarow-col` 里（地图下一行）。QA 隐藏后原有
规则会把地图拉成整宽、CCH 独占下一行；要让 CCH 坐进地图右边，必须调整版式。

- `v3/team_portal/assets/cxo-support-row.css`（2026-12-15 新增并最终定型），在团队门户
  `index.html` 的 `team-layout.css` 之后引入；`olbr.js` 渲染逻辑一行未改。
- 规则只在 `html[data-team="cxo"]`、`#qaSlot` 已隐藏（`[hidden]` 或
  `[data-tl-off]`）、`#cchSlot` 可见（非 `[hidden]`、非 `[data-tl-off]`）且
  `.qarow` 的 `#emailSlot` / `#ossSlot` 都未显示时生效：`main` 临时改两列 grid，
  `.maprow` / `.qarow` / `.qarow-col` 设 `display:contents`（DOM 不移动，节点引用与
  事件绑定不变）；地图槽位 `.map-slot` 固定左列、`#cchSlot` 固定右列，同一行自动等高；
  其它直属区块各占满整行。≤1200px 与原有断点一致退回上下叠放。其它团队、其它矩阵
  组合完全走原规则。
- 结果：GIS MAP 在左（半栏，不再是整宽），Customer Complaint Handling 在右与地图同行；
  Knowledge Q&A 面板与 `Ask assistant` 悬浮助手均不出现。
- 页签顺序（2026-12-15 用户点名 Packet Loss 在 MW 前）：MAP_TABS 全局顺序都是
  MW 在 Packet Loss 前，只靠矩阵会显示 MW → Packet Loss → Coverage&User。因此在同一
  CSS 文件末尾对 `html[data-team="cxo"] #l0Map .tabs .tab[data-map]` 设 flex `order`
  （Packet Loss=1、MW=2、Coverage&User=3，其它=9）：只改变 CXO 的视觉顺序，不移动
  DOM、不影响其它团队；DOM 顺序仍是共享 MAP_TABS 的原顺序。

**验证（2026-12-15，生产页面实际刷新）。** Chrome 无障碍树读回：GIS MAP 组
bounds `[x=35, y=1221, w=1232, h=931]`，Customer Complaint Handling 标题
bounds `[x=1301, y=1239, w=180, h=18]` —— 同一行、左右各半栏；GIS MAP 的 TabItem
**恰好只有 3 个：Packet Loss（x=51）、MW（x=136）、Coverage&User（x=189），
三个 y 均为 1266，视觉顺序即 Packet Loss → MW → Coverage&User**（无 Alarm、Person、
Power、IP；DOM 顺序/键盘焦点仍是 MAP_TABS 的 MW → Packet Loss → Coverage&User）；
页面无 `Knowledge Q&A` 标题、无 `Ask assistant`；出现 `Customer Complaint Handling`
及 CDR / Location 页签。生产截图确认地图左、CCH 右。`node scripts/check-team-scope.mjs`
四检全过；`python scripts/gen_team_matrix.py --check`、`python scripts/check_scope_coverage.py`
通过；`npm test` 97/97 通过；`agent-done-check --full` 结果见交付记录（隔离 worktree
中 my_app 的 live 数据用例受缺少真实 db/.env 影响，与本次只动门户静态配置/CSS无关）。

**回滚。** 恢复 `team_scope` 行的改前 SQLite 备份（本次把 Alarm 换成 Packet Loss 的
改前备份 `portal-auth-20261215-201140-pre-cxo-map-packetloss.db`；上一轮三页签改前
`portal-auth-20261215-160316-pre-cxo-map-three-tabs.db`；布局改前
`portal-auth-20261215-154951-pre-cxo-map-cch-row.db`；完全回到原始状态用
`portal-auth-20261215-152443-pre-cxo-cch.db`），或回退 `scope-map.json` 的 `matrix`
后重跑 `gen_team_matrix.py` 并同步数据库；删除 `cxo-support-row.css` 及 index 中的
一行 link 即可恢复原版式。不涉及服务重启或 nginx 配置。

## 九之四十七、2026-12-15 SMC 门户的 GIS Map / Knowledge Q&A 页签与主门户一致

**起因。** 用户要求 `/v3/smc_portal/` 的 GIS Map 和 Knowledge Q&A 页签「加全」，
与 `/v3/olbrportal/` 的一样。

**根因。** 两个区域的页签代码和 i18n 文案在团队门户里早已齐全（`MAP_TABS` 与
`qaItems()` 由 `patch_team_portal.py` / `sync_team_assets.py` 从上游同步），缺的
只是可见性矩阵对 smc 放行：上游不读矩阵（`SCOPE` 为 null）恒显示全部页签，
smc 在矩阵里只勾了部分子键。

**做法（渲染代码零改动）。** 只改唯一真相源 `v3/team_portal/scope-map.json` 的
`matrix`，给 smc 补勾以下子键并重跑 `gen_team_matrix.py` / `patch_team_portal.py`：

- GIS Map：`olibTopo_v2`（IP / 地理拓扑）、`packet_loss`（PL）。连同原有
  `gis` / `person` / `ipt_power` / `mwRealTime` / `coverage`，共 7 个页签；
- Knowledge Q&A：`master_site`（Master Site）。`eflow` / `rag` 与悬浮入口
  `assistant` 原本已勾；再加上沿用 `map.olibTopo` 判据的 `mw_topology` /
  `fiber_topology`，共 5 个页签。
- 运行时矩阵以 SQLite 的 `team_scope` 为准，`teamScopeDb.load()` 只补库里缺失的
  键、不覆盖已有值；只改 JSON/生成物不会改变已经在运行的门户。故同时在 `.20`
  的 `apps/portal/auth-data/portal-auth.db` 的 `team_scope` 行，在
  `BEGIN IMMEDIATE` 事务内读取当前矩阵并只给 smc 追加上述 4 个子键
  （`map.olibTopo` / `map.olibTopo_v2` / `map.packet_loss` / `qa.master_site`），
  其他团队（含刚由并发任务调整的 cxo）与其他域的勾选原样保留。改前用 SQLite
  backup API 备份到 `auth-data/backups/`。无需重启 9267，刷新团队门户页面即生效。

**验证。** `check-team-scope.mjs` 四检全过、门户 `npm test`、`check:docs` 通过；
另从 SQLite 读回运行时矩阵确认 smc 的 map / qa 勾选与上游 `MAP_TABS` / `qaItems()`
在 `SCOPE=null` 时的页签集合同为 7 + 5，并用 Playwright 对两页做页签对照（见交付记录）。

**合线说明。** 本次合并最新 `platform/main` 时保留了主线九之四十四（IP Core 卡名）
与九之四十六（CXO 版式与矩阵）两节，本记录编号由九之四十四顺延为九之四十七。
`scope-map.json` 当时保留 cxo 的 map 为 `gis` / `mwRealTime` / `coverage`、
qa 全部隐藏、cch 追加 cxo，以及 smc 新增的 4 个子键（随后 cxo 的 map 又按九之四十六的最终口径改为 `packet_loss` / `mwRealTime` / `coverage`，以最新矩阵为准）。

## 九之四十八、2026-12-15 fo / bo 的 Auto Report 与 CCH 高度减半、LOCATION 地图随面板适配

**起因（用户原话）**：「/v3/fo_portal/ 的 Auto Report 和 Customer Complaint
Handling 高度减少一半。注意 Customer Complaint Handling 里面的 LOCATION 地图
要适配好，不要过大。/v3/bo_portal/ 页面的 location 地图存在相同的问题。」

**根因。** CCH 的 `Location` 页签是内嵌 `/myapp/?page=location&locmap=1` 的
iframe，`.canvas` 的 `min-height: var(--qarow-h)`（860px）撑起 953px 的面板，
iframe 与 my_app 侧地图又都按 100% 高度铺满 —— 地图大小完全由 CCH 面板决定。
改动前 1600px 视口实测：fo 的 Auto Report 与 CCH 均为 953px；bo 的 Auto Report
已是 469px，但 CCH 跨两行仍为 953px（Location 地图 730×858px）。

**改动（2026-12-15）。** 只动 `apps/portal/scripts/sync_team_assets.py` 的
`CSS_TEAM_SUFFIX`，再由脚本重新生成 `v3/team_portal/assets/olbr.css`（DOM、
JS、上游 `/v3/olbrportal/` 一行未改）：

- 在原有「Auto Report、CCH、OSS 三块都可见」判据上追加 `html[data-team="fo"]`
  与 `html[data-team="bo"]`，桌面 `min-width: 1201px` 生效：Auto Report 与 CCH
  面板固定为 **477px**（原 953px 的一半）；`.canvas` 的 860px 下限撤到 0，
  由 `flex:1` 吃满面板剩余高度（Auto Report 画布约 386px，CCH 画布 384px）。
- Auto Report 的 10 行在半高容器内放不下：画布改为纵向滚动、表头 sticky
  固定。CCH 的两个页签 iframe 仍是 100% 铺满画布，Location 地图实测为
  **730×382px**（宽 1600px 时）；my_app 侧有 ResizeObserver + invalidateSize，
  地图随 iframe 新尺寸重排，不再出现 858px 的巨型地图，也不溢出面板。
- bo 的 11-11 专用版（左列 Auto/OSS 各半、CCH 跨两行保持 953px）被本次要求覆盖：
  bo 与 fo 统一为**第一行 Auto Report | CCH（各 477px），第二行 OSS Portal
  Login 跨满整行**。这是用户 2026-12-15 对 11-11「bo 的 CCH 高度不变」的更新，
  不要再恢复旧版。
- flm（无 CCH）、smc（无 Auto Report）、cxo（只剩 OSS）不满足三块判据，
  以及 `≤1200px` 的单列版面均一像素不变。

**验证。** 本机隔离探针用团队门户真实静态壳（worktree 内的 `v3/team_portal/`）
+ 本机回环 `127.0.0.1:7090` 的 my_app 页面/API 渲染，不读不写生产库：
- 1920 / 1600 / 1366 / 1280 / 1201 五档视口 × fo/bo：Auto Report 与 CCH
  面板均为 477px，CCH iframe 与 Location 地图均 382px 高，无横向溢出；
- fo 的 Auto Report 画布 `scrollHeight 412 / clientHeight 384`，滚到底后
  第 10 行报告完整可见；CDR iframe 内 `main` 可滚动（`scrollHeight 1523 /
  clientHeight 382`）；CDR ↔ Location 来回切换尺寸保持；
- `python scripts/sync_team_assets.py --check` 与
  `node scripts/check-team-scope.mjs` 通过（生成物与脚本一致）；
- 这是隔离布局验证，不等于已登录生产账号的最终视觉验收。

**回滚。** 还原 `apps/portal/scripts/sync_team_assets.py` 的 `CSS_TEAM_SUFFIX`
并重跑 `python scripts/sync_team_assets.py`（或 revert 本次提交）。仅静态
CSS，不涉及数据库、nginx 配置或进程重启。


## 九之四十八、2026-12-21 Key Services Monitoring 增加 Top APP 流量卡

**需求。** 在 `/v3/olbrportal/` 的 Key Services Monitoring 区域、VIP Link 卡片前
加入基于 my_app `?page=vmax_topapp` 的数据概览。

**展示与数据边界。** 新卡名为 Top APP Traffic（中文「Top APP 流量」）：大数字显示
`/api/vmax-cxo-dashboard/summary` 的 `summary.trends['91']` 中最新 D0 总流量；页脚显示
Video APP（7 个）与 Social Traffic APP（2 个，Facebook Social、YouTube Social）的数量，
分类与 my_app `?page=vmax_topapp` 的页签同源，点击整卡进入该页查看各 APP 趋势。源页面把
D0 / D1 / D7 序列分别乘以各 APP 的占比，而占比是独立分摊系数、不是互斥分桶；门户
因此只展示未分摊的总量，不复制占比表，也不把 APP 值相加。

**异常判定。** D0 是进行中的当日序列，尾部尚未到的时间档为空；先取 D0 序列最后一个
有效点的索引，再让 D1 / D7 只读同一索引（同一时刻档），不能各自取序列末点，否则会拿
今天当前档去比上周整日末档。D0 与 D7 同档都有值且 D7 大于 0 时，按
`(D0 − D7) / D7 × 100` 计算变化率；D0 较 D7 下降至少 20% 标红提示异常，其余显示
变化率；同档缺值或 D7 不大于 0 时显示「7 天前同一时刻档不可用」，不以 0 代替，也不
回退到其他时刻。卡片 tooltip 注明同一时刻档对比与原始 D0 / D7 总值。接口失败保留
行内错误状态。

**刷新与布局。** 首屏 heavy 阶段加载，切回标签页时随关键服务行补取，之后跟随每小时
全量刷新档；避免为这张概览卡每 5 分钟重复拉取 91 天序列。桌面六卡单行；1200px 与
760px 断点继续为三列与两列。

**改动文件。** `v3/olbrportal/assets/olbr-data.js`（中英文案与顺序）、
`v3/olbrportal/assets/olbr.js`（趋势取数、渲染、错误状态与刷新）、
`v3/olbrportal/assets/olbr.css`（六列桌面布局），以及团队门户脚本同步生成的
`v3/team_portal/assets/olbr-data.js`、`v3/team_portal/assets/olbr.js`、
`v3/team_portal/assets/olbr.css`，和本记录。

**风险与回滚。** 只读 my_app 现有摘要接口；不改 API、VMAX 数仓、nginx 配置或生产进程。2026-12-21 按用户要求将三个主门户静态资源同步到生产 alias，直接请求 JS / 字典 / CSS 均为 HTTP 200，无需重启服务。回滚时还原主门户与团队门户的六个静态资源文件，或 revert 合并提交。

## 九之四十九、2026-12-24 MsPortal 查看器侧栏按角色显隐（admin 默认收起，非 admin 不渲染）

**背景。** 用户从门户打开 `/MsPortal/viewer.html?no=90&gid=BO%20View&lang=en` 又看到左侧看板目录。
调查发现这层目录是查看器自己的 `#sidebar`，原先对所有登录用户默认展开、折叠状态也不保存；
而“非 admin 不显示目录”只做在 my_app `App.tsx`（`siderLocked = inFrame || role !== 'admin'`），
对查看器外壳无效。

**决策（用户明确口径）。** admin 默认收起、可点工具栏折叠按钮展开；非 admin 的侧栏与折叠按钮都不渲染。
`viewer.html` 初始即给 `#sidebar`、`#toggleSb` 加 `hidden`、`body` 带 `sb-collapsed`，
鉴权完成前不显示（避免非 admin 闪目录）；`viewer.js` 在 `resolveIdentity()` 拿到身份后调用
`applySiderRole()`：仅 `portalUser.role === 'admin'` 时移除两处 `hidden`，否则保持 `hidden`
（含未登录）。收起状态只在本次文档内存中，刷新/重开回到默认收起，不写 `localStorage`。
回归用例登记在 `MsPortal/viewerSiderRole.test.ts` 并纳入 `apps/portal` 的 `npm test`。

**风险与回滚。** 只改 MsPortal 静态壳与一个测试，不碰 my_app、后端、nginx 或数据库；
回滚时还原 `viewer.html`、`assets/viewer.js`、`package.json` 并删除测试文件。

## 十、相关文档

| 内容 | 去哪里 |
| --- | --- |
| 全域拓扑与 my_app 架构 | `D:\01_RPA\architecture.md` |
| my_app 内部架构 | `Task\my_app\docs\manual\02-architecture.md` |
| 配置项与优先级原文 | `src\config.ts` 顶部注释 |
| 组件 API | `component-api.md` |
| 开发与部署 | `development.md` / `README.md` |
| 鉴权开关 | `D:\01_RPA\AUTH_SWITCH.md` |

> **工具负责整理，人与 AI 负责协作执行。**
