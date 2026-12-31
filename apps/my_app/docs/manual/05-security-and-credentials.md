# 05 访问控制与凭据

这一章既说明"现在怎么防护"，也如实记录**已验证存在的风险**。上线或移交前请先读完本章。

## 结论先说

**my_app 没有用户账号体系。** 没有注册、没有登录态、没有角色权限、没有操作审计。任何能访问到 `:7038` 或前端入口的人，都等于拥有系统的完整操作能力（包括触发任务、改凭据、导出全表数据）。

## 统一门户鉴权适配（看板数据的登录态）

看板数据接口（`/api/*` 的业务端点）由 `backend/main.py` 的会话中间件保护，登录态来自**统一门户**：门户登录后签发一个内存 Bearer token，my_app 后端回调门户 `/me` 验证后才签发自己的 HttpOnly 会话 Cookie（`portal_sessions` 表，进程重启可恢复）。细节见 `backend/services/portal/portal_auth.py` 模块头。

两种取得 myapp 会话的方式（都在 `backend/services/portal/portal_auth.py` 的 `/api/auth/*` 下）：

| 端点 | 输入 | 用途 |
| --- | --- | --- |
| `POST /api/auth/portal-login` | `{token}`（门户深链 `?t=` 或 localStorage 里已有的门户 token） | 从门户点开深链时"换会话"，免重复登录 |
| `POST /api/auth/login` | `{username, password}` | **内嵌登录**：直接在 myapp 页面填门户账号密码登录，不必先跳门户（2026-10-13 新增） |

**`/api/auth/login` 的设计约束（务必遵守，改这里前先读）：**

- **必须复用门户唯一真相源。** 后端只把凭据 `httpx` 转发给门户 `POST /uniplam/api/auth/login`（`login_via_portal()`），成功拿回门户 token 与用户后再 `create_session()`。**绝不在 myapp 侧复刻用户库、密码哈希（scrypt）或角色逻辑** —— 那会造出第二份真相源（`D:\01_RPA\AGENTS.md` 第三节第 5 条）。门户 token 一并回传前端写入 localStorage（键 `liberia_noc_auth_v1`，与门户 `src/config.ts` 一致），使刷新 / `?t=` 深链免重复登录。
- **必须转发真实客户端 IP。** 门户按来源 IP 做登录失败限流（`LOGIN_MAX_FAILURES=10` 锁 60 秒，见门户 `server/auth/types.ts`）。若转发时不带 `X-Real-IP`，所有经 myapp 登录的用户在门户看来都是 `127.0.0.1` —— 同一个 IP 桶，**单人连续试错即可锁死全站登录**。故 `login()` 用 `backend/security.py:client_ip()` 还原真实来源并作为 `X-Real-IP` / `X-Forwarded-For` 传给门户（门户侧 `server/auth/routes.ts:38` 早已按此语义处理 nginx 场景）。
- **尊重鉴权总开关。** 与 `portal-login` 一致：`auth_switch.is_auth_bypass()`（`auth-switch.json` 的 `authEnabled=false` 或 `AUTH_ENABLED=0`）时直接放行开发管理员，`client_is_local()` 时种本地会话。切换开关后无需重启（3 秒 TTL）。
- **错误分层**（`login_via_portal` 的两个异常）：门户明确 401/400 → `PortalLoginRejected` → myapp 回 **401**「用户名或密码错误」；门户 429 → 回 **429**；门户**不可达**（连接/超时）→ `PortalUnreachable` → 回 **503** 并提示检查 `UNIPLAM_LOGIN_URL` / `UNIPLAM_ME_URL`（配置问题，别让用户对着"密码错误"反复重试）。
- **配置**：`UNIPLAM_LOGIN_URL` 默认可从 `UNIPLAM_ME_URL` 推导（把结尾 `/me` 换成 `/login`），分机部署时随 `UNIPLAM_ME_URL` 一起设。

### 账号操作（改密 / 用户管理 / 鉴权开关）：同源直连门户

右上角用户菜单（`frontend/src/components/PortalUserMenu.tsx`）提供与门户 Navbar 同样的四项能力。这些**由前端直连门户** `/uniplam/api/auth/*`，不经 myapp 后端：

- **可行性前提**：myapp 与门户同源（同为 `https://<host>/`，只是 `/myapp/` 与 `/uniplam/` 两个路径），浏览器可直接带 `Authorization: Bearer <门户token>` 访问，无跨域问题。门户自己的前端（`src/auth/AuthContext.tsx`）就是这么做的。
- **为什么不走后端转发**：用户库仍在门户唯一真相源，myapp 不落地任何账号或密码哈希；少一跳也就少一套要同步维护的错误语义与权限判断。
- **凭据来源**：localStorage 的 `liberia_noc_auth_v1`（`POST /api/auth/login` 成功后由后端回传写入）。

> ⚠️ **本机直连身份（username=`local`）下这四项不可用。** 后端对**未经代理的本机直连**
> 直接放行且给占位身份（`portal_auth.py:_local_session`），**不签发门户 token**，所以前端拿不到
> 调用门户账号接口的凭据。界面照实显示 `local` 并加「本机」徽章，菜单项会提示原因 ——
> 这不是功能坏了，从真实登录地址进入后即可使用。
> 浏览器经 nginx 访问（含服务器上开 `https://localhost`）**不再**命中这条通道，会拿到真实账号。

### 按角色的可见范围：用户反馈（2026-11-08）

`/api/feedback/*` 是目前唯一一组**按会话角色分权**的业务接口（其余 `/api/*` 只判「有没有会话」）。
反馈里带联系方式邮箱与附件，任意登录用户都能读到别人的记录不合适，故按提交人收敛：

| 操作 | 普通用户（role ≠ admin） | 管理员（role = admin） |
| --- | --- | --- |
| `POST /api/feedback` 提交 | 允许（记 `submitter` = 登录账号） | 允许 |
| `GET /api/feedback` 列表 | 仅自己提交的 | 全量 |
| `GET /api/feedback/stats` 统计卡 | 仅自己提交的 | 全量 |
| `GET /api/feedback/{id}/attachments/{stored}` | 仅自己提交的记录的附件 | 全部 |
| `PUT /api/feedback/{id}` 改状态 / 处理人 / 备注 | **403** | 允许 |
| `DELETE /api/feedback/{id}` 删记录 | **403** | 允许 |

- **提交人身份记在 `issue_reports.submitter` 列**（登录账号名），与表单里手填的「反馈人」分开 ——
  后者是自由文本（可能被写成昵称 / 工号），不能当身份用。
- **判定只看门户会话角色**，入口统一在 `backend/routers/feedback.py::_actor()` 与 `_require_admin()`；
  前端同步收敛（普通用户不渲染「处理 / 删除」按钮），但**前端隐藏不算鉴权**，后端 403 才是真防线。
