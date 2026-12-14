# Open WebUI（.27）接入 whatsapp-kb-bot

> 2026-12-14 上线。把 `.27` Open WebUI 的「运维问答助手（KB Bot）」模型接到
> whatsapp-kb-bot 的既有答题链路；与 WhatsApp 群、门户右下角问答挂件同一套答案。

## 链路

```text
Open WebUI（.27，模型选择器选「运维问答助手（KB Bot）」）
  → Function Pipe `ops_kb_bot`（Open WebUI 服务端 Python）
  → POST https://192.168.100.20/api/integrations/openwebui-bot/ask
  → nginx（仅放行 192.168.100.27）
  → my_app `backend/routers/owu_bot_gateway.py`（校验专用令牌 + 来源 IP）
  → portal_qa_ctl.ensure_service()（9269 不在时按需拉起）
  → 127.0.0.1:9269 /ask → routeAnswer()
```

**为什么是 Pipe 而不是 Tool**：Pipe 是一个独立模型，问题直接交给 bot 的 `routeAnswer`
（规则查表 / 实时数据 / 知识库 RAG），答案原样返回；没有外层大模型二次改写，也不要求
外层模型会 function calling。Tools/OpenAPI 可留作以后再做的“通用模型按需调用”增强。

## 文件

| 文件 | 用途 |
| --- | --- |
| `ops_kb_bot_pipe.py` | Open WebUI Function 源码（Pipe，标题「运维问答助手（KB Bot）」） |
| `ops_kb_bot_import.json` | Open WebUI 管理员界面 **Settings → Functions → Import JSON** 可导入的文件；不含令牌/CA 值 |

相关后端/运维文件：

| 位置 | 内容 |
| --- | --- |
| `apps/my_app/backend/routers/owu_bot_gateway.py` | 网关路由：`POST /api/integrations/openwebui-bot/ask` |
| `apps/my_app/backend/.env.example` | `OWU_BOT_GATEWAY_TOKEN`、`OWU_BOT_GATEWAY_ALLOW_IPS` 配置说明（真实值只在被 gitignore 的 `.env`） |
| `apps/my_app/nginx/owu_bot_gateway_location.conf` | nginx 生效 location 的留档（实际生效：`nginx-1.28.0/conf/nginx.conf` 的 443 server 块，位于 `/api/` 之前） |
| `apps/whatsapp-kb-bot/certs/liberia-noc-ca.pem` | .20 HTTPS 证书的内部 CA（PEM 公开证书，非私钥） |

## 管理员安装步骤（.27，Open WebUI 0.12.0）

1. 用 Open WebUI **管理员**登录 `https://192.168.100.27:8443/`。`https://192.168.100.27/`
   是带 NOC trusted-header SSO 的日常入口；普通用户由公开只读授权看到该模型。
2. 打开 **Settings（设置）→ Functions（函数）** → **Import JSON**，选 `ops_kb_bot_import.json`。
   （也可新建空白 Function 后把 `ops_kb_bot_pipe.py` 全文粘进去，ID 用 `ops_kb_bot`。）
3. 点该 Function 的 **Enabled** 开关，打开 **Valves** 填：
   - `ASK_URL`：`https://192.168.100.20/api/integrations/openwebui-bot/ask`（默认已填）
   - `BOT_TOKEN`：与 `.20` 的 `apps/my_app/backend/.env` 中 `OWU_BOT_GATEWAY_TOKEN` 相同
     （至少 32 字符的随机串；不要复用 `MY_APP_API_TOKEN` / Open WebUI 静态 Key）
   - `VERIFY_TLS`：保持 `true`
   - `CA_PEM`：粘贴 `certs/liberia-noc-ca.pem` 全文（或把该 CA 安装到 Open WebUI
     所在服务器的系统信任库后留空）。实测 `.27` 默认不信任内网 CA：只填 true 会报
     `无法连接运维问答网关（ConnectError）`；**不要长期用 `VERIFY_TLS=false` 绕过**。
