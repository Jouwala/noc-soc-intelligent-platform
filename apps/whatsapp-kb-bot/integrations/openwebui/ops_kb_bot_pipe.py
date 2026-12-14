"""
title: 运维问答助手（KB Bot）
author: NOC/SOC Intelligent Platform
version: 0.1.0
description: 调用 my_app 的 Open WebUI 服务间网关，复用 whatsapp-kb-bot 的查表、实时数据与知识库能力。
"""

# -*- coding: utf-8 -*-
"""
Open WebUI Function（类型 Pipe）—— 把 whatsapp-kb-bot 的整套答题能力接到 .27 的模型选择器。

链路：
    Open WebUI（.27）→ 本 Pipe（Open WebUI 服务端执行）
      → my_app 的 openwebui-bot 网关（.20，专用令牌，仅放行 .27）
      → 127.0.0.1:9269 /ask
      → routeAnswer()（与 WhatsApp 群、门户挂件同一套引擎）

设计约束：
1. **不经过外层模型**：这是一个 Pipe，不是 Tool。用户选中本模型后，问题直接交给 bot，
   查表/统计/实时数据由 bot 自己的脚本与模型处理，答案原样返回，不存在「两个 LLM 改写」。
2. **令牌只放管理员 Valves**：不要写进代码、不要提交到仓库；Valves 是管理员级配置。
3. **永不发送 privileged=true**：号码查询按 Open WebUI 注入的 `__user__` 身份交给 bot
   的 phoneAcl 判定；没有身份或不在名单里就如实拒绝，不能因为能打开 Open WebUI 就放行。
4. **多轮记忆**：用 `owu:<用户id>:<chat_id>` 作为 clientId；bot 自己按它保留最近 5 轮，
   不把 Open WebUI 的完整 messages 传过去，也不让不同用户/对话互相撞记忆槽。
5. **答案写进返回值**：状态提示走 `__event_emitter__`；最终答案必须作为 `pipe()` 的返回值
   返回，否则保存回复时会被 Open WebUI 覆盖（见 Open WebUI 官方 Functions 文档）。
"""

import re
import ssl
from typing import Optional

import httpx
from pydantic import BaseModel, Field

# 与 my_app backend/routers/owu_bot_gateway.py 的契约保持一致
TOKEN_HEADER = "X-OWU-Bot-Token"
MAX_QUESTION_CHARS = 500
ASK_TIMEOUT_SECONDS = 300.0