- 该表**不在 alembic 管辖内**（运行时惰性建表），加列走 `feedback.py::_ensure_table()` 的幂等
  `ALTER TABLE`，老库首次访问自动补列。
- 历史记录（本次改动之前提交的无 `submitter` 行）只有管理员看得到，属预期。

## 唯一的接口防护：`require_protected`

`backend/security.py` 的 `client_is_local()`（**2026-12-07 二次收紧后**）：

- 只有**未经任何代理的本机直连**才算本机，两条同时满足：socket 对端是回环；
  **没有任何转发头**（`X-Real-IP` / `X-Forwarded-For` / `Forwarded` /
  `X-Forwarded-Host` / `X-Forwarded-Proto` / `CF-Connecting-IP` / `True-Client-IP`）；
- 其余请求**一律按远程处理**，必须有登录会话 —— 包括在服务器上开 `https://localhost`，
  因为它经 nginx。返回给调用方的是 401，不是「本机管理员」；
- 远程请求要调 `require_protected` 保护的写/导出接口，满足**任一**即可：
  ① 请求头 `X-API-Token` 等于环境变量 `MY_APP_API_TOKEN`（机器调用）；
  ② **已登录且 `role=admin` 的会话**（浏览器管理员，2026-12-08 补）。
  非 admin 会话与匿名请求一律 403；`MY_APP_API_TOKEN` 未设置时机器调用一律 403
  （这是"默认拒绝"，比配了弱 token 更安全）。

挂载范围（2026-12-08 实测）：13 个 router 共 38 处装饰器，含 `routers/tasks.py`、
`routers/upload.py`、`routers/task_configs.py`、`routers/cm_flows.py`、
`routers/ai_model_settings.py`、`routers/ipran_topo.py`、`routers/portal_catalog.py`、
`routers/cmdb_site_update.py` 等。

> ✅ **2026-12-07 二次收紧：经代理进来的请求一律不算本机。**
>
> **问题**：上一版把「转发头里的地址是回环」也判成本机。于是任何**在本机终结连接**的
> 反向代理/隧道（`tailscale serve`、Cloudflare Tunnel、ngrok、本机 nginx 自访）转发进来的
> 外部访客都会被当成 `local` 管理员：代理连 nginx 的对端是 127.0.0.1，nginx 用
> `$remote_addr` 写 `X-Real-IP`，值正好是回环 → 中间件放行、`current_user()` 返回
> `{"username":"local","role":"admin"}`。2026-12-07 实测：`https://localhost/api/auth/me`
> **不带任何 Cookie** 也返回 `local/admin`；页面助手因此在 localhost 入口拿到 `local`
> 而不是真实登录名，号码查询被名单拒绝（那次线上问题的直接成因）。
>
> **修法**：判据从「转发头里的地址是不是回环」改成「**有没有转发头**」—— 代理总会追加
> 这些头，头存在 = 一定经过了代理，与头里的值无关。
>
> **代价（预期行为）**：服务器本机浏览器访问 `https://localhost/...` 现在必须登录；
> 旧的回环免登录会话（`username='local'`）在启动读回时被清掉，需用门户账号重新登录。
> 本机直连的机器调用（whatsapp-kb-bot、调度脚本、看门狗、进程内 `TestClient`）不带转发头，
> 行为不变。
>
> **服务器上要改「仅本机可写」的全局配置时用哪个地址**：`https://localhost/...` 按
> **远程**处理。2026-12-08 之前，这会让菜单布局、工具块顺序、AI 模型设置、任务配置、
> CMDB 写回、IPRAN 拓扑布局、上传导入这些 `require_protected` 接口对**已登录的 admin**
> 也返回 403（界面按 `editable=false` 显示只读）。**2026-12-08 起 admin 会话也算特权**，
> 用管理员账号登录 `https://localhost/...` 即可正常操作；如需绕过登录/会话排查问题，
> 仍可在服务器上直接开 **`http://127.0.0.1:7038/myapp/`**（未经代理的直连入口，算本机）。
>
> ⚠️ **残余边界**：**不追加任何转发头**的裸 TCP 转发器（`netsh portproxy` / socat）仍能
> 冒充本机。加 `Host` 白名单挡不住 —— Host 由客户端自带，攻击者自己发 `Host: 127.0.0.1`
> 即可，反而会误伤 `TestClient`。彻底关闭需要给本机机器调用发 `X-API-Token` 并取消
> 「裸回环即信任」（独立迁移）。

> ✅ **2026-10-06 修复：`request.client.host` 被代理头改写导致的鉴权旁路。**
>
> **修复前的问题**：uvicorn 以 `--proxy-headers` 启动，其 `ProxyHeadersMiddleware` 会在应用收到请求前，把 `request.client.host` **改写**成 `X-Forwarded-For` 里的值；而它的采信条件仅是「TCP 直连方是 127.0.0.1」（`forwarded_allow_ips` 默认 `"127.0.0.1"`，见 `uvicorn/middleware/proxy_headers.py:35`）。
> 因此 `client_is_local()` 读到的**根本不是原始 socket 对端**。实测（修复前）：`curl -H 'X-Forwarded-For: 127.0.0.1' http://127.0.0.1:7038/api/tasks/config/export` 返回 **200**（应当 403）。受影响面不止 `require_protected`，还包括 `backend/main.py` 的会话中间件 —— 等于**整体鉴权旁路**。
>
> **当时修法**：不再只看被改写过的 `request.client.host`，而是先确认 socket 对端为回环，再按 `X-Real-IP` / `X-Forwarded-For` 还原出的真实客户端地址判断 —— 远程访客因此被正确判为非本机。**该「按头里的值判断」的写法已在 2026-12-07 被上面那节取代**，不要退回去。
>
> **仍然成立的前提**：`:7038` 收在回环、不额外挂其他本机反代入口，仍是必要的纵深防御（与 `backend/backend_watchdog.py:167-172` 的 B4 整改同源）。

> ✅ **2026-12-08 补齐：已登录管理员也算特权（修「admin 点任务按钮 403」）。**
>
> **问题**：12-07 收紧后，浏览器经 nginx（含服务器本机 `https://localhost`）一律按远程处理，
> 鉴权中间件按会话放行了，但 `require_protected` 仍只认「本机直连 / X-API-Token」——
> 管理员登录后在页面上点「立即执行任务」直接 403。2026-12-08 实测：
> `POST /api/tasks/eflow_alarm_rules_collect/run` → 403，而同一会话里只读接口都正常。
>
> **修法**：`is_privileged()` = 本机直连 **或** 正确令牌 **或** 已登录且 `role=admin`
> 的会话；`editable` 类标记与写接口共用同一判据。非 admin 会话仍然 403，
> 本机直连 / 令牌两条机器路径不变。会话读取失败按「不是 admin」处理（失败关闭）。