4. 给普通用户可见性（管理员可见原始 Pipe，普通用户默认看不到——0.12.0 的模型访问控制只把
   有 DB 授权记录的模型给非管理员）。管理员可在 Workspace → Models 设置公开只读，或调用一次：

   ```bash
   curl -k -X POST https://192.168.100.27:8443/api/v1/models/model/access/update \
     -H "Authorization: Bearer <管理员会话令牌>" -H "Content-Type: application/json" \
     -d '{"id":"ops_kb_bot","name":"运维问答助手（KB Bot）",
          "access_grants":[{"principal_type":"user","principal_id":"*","permission":"read"}]}'
   ```

   这会为原始 Pipe 模型写一条访问授权（`ops_kb_bot` 仍是 pipe）。若模型列表缓存未刷新，
   登录后调用 `GET /api/v1/models?refresh=true` 或重新打开页面。
5. 在 `https://192.168.100.27:443/`（日常入口）刷新页面，模型选择器里应多出
   **运维问答助手（KB Bot）**。选中它提问即可；不选它时原有模型（如 `deepseek-flash / MS Assistent`）不变。

## 行为与边界

- **同源**：`src/http-server.js` 的 `/ask` → `routeAnswer()`；查表、工单统计、单票、
  站点告警/属性、库房、VMAX 等由 bot 原有路由决定，本接入不改任何口径。
- **身份**：Pipe 把 Open WebUI 服务端注入的 `__user__` 的 email/name 放进网关的 `user`，
  网关**永远**向 bot 传 `privileged: false`。号码（TEL/VMAX CCA）查询仍由 bot 的
  `phoneAcl` 按名单判定；普通 `.27` 用户默认被拒绝（`noc@noc` 不在号查名单里）。
  如需让某个 Open WebUI 用户查号码，在 my_app「号码查询权限」页加入其 email，不要放开 privileged。
- **多轮**：`clientId = owu:<user.id>:<chat_id>`，bot 侧保留最近 5 轮；不同用户/会话隔离。
  聊天窗口的“清空对话”会开新 chat_id，等于新会话；bot 的进程内存旧槽会按 TTL/容量淘汰。
- **非流式**：bot `/ask` 一次返回完整 JSON；Pipe 先发状态「正在查询运维助手…」，完成后把答案作为
  `pipe()` 返回值（可被 Open WebUI 正常保存）。超时 300s，查表约毫秒级、实时统计十几秒、RAG 数十秒。
- **安全**：9269 仍只绑 `127.0.0.1`；网关入口 nginx `allow 192.168.100.27; deny all;`，
  my_app 再校验 `X-Real-IP` 与专用令牌（长度 ≥32），两者缺一即拒绝；`.20` 本机即使带对令牌也进不来 nginx。
  令牌/CA 不进仓库；管道不记录问题正文。

## 验证（2026-12-14 实测）

- 无令牌 / 错令牌 / 非 `.27` 来源 → 403；`.20` 本机经 nginx 即使带对令牌 → 403。
- `.27` 的 Open WebUI（管理员 8443，NOC 普通用户 443）选 `ops_kb_bot` 问
  「告警码 99933 是什么意思？」→ `告警码 99933 → SITE DOWN DUE TO POWER OFF，累计 TT 单 20776`，
  来源 `TT单-告警码字典.md`。
- 443 NOC 用户问「今天有多少 TT 还没闭环？」→ 实时统计（2026-12-14 工单 72、未闭环 59）；
  追问「那昨天呢？」→ 0.5s 正确切换为 2026-12-13 数据，证明多轮记忆可用。
- 后端日志 `[owu-bot-gw]` 可见 `user=noc@noc channel=lookup/stats/kb` 与耗时；Open WebUI TLS 校验保持 true。

## 排查与回退

- Open WebUI 报 `无法连接运维问答网关（ConnectError）`：先看 CA（见上）；再确认 `.27 → .20:443`
  可达、网关 URL 是 `/api/integrations/openwebui-bot/ask` 而非 9269。
- 报 403：核对 `.27` 源 IP 在 nginx `allow` 与 `OWU_BOT_GATEWAY_ALLOW_IPS`、`BOT_TOKEN` 是否与 `.20` 一致。
- 报 503：看 my_app `log/portal_qa_*.log` 与 bot `/health`；9269 会按需拉起。
- 回退：Open WebUI 里禁用/删除 Function `ops_kb_bot`（或撤销公开授权即仅管理员可见）；
  `.20` 可移除 nginx location 并 reload、回退 my_app 提交并清除 `.env` 中两项（可选保留休眠）。
