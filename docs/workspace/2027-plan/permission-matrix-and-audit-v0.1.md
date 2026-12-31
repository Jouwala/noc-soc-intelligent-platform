# 权限矩阵与审计责任 v0.1

> 基准日：2026-12-30（UTC）；2026-12-31 增补 A-01/A-02 整改结果。范围：统一门户（`apps/portal`）与 my_app（`apps/my_app`）的登录、角色、团队与特权写接口。
> 依据：代码现状 + `apps/my_app/docs/manual/05-security-and-credentials.md` + 2026-12-30 的只读审计快照。
> 本文不记录账号名、邮箱、口令、Token 等敏感值。

## 一、身份来源与运行开关

| 项目 | 现状 | 证据 |
| --- | --- | --- |
| 账号唯一真相源 | 统一门户 `auth-data/portal-auth.db`；my_app 不自建账号库 | `apps/my_app/docs/manual/05-security-and-credentials.md:7-26` |
| 门户角色 | `admin` / `viewer` | `apps/portal/server/auth/types.ts`、`store.ts` |
| 团队归属 | 账号可归属 `fo` / `bo` / `flm` / `smc` / `cxo`；无团队账号进不了团队门户 | `apps/portal/server/auth/routes.ts:250-304` |
| my_app 会话 | 复用门户登录态；门户 token 回调验证后换 my_app HttpOnly 会话 Cookie | `apps/my_app/backend/services/portal/portal_auth.py` |
| 本机直连 | 回环对端且**无任何转发头**才算本机；可跳过 my_app 会话与 `require_protected` | `apps/my_app/backend/security.py:140-180`、`main.py:517-520` |
| 机器令牌 | 正确 `X-API-Token` 可满足 `require_protected`；不改变用户会话判定 | `apps/my_app/backend/security.py:167-216` |
| 鉴权总开关 | 缺省开启；当前生产经 nginx 未登录访问 `/api/tasks`、`/uniplam/api/auth/me` 均返回 401；未发现根目录 `auth-switch.json` | `apps/my_app/backend/auth_switch.py:12,135`；2026-12-30 实测 |

## 二、权限矩阵（现状）

图例：`✓` 允许；`✗` 拒绝；`△` 有范围限制；`!` 仍待 A-02 逐条核实的潜在缺口。

| 能力 / 资源 | 未登录（远程） | viewer | admin | 本机直连 / API Token | 说明 |
| --- | --- | --- | --- | --- | --- |
| 登录、注册申请、找回密码、健康检查 | ✓（公开端点） | ✓ | ✓ | — | `/api/auth/`、`/api/health` 在 `main.py:482-496` 放行清单内 |
| 门户默认目录读取 | ✗ | ✓ | ✓ | — | `portalDefault.ts:129-135` 任何已登录用户可读；未登录 401 |
| 门户默认目录保存 | ✗ | ✗ | △ 仅本机回环来源 | — | `portalDefault.ts:150-160` 需 admin 且 `isLocalhostSaveRequest` |
| 团队门户入口 | ✗ | △ 仅本队 | ✓ 任意队 | — | nginx `auth_request` 调用 `/team-gate/<team>`；管理员放行但内容按 URL 团队过滤（`routes.ts:250-304`） |
| 团队可见性矩阵 | ✗ | △ 只拿本队过滤后的矩阵 | ✓ 完整矩阵 | — | `routes.ts:552-572`；管理写入 `POST /team-scope` 仅 admin（`:590-591`） |
| 门户用户管理（建号、改角色、删号、重置密码、审批） | ✗ | ✗（仅本人改密/资料） | ✓ | — | `routes.ts:717-835`；最后一个管理员不可删除（`:811`） |
| 用户资料白名单 `allowedGroups` / `allowedCards` | — | 仅由门户 UI 过滤卡片 | 同左 | — | `App.tsx:711-724` 前端过滤；my_app 读接口不识别这两个字段，**不是服务端数据边界** |
| my_app 业务数据读取 | ✗（公开清单除外） | ✓ 任意已登录会话 | ✓ | ✓ | 中间件只判“有无会话”（`main.py:498-527`）；无团队/白名单维度 |
| my_app `require_protected` 写/导入/触发/任务配置 | ✗ | ✗ 403 | ✓ | ✓（本机直连或有效 `X-API-Token`；token 不改变会话判定） | `security.py:183-216`；2026-12-30 基线 38 条（34 装饰器 + 4 函数签名依赖）；2026-12-31 A-01 新增 12 条装饰器依赖、A-02 新增 13 条装饰器依赖；当前共 63 条（59 装饰器 + 4 函数签名） |
| my_app A-02 已分级的其余写接口 | ✗（仍需会话） | △ 需保护的 13 条已 403；其余 54 条按台账保留业务/已有判权 | ✓ | ✓ | 初筛 69 条逐条登记于 A-02 台账：13 条补 `require_protected`、2 条已有签名依赖、23 条已有独立判权、31 条保留普通业务；未保护集合由测试锁死 |
| 用户反馈：提交 / 查看 | ✗ | △ 仅本人提交与附件 | ✓ 全量 | ✓ 视为管理员 | `routers/feedback.py`；`_actor` / `_require_admin`，这是当前少数按角色分权的业务接口 |
| 用户反馈：处理 / 删除 / 改状态 | ✗ | ✗ 403 | ✓ | ✓ | `routers/feedback.py:459-500` |
| 凭据：列表、显示明文、修改、连接测试、清锁 | ✗ | ✗ 403 | ✓ | ✓ | `routers/credentials.py` 全部端点已挂 `require_protected`（2026-12-31 A-01） |
| 任务：立即执行 / 停止 | ✗ | ✗ 403 | ✓ | ✓ | `routers/tasks.py:149-157` |
| 任务：改 cron / 启停 | ✗ | ✗ 403 | ✓ | ✓ | `routers/tasks.py` 的 schedule/toggle 已挂 `require_protected`（2026-12-31 A-01） |
| 远端主机设置、邮件收件人 | ✗ | ✗ 403 | ✓ | ✓ | `routers/settings.py` 的 PUT / test-connection、`routers/email_recipients.py` 全部端点已挂 `require_protected`（2026-12-31 A-01）；GET remote-host 保持会话级只读 |
| 操作审计 | 无 | 无 | 无专用审计 | 无 | 未发现通用操作审计表/接口；只能依靠应用日志与进程日志 |