> 🔴 **已验证风险 1（原始版本，2026-10-06 已修复，保留供溯源）：Token 校验在反向代理后失效。**
> 生产链路是 nginx → vite preview → `/api` 反代到 7038，前端 `baseURL: '/api'`（`frontend/src/api.ts:4`）。经同源反代后，后端看到的 `request.client.host` 曾**恒为 `127.0.0.1`**，于是所有请求都命中"回环放行"分支 —— **只要访问走 nginx，Token 形同不存在**。
> 现已按上文改为解析真实客户端 IP；但**请勿再退回到只看 `request.client.host` 的写法**。

> 🔴 **已验证风险 2：其余绝大多数接口无防护。**
> 凭据读写、表数据导出、GIS/看板查询、设置保存等都不在 `require_protected` 覆盖范围内。

## 凭据存储

所有上游系统账号集中在一个注册表里，前端"系统设置 → 凭据"统一维护：

- **26 个分组 key**：`zte_ume`、`vmax_cxo`、`vmax_gbase`、`vmax_cca`、`ipran_ume`、`ccn_ume`、`eflow`、`rais`、`fms_portal`、`fw_kpi`、`mw_ume`、`ume_in`、`ume_alarm`、`fmm_ume`、`battery_ume`、`cm_data`、`ngi`、`sftp_sp`、`sftp_sp_root`、`gp_ran_control`、`gp_ran_master`、`mail_126`、`owa_mail`、`weixin`、`prtg`、`prtg_web`（`backend/services/credential/credential_store.py`）。
  - `vmax_cca`（2026-10-24 新增）：VMAX 用户查询页（`vmax_user_query`）登录 VMAX 门户调 CCA 投诉查询接口。**独立于 `vmax_cxo` 的原因**：门户同一账号会话数有限，8790 看板代理长持 `vmax_cxo` 会话，查询页共用会互踢。测试 kind 复用 `vmax_portal`（登录链路相同）。
  - `ume_alarm` / `gp_ran_control` / `gp_ran_master`：告警采集与 GP RAN 控制/主站相关链路的凭据分组。
  - `sftp_sp_root`（2026-11-20 新增）：备件机 `su - root` 口令。普通报表走 `sftp_sp`（pict）读 `/home/pict/sp/...`；`OCAuto/OCAutoOutput` 仍在 `/home/ubuntu`，pict 无权直读，同步任务 SSH 登录 pict 后再 su。root **不能**直接 SFTP 口令登录。
   - `prtg_web`（2026-12-01 新增）：PRTG 网页登录口令，只给「门户一键登录」的 `prtg` 卡片用。`prtg` 组的口令字段仍是采集用的 Passhash，两套不能混写。
- 每组元数据字段：`key`、`name`、`name_en`、`usage`、`usage_en`、`username_label`、`secret_label`、`env_user`、`env_secret`、`testable`、`test_host`、`test_port`。字段名可写进文档，**值不可以**。
- 读取优先级：**环境变量 > 数据库 > 代码默认值**（`env_user`/`env_secret` 指定对应变量名）；内存缓存 TTL 默认 30 秒（`CREDENTIAL_CACHE_TTL`）。
- 列表接口返回**掩码**，"显示明文"走 `GET /api/credentials/{key}/reveal`，"测试连接"走 `POST /api/credentials/test`（仅 `testable: true` 的组走真实登录）。

> ⚠️ **2026-09-23 修正：注册表曾漏掉两组，导致页面无法配置。**
> `battery_ume`（Battery UME 电池网管）与 `cm_data`（RAN CM 小区数据同步）此前**不在注册表内**：
> - `battary_kpi_fetch_socket.py` 把账号密码硬编码在 `DEFAULT_USERNAME`/`DEFAULT_PASSWORD`，
>   `load_credentials()` 的优先级链是 `命令行 > BATT_* 环境变量 > url.txt > 内置默认值`，**整条链没有 credential_store**；
> - `cm_data_export.py` 同样硬编码 `USERNAME`/`PASSWORD`，而 `task_configs_registry.py` 的文案却写着"凭据在凭据管理 → cm_data"，**页面实际没有该分组**，文案与实现对不上。
>
> 两组现已补入注册表，调用方各自新增 `_runtime_credentials()` 走本模块（约定见 `credential_store.md`）。

> 🔴 **已验证风险 3：凭据明文存储。** `set_credential` 把用户名口令**明文**写入 `db/app.db` 的 `credentials` 表，无加密、无哈希。
> 🔴 **已验证风险 4：凭据不随主库走。** `credential_store._get_conn` 用 `sqlite3` 直连本地 `app.db`，绕过 `MY_APP_DB_MODE`。当前 PG 模式下，业务数据在远程 PG、凭据在本机 `app.db`。备份/迁移只搬一边必然丢东西。

### 2026-09-27：硬编码口令清理与根因修复

**背景**：同一个口令在 30+ 个文件里各存一份副本（`PASSWORD = "..."`、`SFTP_PASS = "..."` 等），
既是**重复真相源**，也让口令明文进了版本库。多个文件还完全没接 `credential_store`。

**根因（值得记住）**：`get_credential(key, default_user, default_secret)` 此前**只认传进来的参数**，
从不回退到凭据组自己的 `default_user`/`default_secret`。于是每个调用方都被迫再写一遍字面量兜底 ——
"注册表里的默认值"和"代码里的默认值"成了两份必须同步的副本。

**修复**：`credential_store.get_credential` 现在会在调用方未传默认值时，自动回退到本组默认值
（`credential_store.py` 内 `if group:` 分支）。此后全仓 `get_credential("some_key", USER, PASS)`
一律简化为 `get_credential("some_key")`。

**清理范围**：30+ 个源码文件的口令/Token/授权码字面量已移除，涉及 `zte_ume`、`mw_ume`、`ccn_ume`、
`ipran_ume`、`fw_kpi`、`battery_ume`、`cm_data`、`sftp_sp`、`mail_126`、`owa_mail`、`weixin` 等分组。
三个原本**完全没接凭据系统**的模块（`mw_ume_kpi.py`、`gernarate_sp_report.py`、`ms_sla_service.py`）
已补上 `_runtime_credentials()`。

**两处刻意的例外**（不是漏网，勿"顺手清理"）：

| 文件 | 为何保留 |
| --- | --- |
| `backend/services/credential/credential_store.py` | 中央凭据库，`CREDENTIAL_GROUPS` 里的默认值**就是**唯一真相源 |
| `email_reports/owa_credentials.py` | 刻意的最后兜底（`env > credential_store > 此处`）；且 `_LEGACY_DEFAULTS` 依赖该字面量的**值**来识别"调用方传了历史旧口令"，改值会同时改变那套识别逻辑。其 docstring 记录了 2026-09-18 的 65 小时邮件全故障 |

