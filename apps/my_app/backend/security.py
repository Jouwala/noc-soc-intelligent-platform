"""最小鉴权助手（仅用于保护高危写/触发端点）。

策略：
- 来自本机回环地址(127.0.0.1 / ::1 / localhost) 的请求直接放行
  （前端、同机调度脚本、nginx 反代都走回环，不会受影响）。
- 远程请求必须携带正确的 `X-API-Token` 头，否则 403。
  Token 取自环境变量 MY_APP_API_TOKEN；未设置时远程请求一律拒绝。
这样无需在代码里硬编码新密钥，也不会破坏同机调用。

注意：uvicorn 以 `--proxy-headers` 启动，nginx 反代会带 `X-Forwarded-For`，
所以 `request.client.host` 拿到的是**真实客户端 IP**（局域网访问者不会显示成 127.0.0.1）。

===== XFF 伪造旁路修复（2026-10-06）=====
**背景（修复前的真实漏洞）**：
`request.client.host` 并非原始 socket 对端 —— uvicorn 的 ProxyHeadersMiddleware
在进入应用前就把它**改写**成了 `X-Forwarded-For` 里的值，而它的采信条件是
「TCP 直连方是 127.0.0.1」（forwarded_allow_ips 默认 "127.0.0.1"，
见 uvicorn/middleware/proxy_headers.py:35 与 uvicorn/config.py 的默认值）。

于是形成如下旁路：任何**能经由本机回环发起请求**的组件（本机 nginx、任何监听回环的
反向代理、SSRF 入口、以 127.0.0.1 为目标的本地脚本/浏览器扩展），只要自带一个
`X-Forwarded-For: 127.0.0.1`，就会被判定为「本机」——实测修复前：

    curl -H 'X-Forwarded-For: 127.0.0.1' http://127.0.0.1:7038/api/tasks/config/export
    → 200（应当 403/401）

受影响面不止 require_protected，还包括 `main.py` 的会话中间件
（`portal_auth.client_is_local(request)` → 直接放行，等于**整体鉴权旁路**）。

**修法**：本模块不再只看被改写过的 `request.client.host`，而是复刻门户侧
`server/auth/routes.ts:38` 的既有写法（那里早已显式防住同一威胁）：
  1. 先看 socket 对端是否为回环；
  2. 是回环时，**优先相信** `X-Real-IP` / `X-Forwarded-For` 里的真实客户端地址
     （nginx 在 `location /api/` 用 `proxy_set_header X-Real-IP $remote_addr`
     与 `$proxy_add_x_forwarded_for` 覆盖写入，客户端伪造的值会被替换掉）；
  3. 取到的地址仍属回环才算「本机」。

关键性质：**远程访客经 nginx 访问时，其真实 IP 会被还原出来，因而不再被当成本机**
——这正是修复要达成的效果；而真正同机的调用（不带这些头，或头里就是回环）行为不变。

===== 2026-12-07 二次收紧：**经代理进来的请求一律不算法本机** =====
**背景（本次实测）**：上一版把「转发头里的地址是回环」也判成本机。于是任何在**本机**
终结连接的反向代理/隧道（`tailscale serve`、Cloudflare Tunnel、ngrok、本机 nginx 自访……）
转发进来的外部访客都会被当成 `local` 管理员：代理连 nginx 的对端是 127.0.0.1，nginx 用
`$remote_addr` 写 `X-Real-IP`，值正好是回环 → `client_is_local()` 返回 True → 鉴权中间件
放行、`current_user()` 给出 `{"username":"local","role":"admin"}`。2026-12-07 实测：
`https://localhost/api/auth/me` 不带任何 Cookie 也返回 `local/admin`。

**新判据（两条同时满足才算本机直连）**：
  1. socket 对端是回环；
  2. **没有任何转发头**（`X-Real-IP` / `X-Forwarded-For` / `Forwarded` /
     `X-Forwarded-Host` / `X-Forwarded-Proto` / `CF-Connecting-IP` / `True-Client-IP`）。
     只要出现一个，就说明请求是经代理转发来的 —— 不管转发链里的地址是不是回环，
     都不再算本机。

为什么用「转发头是否存在」而不是「转发头里的 IP 是不是回环」：代理**总会追加**自己的头，
所以头存在 = 一定经过了代理；而头里的值在「代理就监听在本机」这条链路上恰好是 127.0.0.1，
拿它判断只会把远程访客误认成本机。浏览器经 nginx 访问（含在服务器上开 `https://localhost`）
从此一律按远程处理：**必须登录**。

残余风险（已知、未关闭）：一个**不追加任何转发头的裸 TCP 转发器**（`netsh portproxy` /
socat）仍会被当作本机直连 —— 它的 Host 由客户端自带，加 Host 白名单也拦不住（攻击者自己
就能发 `Host: 127.0.0.1`），只会误伤 `TestClient`。彻底关闭需要给本机机器调用
（whatsapp-kb-bot 等）发 `X-API-Token` 并取消「裸回环即信任」，属独立迁移，见
`docs/manual/05-security-and-credentials.md` 的「唯一的接口防护」一节。

===== 2026-12-08 补齐：**已登录管理员也算特权** =====
**背景（本次实测）**：上一条收紧后，浏览器经 nginx（含服务器本机开 `https://localhost`）
一律按远程处理，必须登录 —— 鉴权中间件按会话放行了，但 `require_protected` 仍只认
「本机直连 / X-API-Token」。于是 **admin 登录后在页面上点「立即执行任务」直接 403**
（`POST /api/tasks/eflow_alarm_rules_collect/run`，2026-12-08 实测）。

**新判据**：`is_privileged()` = 本机直连 **或** 正确令牌 **或** 已登录且 `role=admin` 的会话。
非 admin 会话仍然 403；本机直连与令牌两条路径不变。`editable` 类标记与
`require_protected` 共用这一判据，避免「界面显示能改、一保存 403」。

为何不能只信 socket 对端：经 nginx 反代时**所有**请求的对端都是 127.0.0.1，
只看它会让 LAN 上的匿名请求全部拿到管理员身份。必须结合代理头还原真实来源。
"""
import ipaddress
import os
from fastapi import Request, HTTPException

