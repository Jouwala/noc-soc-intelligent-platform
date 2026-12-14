# RAG 新窗口打开仍是中文（2026-12-14）

> 关联：[architecture.md](architecture.md) 九之十三（RAG 经 `.20:9443` 反代）与
> `v3/olbrportal/assets/olbr.js` 里 2026-10-15 的 `?lang=` 说明。

## 现象与根因

英文门户（`/v3/olbrportal/`）里点 RAG 的「Open Link」（或在看板查看器里点「在新窗口中打开」），
实际打开的是 `https://192.168.100.27/`，界面是中文。

根因是**新窗口这条路绕过了门户的 RAG 归一出口**：

1. 线上共享目录 `/api/portal-catalog` 的 no=46（RAG）仍存旧直连地址
   `https://192.168.100.27/`（运行文件 `apps/my_app/backend/data/portal_catalog.json:753`，
   该文件被 git 忽略，只改线上数据，不随代码入库）。
2. 内嵌 iframe 走 `qaSrc()`：RAG 被归一为 `https://192.168.100.20:9443/?lang=en`，
   本来是正确的。
3. 但 `#qaOpen` 用的是 `esc(cur.item.url || '#')`（原始目录 URL）。MsPortal 查看器的
   `showExternal()` / 重载 / 新窗口按钮同样直接用 `it.url` / `current.url`。
   于是 `.27` 直连被原样打开：既绕过 `.20:9443` 反代，也没有 `?lang=en`。
4. Open WebUI 的 i18next 检测顺序是
   `querystring → localStorage → defaultLocale → navigator`，查询参数名 `lang`、
   本地缓存键 `locale`。裸 `.27` 没有查询参数 → 命中 `.27` 这个 origin 下的
   `localStorage.locale`（中文用户是 `zh-CN`）或中文浏览器语言 → 中文界面。

## 改动

- `v3/olbrportal/assets/olbr.js`
  - 新增 `isRagUrl()`（:5876）、`ragSrc()`（:5885）、`qaOpenSrc()`（:5892）。
  - `qaSrc()` 的 RAG 分支改为 `if (u && isRagUrl(u)) return ragSrc();`（:5955）。
  - `#qaOpen` 的 href 改为 `esc(qaOpenSrc(cur))`（:5996）。
  - `ragSrc()` 统一输出 `https://192.168.100.20:9443/?lang=en|zh`：**中英文都显式带
    `?lang=`**（原来只在英文时带）。原因：Open WebUI 会把检测结果缓存到本 origin 的
    `localStorage.locale`；只给英文带参数时，先英文后中文会命中旧缓存仍是英文。
    非 RAG 页签仍返回目录原 URL（新窗口要完整页，不带 `embed=1` / `maponly=1`）。
- `v4/olbrportal/assets/olbr.js`：同一处 `#qaOpen` 与 `qaSrc()` 按同样口径修
  （`isRagUrl()` :5432、`ragSrc()` :5441、`qaOpenSrc()` :5448；锚点 :5551）。
- `MsPortal/assets/viewer.js`
  - 新增 `externalOpenSrc()`（:583）：仅 RAG 归一为 `.20:9443/?lang=en|zh`，其他
    外部系统保持目录原 URL（第三方不认 `lang`，不能顺手加）。
  - `showExternal()` 的占位按钮 href（:610）、重载按钮（:711）、「Open in new window」
    按钮（:718）都改走它。
- `v3/team_portal/assets/olbr.js`：由 `python scripts/patch_team_portal.py` 重新生成，
  **不手改**；`check:team-scope` 4 项 ✓。
- 运行目录：no=46 的 `url` 由 `https://192.168.100.27/` 改为
  `https://192.168.100.20:9443/`（`apps/my_app/backend/data/portal_catalog.json:753`）。
  改动前备份为同目录 `portal_catalog.json.bak_20261214_rag_open_lang`。
  已核对 `git diff --no-index --numstat` 为 `1 1`：只有这一行 URL 变了，无格式/结尾改动。
- 回归测试：新增 `v3/ragOpenLang.test.ts`（已登记进 `apps/portal/package.json` 的 `npm test`）。

## 验证（2026-12-14）

- `node --check`：v3 / v3 团队 / v4 / viewer 四份 JS 全通过。
- `cd apps/portal && npm test`：**97/97 通过**（原有 94 + 新增 3：v3、v4、Viewer）。
  用例覆盖 .27 直连、8443 旧端口、3000 旧协议、.20:9443 幂等归一、中英两种语言、
  非 RAG（my_app 深链 / 第三方）原样返回、以及调用点确实走了助手函数。
- `cd apps/portal`：`npm run lint`、`npm run check:team-scope`（4 项 ✓）、
  `npm run check:docs`（6/6 ✓）、`npm run check:i18n` ✓。
- 线上静态资产与磁盘 SHA-256 一致（nginx 直接 alias，无需重启）：
  v3 `olbr.js`、v4 `olbr.js`、`MsPortal/assets/viewer.js` 均 HTTP 200 且 `live == disk`。
- 实测后端 `GET http://127.0.0.1:7038/api/portal-catalog`：74 条，no=46 的 url 已是
  `https://192.168.100.20:9443/`；全部条目里 `.27` 计数为 0。
- 真实 Chromium（headless）按原路径回放：把内置 `MsPortal/assets/data.js` 的 RAG URL
  用路由拦截回放为旧 `https://192.168.100.27/`，中文浏览器里：
  - v3 点 EN 再点 RAG 页签：`#qaOpen` 的 href 与 `#qaFrame` 的 data-src 都是
    `https://192.168.100.20:9443/?lang=en`，`<html lang>` = `en`，0 个 pageerror。
  - Viewer（`?no=46&gid=Knowledge%20Q%26A&lang=en`，仅本地路由桩 `/api/auth/me`，
    不写服务端、不用凭据）：`#phBtn` href 为 `.../?lang=en`，点 `#openBtn` 弹出的
    新窗口地址也是 `.../?lang=en`，0 个 pageerror。
  - Open WebUI 自身对照：`?lang=en` → `<html lang="en-US">`、`localStorage.locale=en-US`、
    界面英文；`?lang=zh` → `zh-CN`、中文；不带参数 → 中文浏览器下命中 `zh-CN`、中文。
    证明修复的 `?lang=` 确实被 Open WebUI 接受，问题不在它的语言包。
- `node ops/deploy/agent-done-check.mjs` 快检：已执行的 7 道守卫全通过；脚本提示的
  「my_app 前端构建未执行」是因为工作区里**其他 agent 在途**的 my_app 前端改动，本修复
  没有改 my_app 前端源码，刻意不跑构建以免把别人的 WIP 发布到 `_fe_dist`。

## 回滚

- 代码：`git revert <本次提交>`（或还原 `v3/olbrportal/assets/olbr.js`、
  `v4/olbrportal/assets/olbr.js`、`MsPortal/assets/viewer.js`、
  `v3/team_portal/assets/olbr.js`、`package.json`、删除 `v3/ragOpenLang.test.ts` 与本文件）。
  团队门户可再跑 `python scripts/patch_team_portal.py` 生成；仅静态资产，刷新即生效。
- 运行目录：用 `portal_catalog.json.bak_20261214_rag_open_lang` 覆回
  `apps/my_app/backend/data/portal_catalog.json`（仅数据，无需重启后端）。