**守卫**：`tests/test_engineering_guards.py::test_no_hardcoded_secrets_in_source`
以"历史口令字面量黑名单"钉住，命中即失败；豁免必须连同理由写进 `_SECRET_LITERAL_EXEMPT`。

> ⚠️ **删源码 ≠ 消除泄露。这些口令已经进入 git 历史，必须轮换才能真正失效。**
> 本清理只解决了"不再继续留在工作树里"，**不能替代轮换**。

### 2026-10-04：清理收尾 —— my_app 内明文口令归零

**上一轮（09-27）遗留了两个问题**，本轮补齐。

**问题一：`default_secret` 仍是唯一真相源。**
上一轮把调用方的字面量删了，但 `credential_store.py` 自己还留着 **17 组明文默认值**，
并把它称为"唯一真相源"。实测这 17 组里有 **14 组从未在设置页配置过** ——
也就是说代码里的明文就是**唯一**来源，口令不仅入了库，**还无法在页面轮换**（改页面没用，
代码默认值仍在兜底）。

处理分两步，顺序不能反：
1. **先迁进 DB**：`TMP/_migrate_credentials_to_db.py` 把 14 组当前生效值写入 `credentials` 表。
   因为 `get_credential` 优先级是 `env > DB > 代码默认`，先写 DB **不改变任何行为**。
   迁移后 17 组全部有 DB 值，设置页可见可改。
2. **再清空代码**：`TMP/_strip_credential_defaults.py` 把 17 处 `default_secret` 置为空串。
   此时删掉它已无行为影响（DB 已兜住），但明文不再入库。

**问题二：守卫的两个盲区（比前者更危险）。**
- **只扫 `my_app`**：工作区其余 **52 个已入库文件**的明文副本完全不受检查
  （`Site_outage/`、`ticket_export_rpa/`、`Task/sp/`、`WareHouseDashBoard/` 等）。
- **黑名单少 5 个口令**：只有 12 条，漏了 `fms_portal` / `rais` / `ume_in` / `vmax_cxo` / `vmax_gbase`
  —— 这 5 个**写回源码也不会被拦**，守卫形同虚设。

已修：`_SCAN_ROOTS` 扩到全工作区，黑名单补到 17 条，扫描后缀加入 `.md`/`.txt`
（文档里的明文同样是泄露，`ticket_export_rpa/README.md` 就曾写着口令）。
**守卫必须能被反证**：`TMP/_verify_guard_catches_secrets.py` 会临时把口令写回源码、
确认守卫**确实失败**，再还原 —— 一个永远通过的守卫没有价值。

**本轮实际清理范围（my_app 内 12 个文件）**：

| 文件 | 处理 |
| --- | --- |
| `backend/services/credential/credential_store.py` | 17 组 `default_secret` 清空；`weixin` 的 `default_user` 清空（那是 SendKey，本身就是凭据） |
| `backend/services/eflow/eflow_api_client.py`、`site_outage_service.py` | `os.environ.get("EFLOW_PASS", "<明文>")` → 空串，口令只从 env/凭据库取 |
| `tools/realtime_proxy.py`、`realtime_proxy_vmax.py` | `_load_cred(..., default_secret)` 传空串 |
| `backend/services/ume_in/ume_in_kpi_service.py` | 同上（`UME_IN_PASSWORD`） |
| `backend/services/vmax_multi_data/vmax_report_client.py` | 同上（vmax_cxo） |
| `backend/services/ume_in/url.txt` | 抓包记录里的 `password:` 行改为指向凭据库 |
| `backend/services/vmax_gbase/vmax_gbase_client.py`、`olib_soc_report/*.py` | 连接串示例中的口令改为 `<password>` 占位符 |
| `backend/services/credential/credential_store.md`、`eFlow_API集成方案.md`、`.workbuddy-ai/memory/2026-09-13.md` | 文档里的明文删除 |
| `tests/test_olib_soc_report.py` | 脱敏测试改用**假哨兵**口令（原先是真实口令，等于写进版本库） |

**09-27 的两个"刻意例外"现已都不成立**（该表已作废）：

- `credential_store.py`：不再是例外 —— 17 组 `default_secret` 已清空，它的 docstring 里
  也补了"为什么这里必须留空、新环境首次部署该怎么办"。
- `email_reports/owa_credentials.py`：**按其 docstring 自己给出的正确做法执行** ——
  "让 credential_store 成为唯一来源并删掉第 3 级"。`DEFAULT_PASSWORD` 清空、
  `_LEGACY_DEFAULTS` 置空集（把历史口令列在里面等于又写进口令）。
  实参默认值本身已不存在，识别逻辑改为"空串即视为没传"。
  两级都取不到时返回空口令让认证**明确失败** —— 而不是静默用可能过期的旧口令，
  那正是 2026-09-18 那次 65 小时故障的形态。

**验证**：17 组凭据全部仍能解析（`ALL_CREDENTIALS_RESOLVE`）；离线回归 274 项通过；
`site_outage` 连续两轮实测均复用会话、0 次登录、各 4 张截图（凭据全部来自 DB）；
设置页 `/myapp/?page=settings` 17 组可见。

### 2026-10-04（续）：工作区其余 40 个文件也已清零

上一条只做了 `my_app` 内部（12 个文件）。同日把**其余 40 个已入库文件**清完，
现在**全工作区已入库文件里 0 处明文口令**。

**跨子系统的取值入口：`Unified_Tools/shared/credentials.py`（新增）。**
`credential_store` 住在 `Task/my_app/backend/services/` 里，只有 my_app 能直接
import。工作区那几十个独立 RPA 脚本历史上各自把口令写成常量，所以本轮新增一个
薄适配层：它自己负责找到 `Task/my_app` 并挂 `sys.path`，对外只暴露
`get_credential(key, env=...)`，优先级 `环境变量 > 凭据库 > ""`（**没有**代码默认值）。

> **不要让每个脚本各写一份 `sys.path` 引导** —— 那等于把引导逻辑复制几十遍，
> 又是新的重复真相源（AGENTS.md 三.7：抽象在第二个真实用例出现时才引入，
> 而这里已经有几十个用例）。

| 处理的文件类 | 数量 | 改法 |
| --- | --- | --- |
| `.py` | 30 | 字面量 → `_get_credential("组名", env="…")` |
| `.ps1` | 2 | 改读环境变量；未设置时 **`throw` 明确报错**，不静默降级 |
| `.md` | 5 | 口令改为**凭据组名**（AGENTS.md 四.2） |
| `.txt` | 1 | `Task/eflow_python/eflow_login.py.txt` 留档样例，另含一组**仍有效**的备用 cookie，一并清空 |