API_TOKEN = os.environ.get("MY_APP_API_TOKEN", "")
_TRUSTED_LOCAL = {"127.0.0.1", "::1", "localhost"}


def _is_loopback(value: str) -> bool:
    """该地址字面量是否表示本机回环。

    比集合成员判断多覆盖 `::ffff:127.0.0.1`（IPv4-mapped IPv6）与整段 127.0.0.0/8；
    非 IP 字面量（如 localhost）退回原集合比较。
    """
    host = (value or "").strip()
    if not host:
        return False
    if host in _TRUSTED_LOCAL:
        return True
    # 去掉可能的端口（"127.0.0.1:1234" / "[::1]:1234"）
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host.lstrip("[")
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    # IPv4-mapped IPv6（::ffff:127.0.0.1）：ipaddress 的 is_loopback 只认
    # ::1，不认映射地址 —— 需看其内嵌的 IPv4 是否回环（2026-11-21 修，#200）。
    mapped = getattr(addr, "ipv4_mapped", None)
    return mapped is not None and mapped.is_loopback


def _forwarded_client(value: str) -> str:
    """取转发链里**最靠近客户端**的那个地址（XFF 是逗号分隔、代理逐个追加）。"""
    return value.split(",")[0].strip()


#: 只要出现任意一个，就说明请求是**经代理**转发来的（见模块 docstring 的
#: 「2026-12-07 二次收紧」）。代理总会追加这些头，因此"存在"比"取值"可靠。
_PROXY_HEADERS = frozenset(
    {
        "x-real-ip",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "forwarded",
        "cf-connecting-ip",
        "true-client-ip",
    }
)


