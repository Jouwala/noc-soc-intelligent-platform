# 把 KB Bot 合并进 MS Assistent（Open WebUI .27）

> 2026-12-14 最终方案。`https://192.168.100.27:443/` 的模型选择器**只保留 `MS Assistent` 一个入口**；
> 用户不再需要在「MS Assistent」和「运维问答助手（KB Bot）」之间选择。

## 最终链路

```text
MS Assistent（模型 id: deepseek-flash）
  → Open WebUI Function Filter「MS Assistent · KB Bot 预取注入」（id: ops_kb_bot_inject）的 inlet
  → POST https://192.168.100.20/api/integrations/openwebui-bot/ask
  → nginx（仅 allow 192.168.100.27）
  → my_app backend/routers/owu_bot_gateway.py（专用令牌 + uvicorn 按可信代理还原后的对端地址）
  → portal_qa_ctl.ensure_service() → 127.0.0.1:9269 /ask → routeAnswer()
      ├─ bot answered=true：把答案作为【权威答案】注入 system 上下文，清空本轮 tool_ids，
      │   要求外层模型原样输出（不改数字/结论/来源），外层不再调工具；
      └─ bot 未命中 / 通道异常：不改原 body，MS Assistent 继续用原有 eflow_tt_data、
          原知识库和 deepseek-flash 回答。
```

## 为什么是 inlet Filter，而不是 Pipe / Tool

- **Pipe（独立模型）**：会多出一个模型选项，用户反馈「两个选择不友好」；而且问题直接绕过 MS Assistent 原有能力。已停用并从普通用户撤销，仅管理员可见/已停用备用。
- **Tool 由外层模型调用**：实测 Open WebUI 0.12.0 下 MS Assistent 的外层 `deepseek-flash` 在 native 模式把工具调用吐成 DSML 文本（不是结构化 `tool_calls`），`legacy` 模式也不选工具且很慢（约 227s），无法保证稳定触发。因此不依赖外层模型“自愿”调用。
- **inlet Filter（采用）**：每轮用户消息进入模型前，先确定性调用 KB Bot；答上了就注入权威答案、清空本轮工具并强制原样输出；答不上就原样放行原有 MS Assistent 流程。模型选择器仍只有一个 MS Assistent，且原始 `eflow_tt_data` 工具、原始 system prompt 都保留。

## 文件

| 文件 | 用途 |
| --- | --- |
| `ops_kb_bot_filter.py` | Open WebUI Function（class Filter，type=filter）源码；inlet 预取注入 |
| `ops_kb_bot_inject_import.json` | 管理员界面 **Settings → Functions → Import JSON** 导入文件（不含令牌/CA 值） |
| `test_ops_kb_bot_filter.py` | 无网络单测（注入、清工具、回退、身份、ACL 边界） |

相关后端/运维文件：

| 位置 | 内容 |
| --- | --- |
| `apps/my_app/backend/routers/owu_bot_gateway.py` | 服务间网关：`POST /api/integrations/openwebui-bot/ask`（专用令牌 + 来源 IP + 按需拉起 9269；永远 `privileged:false`） |
| `apps/my_app/backend/.env.example` | `OWU_BOT_GATEWAY_TOKEN`、`OWU_BOT_GATEWAY_ALLOW_IPS` 配置项说明（真实值只在被 gitignore 的 `.env`） |
| `apps/my_app/nginx/owu_bot_gateway_location.conf` | nginx 精确 location 的仓库留档（生效位置：`nginx-1.28.0/conf/nginx.conf` 443 server，位于 `/api/` 之前） |
| `apps/whatsapp-kb-bot/certs/liberia-noc-ca.pem` | `.20` HTTPS 证书的内部 CA（公开证书，非私钥） |

## 生产已生效的 Open WebUI 配置（2026-12-14）

- Function **`ops_kb_bot_inject`**（type `filter`，active）已创建；Valves：
  `ASK_URL=https://192.168.100.20/api/integrations/openwebui-bot/ask`、
  `BOT_TOKEN`＝`.20` `OWU_BOT_GATEWAY_TOKEN` 同值、`VERIFY_TLS=true`、
  `CA_PEM`＝`certs/liberia-noc-ca.pem` 全文、`MIN_QUESTION_CHARS=2`。令牌/CA 都不进仓库。
- MS Assistent（`deepseek-flash`）：`meta.toolIds = ["eflow_tt_data"]`（保持原有工具）、
  `meta.filterIds = ["ops_kb_bot_inject"]`；原始 `params.system`、`params.function_calling`（不设置＝native 默认）、
  `meta`/`access_grants` 保持原值。`meta.description` 未强改。
- 旧的独立 `ops_kb_bot` Pipe Function 已 **停用**并撤销公开只读授权（模型选择器不再出现）；
  未采用的 `ops_kb_bot_ask` Tool 已从 Open WebUI 删除。管理员与 `.27:443` 普通用户刷新后都只见 MS Assistent。

## 管理员从零复现

1. 管理员登录 `https://192.168.100.27:8443/`。
2. **Settings → Functions → Import JSON** 选 `ops_kb_bot_inject_import.json`（或新建 Filter 贴 `ops_kb_bot_filter.py`，ID `ops_kb_bot_inject`）。
3. 打开 Enabled，进 Valves 填写 `ASK_URL`、`BOT_TOKEN`、`CA_PEM`（保持 `VERIFY_TLS=true`）。
   `.27` 默认不信任 `.20` 的内部 CA：不填 `CA_PEM` 而只用 true 会连接失败；不要长期 `VERIFY_TLS=false`。