**一个必须记住的坑（实测踩到）：引导的判据必须是 `credentials.py` 这个文件，
不是 `shared/` 这个目录。**
`Task/Unified_Tools/shared/` 也存在，但里面**没有** `credentials.py`。
只判目录时，`Task/**` 下的脚本向上查找会先命中 `Task/`，把
`Task/Unified_Tools` 挂上 `sys.path`，然后 `import shared.credentials` 失败 →
被 `except` 吞掉 → **静默降级为空口令**。症状极具迷惑性：语法全对、`py_compile`
全过、看起来"已经修好了"，实际每次登录都拿空口令。
（`TMP/_fix_boot_block.py` 记录了修正过程，`TMP/_verify_scrubbed_scripts.py`
按文件逐个验证，32/32 通过。）

**另一处：`.ps1` 是 UTF-16 LE。** 按 UTF-8 重写会让 PowerShell 解析失败
（中文报错信息变成乱码 token）。改这两个文件时必须用
`[System.IO.File]::WriteAllText($p, $txt, [System.Text.Encoding]::Unicode)`。

**守卫已升级为全工作区**：上一轮的 `_PENDING_WORKSPACE_CLEANUP` /
`_PENDING_TASK_SUBDIRS` 两份按目录白名单**已删除**，`_SCAN_ROOTS` 全量生效，
不再有任何放行。反证脚本增加到两个：
`TMP/_verify_guard_catches_secrets.py`（my_app 内）与
`TMP/_verify_guard_workspace_scope.py`（**my_app 之外 6 个位置**，
专门证明上一轮的盲区已堵上）。

## 上游站点会话

`backend/services/auth_manager.py:106` 把登录后的站点会话 cookie 缓存在 `backend/services/auth_cache/`（RSA 加密登录流程 + `forgery_token`，带 TTL）。

含义：`auth_cache/` 目录里的内容等同于**有效登录态**，与口令同等对待——不外发、不入 git、不放进截图。

### RSA 公钥加密收敛到一处（2026-10-06）

上游 ZTE 系（UME / eFlow）的 OAuth2 登录是：`GET /api/oauth2/v1/login/publickey`
拿公钥（**裸 Base64，无 PEM 头尾**）→ 用它加密口令 → `POST login_rsa`。
填充固定 PKCS#1 v1.5。

这段逻辑原先在**9 个文件**里各写一遍（`auth_manager`、`eflow_api_client`、
`ms_sla_sync`、`ran_ume_service`、`ran_ume_main_kpi`、`ran_ume_network_kpi`、
`cm_data_export`、`mw_ume_kpi`、`battary_kpi_fetch_socket`）。经 **AST 比对**
确认 9 处语义完全一致（差异仅在 docstring、类型注解、换行），已收敛到
`backend/services/rsa_util.rsa_encrypt_pem()`，只此一处可改。

> 合并前先用 AST 证明同构，而不是"看起来一样"就动手 —— 首次用文本归一化比对时
> 因为 docstring 未被剥离，误得出「有 5 种不同实现」的结论。逐步比对法见
> `TMP/_diff_rsa_ast.py`。
>
> 其中 5 处（`eflow_api_client` / `ms_sla_sync` / `ran_ume_service` /
> `ran_ume_main_kpi` / `ran_ume_network_kpi`）经核实**从未被调用**（`HEAD` 里
> 只有定义、无调用点），已直接删除而非保留别名。保留 `_rsa_encrypt_pem`
> 一行别名的是确实有调用点的 4 处：`auth_manager`、`battary_kpi_fetch_socket`、
> `cm_data_export`、`mw_ume_kpi`。

### 会话必须跨任务/跨进程复用（2026-10-04 修正）

`auth_cache/` 的存在意义就是**让多个任务/多个 worker 进程共用一份已申请的 token**，
避免同一账号反复登录把 eFlow 登录接口打崩。三条使用纪律：

| 场景 | 应当用 | 说明 |
| --- | --- | --- |
| 任务入口「确保已登录」 | `eflow_api_client.ensure_login()` | 本进程已有会话直接返回（零网络）；没有才走 `login()`，而 `login()` 先读磁盘缓存 |
| 长任务中途自检会话 | `eflow_api_client.ensure_login_fresh(max_age_seconds=…)` | 同上仍优先命中缓存，仅在本进程会话超龄时重新确认 |
| 已确认服务器会话已死（HTTP 401） | `login(force_refresh=True)` | **仅此一处**应强制真实登录，由 `_reauthenticate_on_401()` 调用（`eflow_api_client.py:210-219`） |

**反例（2026-10-04 修正前的缺陷）**：三个规则收集器
（`eflow_rules/eflow_Alarm_Rule_Collector.py:78`、`eflow_Push_Rule_Collector.py:70`、
`eflow_TT_Rule_Collector.py:63`）与两个 SP 同步任务曾**无条件裸调 `login()`**，
每次运行都走一遍鉴权流程，完全不看本进程是否已有会话。
（修正后分别改为 `eflow_Alarm_Rule_Collector.py:80`、`eflow_Push_Rule_Collector.py:72`、
`eflow_TT_Rule_Collector.py:65` 的 `ensure_login()`。）

**为什么这件事特别容易踩**：`eflow_api_client._session_cookie`（`:150`）是
**进程内全局变量**，而 worker 是 `u/n/v/m/c` 多进程分组（见 `AGENTS.md` 第七节）——
每个进程第一次碰 eFlow 都各自登录一次，磁盘上明明有可用 token 也发现不了。

**TTL 与调度周期的边界问题**：`auth_manager.DEFAULT_TTL` 的代码回退值是 1800（30 分钟），
生产由 `backend/.env` 的 `AUTH_TOKEN_TTL` 覆盖（当前 86400=24h）。当年它等于 1800 时与最密调度
`eflow_active_alarm`（当时 `*/30 * * * *`）**正好撞在边界上**——
缓存每次都在任务触发时「刚好过期」，于是每个周期都真实登录一次。
调长 TTL 前**必须先实测该上游服务端会话的真实有效期**；TTL 超过实测值就会长期发出死会话。

> ⚠️ **2026-10-15 起 `eflow_active_alarm` 改为 `*/1`（每分钟）**，是本项目当前最密的调度。
> 上面那条「TTL 与调度周期边界」的教训在这里**重新变得关键**：1800 秒的回退 TTL 下，
> 每分钟触发意味着每个周期都在**已经临近过期**的缓存上跑，一旦某次 miss 就会真实登录，
> 一小时 60 次 —— 正是当年打崩 eFlow 登录接口的同一种形态。
> 生产已配 `AUTH_TOKEN_TTL=86400`（24h）且 eFlow 实测空闲超时 1440 分钟（见下），
> 所以当前**安全**。但请把「改 `eflow_active_alarm` 的 cron 或改 `AUTH_TOKEN_TTL`」
> 当作**一对联动的参数**：谁都不能单独改，改前需一起复核
> （最小安全余量：TTL 应远大于调度周期，二者相差一个数量级以上）。