## 三、本轮审计发现（按优先级）

### P0 · 任意登录会话即可触达的高风险写/读接口（2026-12-31 A-01 已修复）

2026-12-30 审计时，以下接口只受全局会话中间件保护，**未挂 `require_protected`，函数内也未做 admin 判断**，viewer 账号即可调用：

1. `GET /api/credentials`（凭据组列表）、`GET /api/credentials/{key}/reveal`（明文凭据）、`PUT /api/credentials`、`POST /api/credentials/test`、`POST /api/credentials/{key}/clear-lock`；
2. `POST /api/tasks/{task_id}/schedule`、`POST /api/tasks/{task_id}/toggle`（改调度/启停）；
3. `PUT /api/settings/remote-host`（改远程主机，可能影响后续采集与写入去向）、`POST /api/settings/test-connection`（对指定主机发起连通性探测）；
4. `GET /api/email-recipients`（收件人名单）、`PUT /api/email-recipients`、`POST /api/email-recipients/reset`（改邮件主送/抄送名单）。

**整改结果（Issue #558）**：以上 12 条路由（9 条写/动作 + 3 条敏感读）已全部显式挂 `dependencies=[Depends(require_protected)]`。远程未登录仍由会话中间件返回 401；已登录 viewer 返回 403；本机直连与 admin 会话放行，正确 `X-API-Token` 满足该依赖但不改变远程会话要求。回归测试见 `apps/my_app/tests/test_require_protected_wiring.py`（AST 接线守卫 + 分身份行为测试，2026-12-31 本地 10 项通过）。

**残留**：设置页仍对 viewer 显示前端入口，直接访问会看到 403；服务端权限已强制，但按角色隐藏/只读态属于前端体验整改，不把前端隐藏当作安全边界。

**A-02 整改结果（2026-12-31）**：对 2026-12-30 初筛的 69 条写接口逐条分级，台账见 `docs/workspace/2027-plan/permission-a02-write-endpoint-inventory-v0.1.md`。结论：13 条补 `dependencies=[Depends(require_protected)]`（模型对比、删共享分析归档、批量关工单、电话/短信外呼、KML 导入/重建、实时代理启停、表导入、NUR 排除名单导入、UME 同步、原生看板预热）；2 条函数签名已用 `require_protected`；23 条已有管理员/参与人/业务判权；31 条为只读计算、个人数据或普通业务流程并逐条记录理由。回归测试 `apps/my_app/tests/test_require_protected_a02.py`（AST 全量写路由守卫 + 13 条 401/403/admin 行为，2026-12-31 本地 5 项通过）确保未保护写接口集合与台账一致，新增未分级写路由会被拦下。A-02 状态为“代码与测试完成，随 PR 合并自动部署后生效”。

### P1 · 白名单/团队维度尚未成为数据访问边界

- `allowedGroups` / `allowedCards` 只在门户前端隐藏卡片；`my_app` 读接口不接受这两个字段，登录用户可直接调用接口/深链。
- 团队门户入口有服务端 `team-gate`，但进入后 my_app 的数据权限仍只有“已登录”一档，没有团队维度。
- 结论：当前权限模型能保护“账号管理、团队门户入口、受 `require_protected` 保护的写操作”和“反馈按提交人/管理员分权”，**但不能保证团队间数据隔离**。如果业务上要求“某团队不能看另一团队数据”，需要另立服务端数据授权项目，不能依赖现有前端过滤。

### P2 · 没有持久化操作审计

