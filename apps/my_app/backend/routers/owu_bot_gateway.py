# -*- coding: utf-8 -*-
"""owu_bot_gateway.py - Open WebUI 调用 whatsapp-kb-bot 的服务间网关。

链路：

    Open WebUI（.27，服务端 Function Pipe）
      → POST https://192.168.100.20/api/integrations/openwebui-bot/ask
      → nginx（仅放行 .27）→ 本路由（校验专用令牌）
      → portal_qa_ctl.ensure_service()（9269 不在时按需拉起）
      → 127.0.0.1:9269 /ask（与群里、门户挂件同一套 routeAnswer）

为什么单独开路由，不复用 `/api/portal-qa/ask`：

1. 门户接口走浏览器登录态（会话中间件）；Open WebUI 是另一套账号体系，没有
   my_app Cookie，服务端到服务端调用必须有自己的凭据。
2. 不能把机器通用的 `X-API-Token` 或 `privileged=true` 交给 Open WebUI：那等于
   让它的所有用户都获得 my_app 的管理员特权，号码查询的 ACL 也会被绕过。
   这里只认 `OWU_BOT_GATEWAY_TOKEN` 对应的专用令牌，且**永远**往 bot 传
   `privileged: False`；能否查号码仍由 bot 的 phoneAcl 按真实用户名判定。
3. 会话中间件只放行 `ASK_PATH` 这一个精确路径（见 main.py），其余 `/api/*`
   仍要求登录态。nginx 只对 `.27` 放行该路径（第二道闸）；应用内不直接信任
   可伪造的 `X-Real-IP` / `X-Forwarded-For`，而是用 uvicorn 在
   `--proxy-headers` 下按可信代理还原后的 `request.client.host`（见 `_authorize`
   注释与 `backend_watchdog.py` 显式固定的 `--forwarded-allow-ips`）。

配置（backend/.env，值不进仓库）：

- `OWU_BOT_GATEWAY_TOKEN`：必填，至少 32 字符的随机串；未配置时返回 503（失败关闭）。
- `OWU_BOT_GATEWAY_ALLOW_IPS`：允许的来源 IP，逗号分隔，默认 `192.168.100.27`。
- `PORTAL_QA_URL`：沿用门户问答的上游地址（默认 `http://127.0.0.1:9269`）。
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
import os
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.services.portal import portal_qa_ctl

logger = logging.getLogger(__name__)

router = APIRouter(tags=["openwebui-bot-gateway"])

#: 必须与 main.py 的会话中间件放行路径、nginx 的精确 location 保持一致。
ASK_PATH = "/api/integrations/openwebui-bot/ask"
TOKEN_HEADER = "X-OWU-Bot-Token"
TOKEN_ENV = "OWU_BOT_GATEWAY_TOKEN"
ALLOW_IPS_ENV = "OWU_BOT_GATEWAY_ALLOW_IPS"
DEFAULT_ALLOWED_IP = "192.168.100.27"

#: 与门户挂件同一个上限（见 portal_qa.MAX_QUESTION_CHARS）。
MAX_QUESTION_CHARS = 500

#: bot 的 RAG 单次可达数十秒；与门户接口一样给足 300 秒。
ASK_TIMEOUT_SECONDS = 300.0


class OwuBotAskBody(BaseModel):
    """Open WebUI Pipe 的提问载荷。

    `user` 由 Pipe 从服务端注入的 `__user__` 取（不是浏览器可改的字段）。
    这里刻意不接收 `privileged`：它永远由网关填 False。
    """

    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS)
    lang: Optional[str] = Field(default=None, pattern="^(zh|en)$")
    clientId: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9_.:@#-]*$")
    user: str = Field(default="", max_length=128)


def _normalize_ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return ""


def _allowed_ips() -> set[str]:
    raw = os.environ.get(ALLOW_IPS_ENV, DEFAULT_ALLOWED_IP)
    allowed: set[str] = set()
    for part in raw.split(","):
        ip = _normalize_ip(part)
        if ip:
            allowed.add(ip)
        elif part.strip():
            logger.warning("[owu-bot-gw] 忽略无法解析的 %s 项", ALLOW_IPS_ENV)
    return allowed


def _expected_token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def _authorize(request: Request) -> None:
    """校验来源 IP 与专用令牌；任一不满足都拒绝，不依赖登录态。

    来源地址取 `request.client.host`，**不再**调用 `security.client_ip()`：
    后者无条件优先相信 `X-Real-IP` / `X-Forwarded-For`，任何能直连后端的局域网
    主机都能靠伪造请求头冒充 `.27`。这里依赖 uvicorn 的 ProxyHeadersMiddleware：
    它只在 TCP 对端属于 `--forwarded-allow-ips`（生产显式固定为本机回环
    127.0.0.1）时才采信 `X-Forwarded-For`，否则保留真实 socket 对端。
    本机 nginx 会覆盖 `X-Real-IP` 并用 `$proxy_add_x_forwarded_for` 追加真实
    来源，uvicorn 从右往左取到真实客户端；直连 .27 以外主机伪造两个头都不会
    改变未被信任的 socket 对端，因此仍被拒绝。
    """
    expected = _expected_token()
    if len(expected) < 32:
        # 不告诉调用方是「缺少令牌」还是「令牌太短」以外的配置细节
        logger.error("[owu-bot-gw] %s 未配置或长度不足 32，拒绝服务", TOKEN_ENV)
        raise HTTPException(status_code=503, detail="Open WebUI 问答网关未配置专用令牌")

    source = _normalize_ip(request.client.host if request.client else "")
    if source not in _allowed_ips():
        logger.warning("[owu-bot-gw] 拒绝来源 %s", source or "(unknown)")
        raise HTTPException(status_code=403, detail="Forbidden")

    provided = request.headers.get(TOKEN_HEADER, "")
    if not provided or not hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        logger.warning("[owu-bot-gw] 来源 %s 令牌无效", source)
        raise HTTPException(status_code=403, detail="Forbidden")


def _call_bot(payload: dict) -> httpx.Response:
    """转发到本机 bot 的 /ask。独立成函数便于单测注入假上游。"""
    base = (
        os.environ.get("PORTAL_QA_URL") or f"http://127.0.0.1:{portal_qa_ctl.PORT}"
    ).rstrip("/")
    with httpx.Client(timeout=httpx.Timeout(ASK_TIMEOUT_SECONDS, connect=5.0)) as client:
        return client.post(f"{base}/ask", json=payload)


def _detail_of(resp: httpx.Response, fallback: str) -> str:
    try:
        data = resp.json()
    except ValueError:
        return fallback
    if isinstance(data, dict):
        detail = data.get("error") or data.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()[:500]
    return fallback


@router.post(ASK_PATH)
def owu_bot_ask(body: OwuBotAskBody, request: Request):
    """Open WebUI → bot 的唯一录入点；响应原样透传 bot 的 JSON。"""
    _authorize(request)

    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    try:
        ensure = portal_qa_ctl.ensure_service()
    except Exception as e:  # noqa: BLE001 - 拉起失败按不可用返回
        logger.warning("[owu-bot-gw] ensure_service 异常: %s", e)
        raise HTTPException(status_code=503, detail="问答服务暂时不可用") from e
    if ensure.get("status") in ("missing", "error"):
        logger.warning("[owu-bot-gw] 问答服务未就绪: %s", ensure.get("error"))
        raise HTTPException(status_code=503, detail="问答服务未就绪")

    user = " ".join(body.user.split())
    raw_client_id = body.clientId.strip()
    # 统一用 owu: 命名空间，避免与门户挂件的「用户名#页面id」撞记忆槽
    client_id = raw_client_id if raw_client_id.startswith("owu:") else f"owu:{raw_client_id}"
    if client_id in ("owu:", "owu:default"):
        client_id = f"owu:{user or 'anonymous'}"
    if len(client_id) > 128:
        raise HTTPException(status_code=400, detail="clientId 过长")

    payload = {
        "question": question,
        "clientId": client_id,
        "user": user,
        # 安全红线：绝不把 Open WebUI 的调用变成特权调用（见文件头）。
        "privileged": False,
    }
    if body.lang:
        payload["lang"] = body.lang

    try:
        resp = _call_bot(payload)
    except Exception as e:  # noqa: BLE001 - 连接/超时统一视为上游不可用
        logger.warning("[owu-bot-gw] bot 不可达: %s", e)
        raise HTTPException(status_code=503, detail="问答服务暂时不可用") from e

    if resp.status_code >= 500:
        detail = _detail_of(resp, "问答服务内部错误")
        logger.warning("[owu-bot-gw] bot HTTP %s: %s", resp.status_code, detail)
        raise HTTPException(status_code=502, detail=detail)
    if resp.status_code == 400:
        raise HTTPException(status_code=400, detail=_detail_of(resp, "请求不合法"))
    if resp.status_code != 200:
        logger.warning("[owu-bot-gw] bot 非预期 HTTP %s", resp.status_code)
        raise HTTPException(status_code=502, detail="问答服务返回异常")

    try:
        data = resp.json()
    except ValueError as e:
        raise HTTPException(status_code=502, detail="问答服务返回了无法解析的响应") from e
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="问答服务返回了非预期响应")

    logger.info(
        "[owu-bot-gw] user=%s channel=%s tool=%s ms=%s",
        user or "-",
        data.get("channel", "-"),
        data.get("tool", "-"),
        data.get("ms", "-"),
    )
    return data