**⚠ TTL 不是全域一个数（2026-10-06）**：逐台实测后，各上游寿命差两个数量级 ——
eFlow 空闲超时 1440 分钟、MW UME 在 `*/15` 活动顶持下可被信任 1455 分钟，
而 RAN UME / iPRAN / Battery 的会话在 55~113 分钟内就被 401 证实死亡。
所以 `backend/.env` 增加 `AUTH_TTL_OVERRIDES=host:port=秒,…`（解析在
`auth_manager._parse_ttl_overrides`，取值在 `_resolve_ttl`，未列出的主机回退
`AUTH_TOKEN_TTL`），把短寿主机单独压到 1800。**判定一台主机该用多少秒**的方法与
逐台结论写在 `docs/manual/13-operations.md`「1b) 按主机分别设 TTL」，
统计脚本 `TMP/_audit_ttl_v3.py`、回归脚本 `TMP/_verify_ttl_overrides.py` 保留可复用。

**连接超时可配置 —— 区分「网络不可达」与「凭据错误」（2026-10-14）**：
`auth_manager._create_ssl_socket` 的 TCP 连接超时由硬编码 30s 改为读
`AUTH_CONNECT_TIMEOUT`（默认 30，秒；`auth_manager.py` 模块导入时求值，改后需重启
后端与 worker）。起因是 2026-10-14 04:00~04:12 `cnn_kpi_sync` 对 `10.121.1.2:28808`
大批 `Connect failed: timed out`，登录最终报 `[AUTH] 登录最终失败 ... [WinError 10060]`——
**凭据与会话其实正常**（同账号手动在设置页登录成功），只是网络/对端瞬时无响应。
Windows 下 TCP connect 不可达抛的是 `WinError 10060`（`OSError`），**不是** `socket.timeout`，
原先被原样上抛成"登录失败"，极易被误读为凭据问题。现在 `_create_ssl_socket` 会把连接类异常
统一翻成带 `host:port` 与超时秒数、并注明"与凭据无关"的 `ConnectionError`；
此类网络错误**不进** `_is_terminal_login_error` 熔断（重试有意义）。
链路更慢的机房可调大该值（如 60），只影响单次等待上限，不改重试次数。

**空密码护栏 + 「密码错」不再误报为「账号锁定」（2026-10-14）**：
上游对**密码错误**和**账号已锁**返回的是**同一句**原文 ——
`{"code":"4","message":"Incorrect user name or password, the account may be locked
if you enter wrong for multiple times"}`。`_describe_login_failure` 原先先判
`"locked" in lowered`，于是把「密码错（含密码为空）」**误报成「账号已被上游锁定」**
（"may be locked" 是**将来时警告**，不是"已锁定"）。而空密码照样是一次"密码错误"
登录，会喂给上游「连续 3 次密码错误 → 锁 1440 分钟」的计数 ——**空密码条件会亲手
把账号撞锁**，日志却只留「账号被锁」的表象（2026-10-14 排查 CNN 时即被此误导）。

两处修正：
1. `_do_login` 在触网前校验密码非空（`not password.strip()` → 抛明确错误、**不发请求**）；
   同款护栏也补进了各服务的**独立脚本登录分支**：`ipran_ume_kpi_service.login()` 自有
   分支、`ume_in_kpi_service._login_standalone()`、`cm_data_export._login_standalone()`、
   `battary_kpi_fetch_socket.login_rsa()`。生产 worker 路径统一经 `auth_manager._do_login`，
   一处即覆盖 MW/CNN/RAN/eFlow/CM/UME-IN 等。
2. `_describe_login_failure` 调整分支顺序：先识别 `Incorrect user name or password` →
   报「**用户名或密码错误**」；只有明确 `User has been / is locked` 才报「账号已锁定」。

> 排查提示：出现「账号已被上游锁定」时，**先回看锁定前是否有一段连续登录失败**；
> 若失败原因是"用户名或密码错误"（尤其密码为空），真因多半是凭据不同步，
> 而非上游真的锁了号。
`get_auth()` 新增可选参数 `probe`（`auth_manager.py` 的 `get_auth(..., probe=fn)`），
`probe(cookie, forgery_token) -> bool` 由**调用方注入**。传入后，缓存快路径命中时
**先探活**：判定已死就就地 `invalidate_cache()` 并真实重登一次，调用方拿到的
始终是「已确认可用」的会话；返回值新增 `probed` / `from_relogin` 两个字段。

为什么探活函数必须由调用方注入、而不是写死在 auth_manager 里：**必须探各服务自己的
业务端点**，探登录首页会拿到误导性的 200（假绿，首页对未登录也放行）——
MW UME 2026-10-04 实测首页 200 而业务端点 401。各服务的业务端点不同，
所以「探哪个端点」属于服务自己的知识，auth_manager 只负责「何时探、探完怎么办」。

已接入探活的位置（2026-10-06）：

| 消费方 | 探活函数 | 探测端点 |
| --- | --- | --- |
| `ran_ume_service._login`（含 `packet_loss_service`） | `probe_pm_session` | `/api/pm-analysis/v2/history` |
| `ms_sla_sync._ume_login` | `probe_sla_session` | 同上 |
| `ran_ume_main_kpi.login` | 同上（共用 PM history） | 同上 |
| `ran_ume_network_kpi` | 同上（共用 PM history） | 同上 |
| `ran_ume_alarm_service._auth` | `probe_alarm_session` | `/api/fm-active/v1/activealarms/alarmkey` |
| `mw_ume_kpi_service.login` | `probe_mw_session` | `/api/pm-analysis/v2/history` |
| `ccn_ume_kpi_service` | `probe_cnn_session` | 同上 |
| `ipran_ume_kpi_service` | `probe_ipran_session` | 同上 |
| `battery_kpi_service._acquire_auth` | `probe_battery_session` | `/api/monitor-manager/v1/realtime-data/get-by-condition` |
| `portal_login_service._oauth2_direct_auth` | `_portal_probe(spec)` | 见下 |

B 组四家（MW / CNN / iPRAN / Battery）原有的「三件套」（`_try_shared_auth` 读缓存
＋ 本地探活 ＋ 自有登录回写）已收编为 `get_auth(probe=...)`，各自只保留探活函数。
MW / CNN 的重复 OAuth2 实现与 `_rsa_encrypt_pem` 一并删除（与
`auth_manager._do_login` 同协议重复，两套成功判据、两处回写）；
**iPRAN / Battery 保留自有登录分支**作为 auth_manager 不可用时的兜底，
故其 `_write_shared_auth` 保留 —— 不要为了「统一形状」删掉它们。