def _has_proxy_headers(request: Request) -> bool:
    return any(key.lower() in _PROXY_HEADERS for key, _ in request.headers.items())


def client_is_local(request: Request) -> bool:
    """请求是否是**未经代理的真本机直连**（内部脚本 / 调度 / 看门狗）。

    两条同时满足才算：对端是回环 + 没有任何转发头。
    浏览器经 nginx（哪怕是从服务器本机开 `https://localhost`）一律返回 False ——
    这类请求必须走登录态。判据与理由见模块 docstring 的「2026-12-07 二次收紧」。
    """
    peer = request.client.host if request.client else ""
    if not _is_loopback(peer):
        # 对端本身就不是回环：无需再看代理头（伪造的头不应提升权限）
        return False

    # 有任何转发头 = 经过代理。**不看头里的值**：代理监听在本机时，头里就是 127.0.0.1，
    # 按值判断会把经隧道进来的外部访客当成本机（2026-12-07 修的就是这个）。
    if _has_proxy_headers(request):
        return False

    # 无任何代理头：确认是同机直连（前端、调度脚本、看门狗）
    return True


def client_ip(request: Request) -> str:
    """取**真实客户端 IP**（经 nginx 反代时按代理头还原），供转发给上游做限流桶。

    与 client_is_local 同源：nginx 在 `location /api/` 用
    `X-Real-IP $remote_addr` 覆盖写入，客户端伪造的同名头会被替换，故可采信。
    注意：`request.client.host` 已被 uvicorn ProxyHeadersMiddleware 改写，不能
    直接当作原始对端地址使用。
    """
    real_ip = request.headers.get("X-Real-IP", "")
    if real_ip.strip():
        return _forwarded_client(real_ip)
    xff = request.headers.get("X-Forwarded-For", "")
    if xff.strip():
        return _forwarded_client(xff)
    return request.client.host if request.client else ""


def has_valid_token(request: Request) -> bool:
    """是否携带了正确的 X-API-Token（未配置该环境变量时恒为 False）。"""
    return bool(API_TOKEN) and request.headers.get("X-API-Token") == API_TOKEN


def is_privileged(request: Request) -> bool:
    """是否具备高危写/触发权限：本机直连 / 正确令牌 / **已登录的管理员会话**。

    2026-12-08 补第三条：2026-12-07 的收紧把「经代理的浏览器请求」判为远程后，
    `require_protected` 只认「本机直连 / X-API-Token」，于是**已登录的 admin 在页面上
    点「立即执行任务」也是 403**（实测 `POST /api/tasks/eflow_alarm_rules_collect/run`）。
    这类端点本来就是给管理员在界面上操作的，把 admin 会话补进特权判据即可；
    **非 admin 会话仍然拒绝**，本机直连与令牌两条路径不变。

    与 `editable` 类标记共用本函数，保证「前端看到能改」和「后端真的允许改」一致。
    """
    return client_is_local(request) or has_valid_token(request) or _session_is_admin(request)


def _session_is_admin(request: Request) -> bool:
    """当前请求是否带着**已登录且 role=admin** 的会话。

    放在函数内 import：`portal_auth` 反向依赖本模块的 `client_is_local`，
    模块级导入会形成循环。异常一律按「不是 admin」处理（宁可 403，不放行）。
    """
    try:
        from backend.services.portal import portal_auth
        user = portal_auth.current_user(request)
    except Exception:  # noqa: BLE001 - 鉴权辅助失败不应变成 500
        return False
    return str((user or {}).get("role") or "").strip().lower() == "admin"


def require_protected(request: Request):
    if is_privileged(request):
        return
    raise HTTPException(
        status_code=403,
        detail="Forbidden: 需从本机访问、携带正确的 X-API-Token 头，或以管理员身份登录",
    )