4. 在 Workspace → Models 编辑 **MS Assistent**，把它挂到 Filters（或 API 更新模型 `meta.filterIds` 追加 `ops_kb_bot_inject`）。
   **不要**把 `ops_kb_bot_ask` 作为 Tool 挂上去（本环境 deepseek-flash 的 native DSML 问题，见上）。
5. 刷新 `.27:443` 页面，模型选择器应只有 **MS Assistent**。

## 行为与边界

- **答案同源**：Filter 走 my_app 网关 → bot 同一个 `/ask` → `routeAnswer()`；查表、工单统计、单票、站点告警/属性、库房、VMAX 等口径与群、门户一致。
- **权威注入**：只有 bot `answered=true` 才注入；`AUTHORITATIVE_NOTE_TEMPLATE` 要求外层保留数字、级别、告警码、时间、站点名、根因、来源行及无权/未找到说明，不改写重算。外层模型只做语言外壳。
- **失败回退**：网关 403/503/超时、bot 未命中、`answered=false` 时 body 原样放行，MS Assistent 原有工具/知识继续工作（本改造不让 MS Assistent 整体依赖 bot）。
- **身份/权限**：Filter 用服务端注入的 `__user__` email/name 填网关 `user`，网关**永远**向 bot 传 `privileged:false`；号码（TEL/VMAX CCA）仍走 bot `phoneAcl`，普通 `.27` 用户默认被拒。不要通过改 Filter 绕过 ACL。
- **多轮**：`clientId = owu:ms:<user.id>:<chat_id>`（API 无 chat_id 用 `api`），bot 保留最近 5 轮；与门户挂件、旧 Pipe 记忆槽隔离。追问「那昨天呢？」依赖此槽位。
- **性能**：每轮先等 bot 返回（查表约 1–2s；实时统计约 10–15s；RAG 可达数十秒），随后外层模型原样输出（约 1–2s）。Filter 不是 token 流式直出，但最终回复会正常保存。
- **安全**：9269 仍只绑 `127.0.0.1`；nginx 仅 `.27`；my_app 再校验专用令牌与来源地址。来源地址取 uvicorn `--proxy-headers` 在可信代理（`--forwarded-allow-ips` 显式固定为 `127.0.0.1`）之后还原的 `request.client.host`，不直接信任可伪造的 `X-Real-IP` / `X-Forwarded-For`；`.20` 本机带对令牌也进不来。网关日志前缀 `[owu-bot-gw]` 不记问题正文/令牌。Filter 源码里不写死令牌。

## 验证（2026-12-14 实测）

- `.27:443` NOC 普通用户 `/api/models?refresh=true` → 仅 `[('deepseek-flash','MS Assistent')]`（旧 `ops_kb_bot` 已不出现）。
- 经 **MS Assistent** 问「告警码 99933 是什么意思？」→ HTTP 200，约 **1.4s**，内容原样：`告警码 99933 → SITE DOWN DUE TO POWER OFF，累计 TT 单 20776 / 来源：TT单-告警码字典.md`。
- 问「今天有多少 TT 还没闭环？」→ 约 **10.3s**，返回实时统计 `2026-12-14 工单共 76 个 / 其中未闭环 62 个 / 级别分布：P1 0、P2 34、P3 14、P4 28`；追问「那昨天呢？」→ 约 **1.7s**，正确切换为 `2026-12-13 工单 69 个 / 其中未闭环 46 个 …`。
- 网关日志 `[owu-bot-gw]`（`channel=lookup/stats/sitealarm/kb …`）证实请求来自 `.27` Filter 的网关调用；NOC 普通用户 TEL 号码查询仍被 bot `phoneAcl` 拒绝。
- 管理员 8443 `/api/models?refresh=true` 也已无旧 `ops_kb_bot` 选项。

## 排查与回退

- MS Assistent 没答出运维问题/仍报工具错误：确认 Function `ops_kb_bot_inject` active、Valves 正确、MS Assistent `meta.filterIds` 含它；看 my_app 日志是否有 `[owu-bot-gw]` 请求。
- Open WebUI 报连接错误：先看 `CA_PEM`/`VERIFY_TLS`，再确认 `.27 → .20:443` 与网关 URL（不是 9269）。
- 403 / 503：分别核对来源 IP（直连伪造 `X-Real-IP` / `X-Forwarded-For` 也会 403）/`BOT_TOKEN`，
  以及 `portal_qa_ctl` / `log/portal_qa_*.log`。若网关出现 401（不是本路由的 403），
  说明请求在进入本路由前就被 `main.py` 会话中间件拦下——核对正在运行的源码是否包含
  `owu_bot_gateway.ASK_PATH` 的放行分支与 router 挂载（集成必须已合入运行分支，不能只存在于
  临时工作区）。
- 回退：在 Workspace → Models 把 MS Assistent 的 Filter `ops_kb_bot_inject` 移除（或停用 Function）即恢复原 MS Assistent；旧独立 Pipe `ops_kb_bot` 仍在该库中为停用状态，可在 Functions 里手动启用（管理员备用；曾提交的 Pipe 源码在 git `c83b857b`，如需长期使用可恢复）。