门户一键登录按 `PORTAL_PROBE_PATHS`（`portal_login_service.py`）登记：

| 门户 | 探测端点 | 说明 |
| --- | --- | --- |
| `zte_ume` / `ccn_ume` / `ipran_ume` / `mw_ume` / `ume_in` | `/api/pm-analysis/v2/history` | 同为 ZTE UME PM-analysis 协议，共用一端点 |
| `battery_ume` | `/api/monitor-manager/v1/realtime-data/get-by-condition` | **不是** UME PM 协议，必须用电池自己的业务接口 |
| `ngi` | `/api/ngi-common-service-ms/v1/taskmanager/gettasklogbytaskid` | 与 `ngi_param_coverage_sync` 同一业务端点；**必须 GET**（活会话 POST 也回 `403 code=3329003`，会被误判成死会话），方法登记见 `PORTAL_PROBE_METHODS` |

**未登记的门户返回 `None`＝不探活**（当前为 `rais` / `vmax_cxo` / `fw_kpi`），
退回「只信 TTL」的历史行为。这是刻意的 —— 与其拿一个猜出来的端点去探
（探错会把好会话判死、无谓增加登录），不如显式留空，等有实测依据再补。

> ⚠️ **不得拿门户首页当探针。** `/uportal/framework/default.html` 对「无 cookie」
> 也返回 200（SPA 外壳，响应体与带垃圾 cookie 时逐字节相同），拿它探活会把死
> 会话判成活的（假绿）——这正是「一键登录总落回登录页」的成因之一。
> Battery 的实测对照（2026-10-06，用原样多段 cookie 串）：
> 垃圾 cookie → `401 {"source":"smagent",...}`；无 cookie → `401`；
> 真实会话 + 空 body → `200 {"code":0,...}`。与生产同路径 `_post_json`
> 结果一致，不误杀。

**Battery 的鉴权是全链路闭合的**（2026-10-06 补最后一处裸露点）：
`battery_kpi_service._acquire_auth` 的三层回退都受探活保护 ——
第一层 `auth_manager.get_auth(probe=...)`；第二、三层
（`fetcher.login_rsa()` / `auth_info.json`）**不经过 auth_manager**，
因此在 `_acquire_auth` 返回前**补探一次**才交给 `fetch_all_realtime`。
`auth_info.json` 尤其需要这层兜底：它的新鲜度只由 `fetcher.auth_info_is_fresh()`
按 `login_time`/mtime 判 1 小时窗口，**不探活**，而被上游作废的会话
（实测寿命 58~60 分钟，且可能被同账户别处登录踢掉）照样落在窗口内。

**不传 `probe` 时行为与改动前完全一致**（只按 TTL 判过期），这是给不具备探活
能力的调用方（如 eFlow 的登录协议不同）留的兼容口。

调长 TTL 对被探活保护的主机只是多一次探测开销，对**未**传 probe 的消费方
则是直接把死会话用出去 —— 后者才是需要靠短 TTL 兜底的场景。

### 账号锁定熔断与「清除熔断」（2026-11-21）

**上游规则**：UME 对「连续 3 次密码错误」锁号 **1440 分钟**（2026-10-13 管理员确认，
记录在 `backend/services/auth_manager.py:302-306`）。因此「重试」本身就会把账号撞锁 ——
凡是用同一份错口令再试一次，都是给上游的失败计数充值。

**（1）冷却按原因分档**（`auth_manager.py:205-224`）

| 失败原因 | 冷却 | 环境变量 |
| --- | --- | --- |
| 普通终态（密码到期 / 密码错误 / 上游要求验证码） | 30 分钟 | `AUTH_LOCK_COOLDOWN_SEC`（默认 1800） |
| **上游已锁定**（`User has been locked`） | 4 小时起，**连续撞锁翻倍**，封顶 24 小时 | `AUTH_LOCKED_COOLDOWN_SEC`（默认 14400）、`AUTH_LOCKED_COOLDOWN_MAX_SEC`（默认 86400） |

> 为什么分档：锁定周期是 24 小时，而原实现两种原因共用 30 分钟 —— 结果每 30 分钟
> 就去撞一次锁着的账号，`hits` 记录连续撞锁次数并翻倍退避。判定「是否真被锁定」
> 只认 `User has been locked` 一类措辞，**不能**匹配 `code=4`：密码错误的原文
> `Incorrect user name or password, the account may be locked … (code=4)` 也带 code=4，
> 那是「还没锁、再试就要锁」（`auth_manager._is_upstream_locked_reason`）。

**（2）解锁后立即恢复**：设置 → 凭据 → 该组卡片上的**「清除熔断」**，对应
`POST /api/credentials/{key}/clear-lock`（`backend/routers/credentials.py`）。
它**只删本地状态文件** `.locked_<host>_<port>_<账号>.json`，不联系上游、不产生登录尝试；
返回体带 `had_lock` 与 `previous`（清除前的熔断内容），便于留痕。

**（3）隔离副本禁止登录生产上游**（`backend/services/env_role.py`）
目录含 `ISOLATED_COPY.flag` 或 `.smoke-runner` → 判为隔离副本，登录**非回环地址**前
直接抛 `PermissionError`（拦在 `auth_manager._do_login` 与 iPRAN 自有登录分支的公共入口，
见 `ipran/ipran_ume_kpi_service.py` 的 `login()`）。临时放行：
`ISOLATED_ALLOW_UPSTREAM_LOGIN=1` 或 `ISOLATED_LOGIN_ALLOW_HOSTS=host1,host2`。
配套：`provision-smoke-runner.ps1` 强制副本 `MY_APP_DISABLE_SCHEDULER=1`，
`smoke-local.ps1` 每次冒烟前把三张本地权威表（含 `credentials`）从生产同步到副本。

**（4）凭据读失败不再降级为空密码**：`credential_store._read_db_with_retry` 会重试 3 次，
仍失败则抛 `CredentialReadError`（接口返回 **409**，任务直接失败并写明原因）。
原实现在 app.db 被占用时返回 `None` → 回退到凭据组默认值（口令默认是空串）→
「一次数据库抖动 = 一次空密码登录」，2026-11-21 13:03:26 实测触发过一次（被空密码护栏拦下）。

**2026-11-20/21 事故经过（本次改造的由来）**

1. 11-20 15:00 起 UME 返回 `code=2 密码即将到期`，生产每小时失败；17:19:37 有人
   在设置页把 `ipran_ume` 改成新口令，17:40 登录成功（UME 侧改密完成）。