def _message_text(content) -> str:
    """Open WebUI 的 message.content 可能是 str，也可能是多段 part 列表。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts)
    return ""


def _last_user_question(body: dict, metadata: Optional[dict]) -> str:
    """取本轮用户问题；优先用 Open WebUI 去掉引用/RAG 模板后的原文（如果有）。"""
    meta = metadata if isinstance(metadata, dict) else {}
    base = meta.get("base_user_prompt")
    if isinstance(base, str) and base.strip():
        return base.strip()
    for msg in reversed(body.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") == "user":
            return _message_text(msg.get("content")).strip()
    return ""


def _identity(user: Optional[dict]) -> tuple[str, str]:
    """返回（clientId 用的稳定用户键, 交给 bot 的用户名）。"""
    u = user if isinstance(user, dict) else {}
    uid = str(u.get("id") or u.get("email") or u.get("name") or "anonymous")
    # gateway 对 clientId 有字符白名单；Open WebUI 的 id 通常是 UUID，仍做兜底清洗
    uid = re.sub(r"[^A-Za-z0-9_.:@#-]", "_", uid)[:64] or "anonymous"
    # 与 my_app「号码查询权限」里的登录用户名对齐；__user__ 是服务端注入，浏览器改不了
    who = str(u.get("email") or u.get("name") or "").strip()[:128]
    return uid, who


class Pipe:
    class Valves(BaseModel):
        ASK_URL: str = Field(
            default="https://192.168.100.20/api/integrations/openwebui-bot/ask",
            description="my_app 的 Open WebUI 问答网关地址（不是 9269）",
        )
        BOT_TOKEN: str = Field(
            default="",
            description="专用网关令牌（与 .20 backend/.env 的 OWU_BOT_GATEWAY_TOKEN 相同）",
            json_schema_extra={"input": {"type": "password"}},
        )
        VERIFY_TLS: bool = Field(
            default=True,
            description="校验 .20 的 HTTPS 证书；推荐保持 true，并在 CA_PEM 填内部 CA（或把 CA 装入 .27 信任库）",
        )
        CA_PEM: str = Field(
            default="",
            description="可选：.20 HTTPS 证书的内部 CA（PEM 文本）。填了就只信任该 CA 签发的对端；留空用系统信任库。",
        )

    def __init__(self):
        self.valves = self.Valves()

    async def _emit(self, emitter, description: str, done: bool) -> None:
        if not emitter:
            return
        try:
            await emitter(
                {"type": "status", "data": {"description": description, "done": done}}
            )
        except Exception:
            # 状态提示失败不应影响答题本身
            pass

    async def pipe(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __event_emitter__=None,
        __chat_id__: Optional[str] = None,
        __metadata__: Optional[dict] = None,
    ):
        question = _last_user_question(body, __metadata__)
        if not question:
            return "请先输入要问运维助手的问题。"
        question = question[:MAX_QUESTION_CHARS]

        uid, who = _identity(__user__)
        chat_id = str(__chat_id__ or (__metadata__ or {}).get("chat_id") or "api")
        chat_key = re.sub(r"[^A-Za-z0-9_.:@#-]", "_", chat_id)[:48] or "api"
        payload = {
            "question": question,
            "clientId": f"owu:{uid}:{chat_key}",
            "user": who,
        }

        ask_url = (self.valves.ASK_URL or "").strip()
        token = (self.valves.BOT_TOKEN or "").strip()
        if not ask_url or not token:
            raise RuntimeError("运维问答助手尚未配置：请管理员在 Functions → Valves 填写 ASK_URL 与 BOT_TOKEN")

        verify = bool(self.valves.VERIFY_TLS)
        ca_pem = (self.valves.CA_PEM or "").strip()
        if verify and ca_pem:
            try:
                # httpx 会把 verify 的字符串参数当文件路径；PEM 文本要用 SSLContext。
                verify = ssl.create_default_context(cadata=ca_pem)
            except Exception as e:
                raise RuntimeError("运维问答助手的 CA_PEM 不是有效的 PEM 证书") from e

        await self._emit(__event_emitter__, "正在查询运维助手…", False)
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(ASK_TIMEOUT_SECONDS, connect=10.0),
                verify=verify,
            ) as client:
                resp = await client.post(
                    ask_url,
                    json=payload,
                    headers={TOKEN_HEADER: token, "Accept": "application/json"},
                )
        except httpx.TimeoutException as e:
            await self._emit(__event_emitter__, "查询超时", True)
            raise RuntimeError("运维问答助手查询超时，请稍后重试") from e
        except Exception as e:
            await self._emit(__event_emitter__, "无法连接运维问答助手", True)
            raise RuntimeError(f"无法连接运维问答网关（{type(e).__name__}）") from e

        if resp.status_code != 200:
            detail = ""
            try:
                data = resp.json()
                if isinstance(data, dict):
                    detail = str(data.get("detail") or data.get("error") or "")
            except Exception:
                detail = ""
            detail = detail[:300] or f"HTTP {resp.status_code}"
            await self._emit(__event_emitter__, "运维问答助手返回错误", True)
            raise RuntimeError(f"运维问答助手不可用：{detail}")

        try:
            data = resp.json()
        except ValueError as e:
            await self._emit(__event_emitter__, "运维问答助手返回异常", True)
            raise RuntimeError("运维问答助手返回了无法解析的响应") from e
        if not isinstance(data, dict) or data.get("ok") is not True:
            detail = ""
            if isinstance(data, dict):
                detail = str(data.get("error") or data.get("detail") or "")[:300]
            await self._emit(__event_emitter__, "运维问答助手返回异常", True)
            raise RuntimeError(f"运维问答助手返回异常：{detail or '未知错误'}")

        answer = str(data.get("answer") or "").strip()
        channel = str(data.get("channel") or "")
        tool = str(data.get("tool") or "")
        note = "已返回运维助手答案"
        if channel or tool:
            note += f"（{channel}{('/' + tool) if tool else ''}）"
        await self._emit(__event_emitter__, note, True)
        if not answer:
            return "运维助手没有返回内容，请换个问法再试。"
        return answer