- 门户 auth 库仅有 `users`、`registration_requests`、`meta`、`team_scope`、`team_layout`、`sessions`，无操作审计表；my_app 生产 PG 中也未发现通用操作审计表。
- 现有管理动作只有分散的 `console.log` / logger 输出，无法按“谁在何时从哪里对哪个资源做了什么”检索。
- 建议：建立只追加的权限审计日志（登录失败、角色/团队变更、矩阵保存、凭据操作、任务调度/启停、管理员删除/重置等），保留 N 天（天数由业务/合规确认），并纳入定期抽查。

### 已知的账号卫生项（2026-12-30 聚合快照）

- 39 个门户账号：1 个 admin、38 个 viewer；按团队：FO 13、BO 8、FLM 10、SMC 1、CXO 1，未分配团队 6（含 1 个 admin）。
- 14 个账号仍带“必须修改密码”标记；1 个账号配置了 `allowedGroups` / `allowedCards` 限制；11 个活跃会话。
- 注册申请历史：31 已批准、2 已拒绝。

> 账号计数只读自 `apps/portal/auth-data/portal-auth.db`，不含账号名/邮箱/口令等明细；因账号会变化，本快照只代表 2026-12-30。

## 四、审计责任与闭环安排

| 项目 | 安排 |
| --- | --- |
| 审计负责人 | **平台基础线负责人（lead）**：维护本矩阵、组织权限审计、归档证据、跟踪 P0/P1/P2 整改 |
| 账号与授权日常维护 | 门户管理员：建号、改角色/团队、删号、重置密码；变更后通知审计负责人 |
| 数据访问边界确认 | 各数据域 Owner：确认本域数据对哪些角色/团队可见；团队门户白名单变更由门户功能线执行 |
| 审计频次 | 每季度一次例行审计；人员/角色/权限变更后做一次事件驱动审计 |
| 下一次例行审计 | 2027-03-31（建议） |
| 本轮审计范围 | 门户角色/团队/白名单、my_app 会话与 `require_protected`、凭据/任务/设置类敏感接口、操作审计能力 |
| 当前状态 | 矩阵 v0.1 与审计负责人已确定；A-01 已修复并上线，A-02 已分级并补保护（随本 PR 合并部署后生效），A-03～A-05 仍待执行，**权限审计闭环尚未完成** |

## 五、下批次整改清单

| 编号 | 动作 | 主责 | 验收 | 状态（2026-12-31） |
| --- | --- | --- | --- | --- |
| A-01 | 凭据接口、任务排期/启停、远端主机、收件人接口补 `require_protected`（或等价 admin 判据） | 平台基础线 | 未登录 401、viewer 403、admin/local/token 可用的回归测试 | ✅ 代码与测试完成；随 PR 合并、部署并关闭 #558 |
| A-02 | 对 AST 初筛的其余未保护写接口逐条分级：需要保护的补保护；确属普通业务操作的记录理由 | 平台基础线 + 门户功能线 | 清单每项有结论；敏感写接口无遗漏 | ✅ 代码、测试与逐条台账完成；随 PR 合并自动部署后生效 |
| A-03 | 明确团队/看板白名单是否需要服务端数据授权；若需要，单独立项 | 数据指标线 + 门户功能线 | 需求确认单；不把前端过滤当边界 | ⏳ 待做 |
| A-04 | 持久化操作审计日志与保留策略 | 平台基础线 | 日志可检索、有保留期、覆盖关键管理动作 | ⏳ 待做 |
| A-05 | 账号卫生：安排 14 个“必须修改密码”账号改密；复核 1 个受限账号的授权 | 门户管理员 | 清零或说明豁免；受限账号授权留档 | ⏳ 待做 |

## 六、证据索引

- `apps/my_app/backend/main.py:482-527`：公开清单、会话中间件、本机直连、鉴权开关
- `apps/my_app/backend/security.py:140-216`：`client_is_local`、`is_privileged`、`require_protected`
- `apps/my_app/backend/routers/feedback.py`：按提交人 / 管理员分权的业务接口
- `apps/my_app/tests/test_require_protected_wiring.py`：A-01 回归测试（路由接线 AST 守卫、401/403/特权身份行为、token 判据）
- `apps/my_app/tests/test_require_protected_a02.py`：A-02 回归测试（全量写路由分级守卫、13 条新保护的 401/403/admin 行为）
- `docs/workspace/2027-plan/permission-a02-write-endpoint-inventory-v0.1.md`：A-02 的 69 条逐条分级台账与保留理由
- `apps/portal/server/auth/routes.ts:250-304,552-591,757-835`：团队门禁、可见矩阵、用户管理
- `apps/portal/server/portalDefault.ts:129-160`：默认目录读取与保存
- `apps/portal/src/App.tsx:711-724`：`allowedGroups` / `allowedCards` 前端过滤
- `apps/portal/auth-data/portal-auth.db`：2026-12-30 账号聚合快照（只读）
- 2026-12-30 AST 基线：38 条路由显式依赖 `require_protected`（34 条装饰器 + 4 条函数签名依赖）；2026-12-31 A-01 在四个 router 文件新增 12 条装饰器依赖（9 写/动作、3 敏感读）；A-02 新增 13 条装饰器依赖；当前共 63 条（59 条装饰器 + 4 条函数签名依赖）