2. 但 `.smoke` 副本的 `credentials.ipran_ume` 仍是 2026-09-24 的旧口令（副本只在
   provision 时播种），且副本的 `ipran_kpi_sync` 仍是每小时启用。11-20 18:00 与
   11-21 13:09 两次冒烟栈起来后，副本都用旧口令登录**真实** UME，上游累计 3 次
   密码错误 → 生产账号被锁 → 生产任务每小时去问一次，表现为「解锁之后又被锁」。
3. 同期 auto_retry 还会把「密码错误」当可重试错误重投 2 次（已改为永久性失败，
   见 `04-task-system.md`），一次失败就能凑满 3 次。

### 登出能力（2026-10-04 新增，默认关闭）

**修正前的缺口：全仓库没有任何 eFlow 登出调用。** `auth_manager.invalidate_cache()`
（`auth_manager.py:432`）**只删本地缓存文件、不发网络请求**，服务端会话照旧挂着。
于是每次 TTL 过期后的"重新登录"都在上游**新增一个永不释放的会话**，旧会话只能等
自己超时 —— 高频任务叠加短 TTL，会在上游堆积大量僵尸会话，最终把登录接口拖垮。

新增 `auth_manager.logout()`（`auth_manager.py:530`）与
`eflow_api_client.logout()`（`eflow_api_client.py:511-540`）：

| 行为 | 说明 |
| --- | --- |
| 默认状态 | **未启用**。需置 `AUTH_LOGOUT_ENABLED=1` 才真正发请求 |
| 路径来源 | `AUTH_LOGOUT_PATH`，默认 `/web/res/web-common/loginOut?SSOAction=SSOLogout` |
| 失败处理 | 任何异常都吞掉并记 warning —— **登出失败不得阻断任务**（会话交给上游超时回收） |
| 幂等 | 可重复调用；无论成败都清空本进程 `_session_cookie`，使下次必定重新取会话 |

> ⚠️ **默认路径尚未实测确认。** 它来自
> `_myapp_trash_20260918/root_tmp/_tmp_menu.json`（一份真实的 ZTE 门户菜单 dump）
> 中"注销"菜单项的 URL，属于**强线索但非实测结论**。
> 确认方法：浏览器登录 eFlow → F12 Network → 点"注销" → 读真实请求的 URL 与方法。
> 辅助探针：`TMP/_probe_eflow_logout.py`（默认 dry-run，`--execute` 才发请求）。
> **在确认之前不要打开 `AUTH_LOGOUT_ENABLED`。**

## TLS

| 方向 | 状态 | 出处 |
| --- | --- | --- |
| 对外（用户 → 后端） | **不启用**，uvicorn 无 ssl 参数，仓库内无证书/密钥文件 | `backend_watchdog.py:147-150` |
| 对上游网管/eFlow | **默认关闭证书校验**（`UME_*`/`EFLOW_*`/`TLS_VERIFY` 系列开关），`request_verify=False` | `backend/security_tls.py:29-39`，:18-22 注释自述 MITM 风险 |
| 实时代理 | 只绑 `127.0.0.1`（8787/8790），不对局域网暴露 | `realtime_proxy_vmax.py:396` |

对外如需 HTTPS，请在 nginx 层终结；关闭上游证书校验是"能连通"优先的取舍，若网络路径不完全可信，应显式打开 `TLS_VERIFY` 并部署企业根证书。

## 仓库内的敏感文件（已验证未被 git 跟踪）

| 文件 | 内容 | 状态 |
| --- | --- | --- |
| `CREDENTIALS_LOCAL_REFERENCE.txt` | 各系统账号/口令/Token 的集中速查 | **禁止外发、禁止提交** |
| `backend/.env` | `DATABASE_URL` 等真实连接串 | 同上 |
| `db/app.db` | 含 `credentials` 表明文口令 | 同上（≈954 MB，含业务数据） |
| `backend/services/auth_cache/*.json` | 有效会话 cookie | 同上 |
| `log/*` | 部分报错原文含账号 | 打包外发前先扫一遍 |

注意 `my_app/.gitignore` 的全部内容是一行 `*`（venv 自动生成的残留，非有意设计）。它**恰好**挡住了上面这些文件——已验证三者都未被 git 跟踪。但这是意外效果：`git add -f` 可以绕过，且它同样挡住了所有应该提交的源码，跟踪状态完全依赖更早的强制添加。**不要把它当成安全边界。**

## 手册里禁止出现的内容（字段名级清单）

写文档、贴日志、截图时，以下一律不得出现具体值：

- `DATABASE_URL` 连接串（含用户/口令/IP）
- 各凭据分组 `user`/`secret` 的值，以及 `default_user` 之类带默认值的字段
- 环境变量对应值：`RAN_UME_USER/PASS`、`EFLOW_USER/PASS`、`MW_UME_USER/PASSWORD`、`UME_IN_USER/PASSWORD`、`BATT_USERNAME/PASSWORD`、`CM_USERNAME/PASSWORD`、`FMS_PORTAL_USER/PASS`、`VMAX_CXO_USER/PASS`、`VMAX_GBASE_USER/PASS`、`VMAX_CCA_USER/PASS`、`RAIS_USER/PASS`、`FTP_USER/FTP_PASS`、`EMS_USER/EMS_PASS`、SMTP 授权码、`TWILIO_ACCOUNT_SID/AUTH_TOKEN/PHONE_NUMBER`、`GEMINI_API_KEY`、`MY_APP_API_TOKEN`、`PHONE/SMS_SERVICE_PROVIDER`
- 内网 IP/主机名与端口组合、邮箱服务域名、微信 session key 与 OpenClaw 会话标识
- `backend/services/cn_ems/ems_config.json` 的 `username`/`password`

**分组 key、字段名、环境变量键名可以写。**

## 如果要提升安全性（按投入产出排序）

1. ~~把 `require_protected` 从"回环放行"改为解析真实客户端 IP（`X-Forwarded-For` + 可信代理白名单）~~ —— **2026-10-06 已完成**（`backend/security.py:79-102`，见上文）。覆盖范围：2026-12-31 A-01（凭据/任务配置/远端主机/收件人 12 条）与 A-02（模型对比、删除共享分析归档、批量关工单、电话/短信外呼、KML 导入/重建、实时代理启停、表导入、NUR 排除名单导入、UME 同步、原生看板预热 13 条）已补；其余未挂装饰器的写接口逐条登记在 `docs/workspace/2027-plan/permission-a02-write-endpoint-inventory-v0.1.md`，其中已有函数级判权的保留，普通业务接口保留会话级。
2. `credential_store` 接进 `database.py` 走同一后端，并对 `secret` 列做可逆加密（密钥放环境变量）。
3. 给 `:7038` 加防火墙白名单，只允许 nginx 所在主机访问。
4. 加一层最简单的共享口令登录（够用且不改数据模型），换掉"裸奔"现状。
5. 打开上游 `TLS_VERIFY`。
