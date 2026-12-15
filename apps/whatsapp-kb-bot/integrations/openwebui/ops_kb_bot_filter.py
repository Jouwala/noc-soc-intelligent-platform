"""
title: MS Assistent · KB Bot 预取注入（inlet）
description: 让 MS Assistent 自动具备 whatsapp-kb-bot 的能力：每轮先向 KB Bot 网关取权威答案，若 bot 已答上则把答案注入上下文并要求原样输出、不再调工具；bot 未命中时保持 MS Assistent 原有流程。配合 MS Assistent（deepseek-flash）使用，用户只需一个模型入口。
author: NOC/SOC Intelligent Platform
version: 0.1.0
required_open_webui_version: 0.12.0
"""

# -*- coding: utf-8 -*-
"""
Open WebUI Function → Filter（inlet）—— 确定性合并 KB Bot 到 MS Assistent。

为什么不是只挂 Tool：MS Assistent 外层模型 deepseek-flash 在 0.12.0 native 模式下会
把工具调用输出成 DSML 文本（不是结构化 tool_calls），改 legacy 模式也不选工具且很慢。
因此不能依赖外层模型“自愿”调用 KB Bot。

做法：
1. 每轮用户消息进入模型前，本 Filter 先调 my_app 网关 → bot 的 `/ask`；
2. bot `answered=true` → 把它返回的答案作为**权威资料**放到 system 上下文，清空本轮
   `tool_ids`，并明确要求外层模型原样输出（不重算/不改写/不再调工具）。外层的
   deepseek-flash 只做语言与排版外壳；答案来自 bot 的同一套 routeAnswer。
3. bot 未命中或通道故障 → 不改原文、不动原工具，让 MS Assistent 继续用原有
   eflow_tt_data 工具 / 知识库 / 模型自身回答，保持原有能力。

边界：
- 仍只走 my_app 的 `X-OWU-Bot-Token` 网关，`privileged:false`、`user` 由 `__user__`
  注入、号码查询走 bot phoneAcl；令牌只在管理员 Valves。
- 只在非 toggle 的 inlet 运行（挂到 MS Assistent 的 `meta.filterIds`）；后台标题/标签等
  任务不跑 Filters（Open WebUI 行为），不会产生额外 KB 请求。
- 本 Filter 不自行编造答案：只有 bot `answered=true` 才注入。
"""

import re
import ssl
from typing import Optional

import httpx
from pydantic import BaseModel, Field

TOKEN_HEADER = "X-OWU-Bot-Token"
MAX_QUESTION_CHARS = 500
ASK_TIMEOUT_SECONDS = 300.0

AUTHORITATIVE_NOTE_TEMPLATE = """

【KB Bot 本轮预取的权威运维答案 · 最高优先级 · 必须遵守】
系统已用 whatsapp-kb-bot（与 WhatsApp 群、门户问答助手同一答题引擎）取得以下答案：
<<<KB_BOT_ANSWER
{answer}
KB_BOT_ANSWER
>>>

请对用户当前问题直接输出以上 KB_BOT_ANSWER 的内容，并遵守：
1. 原样保留全部数字、级别、告警码、时间、站点名、根因、来源行，以及「无权查询 / 未找到 / 知识库没有」等如实说明；不得重算、改写、省略、补充或翻译。
2. 忽略本轮任何工具（包括 eflow_tt_data、lookup_alarm_code 等）；不要再调用工具，也不要提“预取/系统/工具返回”等内部过程。
3. 若答案是拒绝查询，原样说明拒绝；不要尝试用其他工具绕过。
4. 不要在答案前后添加额外解释或客套话；直接给出答案。
"""


def _message_text(content) -> str:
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
    meta = metadata if isinstance(metadata, dict) else {}
    base = meta.get("base_user_prompt")
    if isinstance(base, str) and base.strip():
        return base.strip()
    for msg in reversed(body.get("messages") or []):
        if isinstance(msg, dict) and msg.get("role") == "user":
            return _message_text(msg.get("content")).strip()
    return ""


def _identity(user: Optional[dict]) -> tuple[str, str]:
    u = user if isinstance(user, dict) else {}
    uid = str(u.get("id") or u.get("email") or u.get("name") or "anonymous")
    uid = re.sub(r"[^A-Za-z0-9_.:@#-]", "_", uid)[:64] or "anonymous"
    who = str(u.get("email") or u.get("name") or "").strip()[:128]
    return uid, who


def _append_system_context(messages: list, note: str) -> list:
    """把权威答案附加到现有首条 system（无则新建），返回新的 messages。"""
    out = list(messages)
    for i, msg in enumerate(out):
        if isinstance(msg, dict) and msg.get("role") == "system":
            content = msg.get("content")
            if isinstance(content, str):
                out[i] = {**msg, "content": content + note}
                return out
            if isinstance(content, list):
                out[i] = {**msg, "content": [*content, {"type": "text", "text": note}]}
                return out
    out.insert(0, {"role": "system", "content": note.strip()})
    return out


class Filter:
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
            description="校验 .20 的 HTTPS 证书；推荐保持 true，并在 CA_PEM 填内部 CA",
        )
        CA_PEM: str = Field(
            default="",
            description=".20 HTTPS 证书的内部 CA（PEM 文本，公开证书）；留空用系统信任库",
        )
        MIN_QUESTION_CHARS: int = Field(
            default=2,
            description="少于该长度的消息（如「嗯」「ok」）不预取，直接交给原模型",
        )

    def __init__(self):
        self.valves = self.Valves()

    async def _emit(self, emitter, text: str, done: bool) -> None:
        if not emitter:
            return
        try:
            await emitter({"type": "status", "data": {"description": text, "done": done}})
        except Exception:
            pass

    async def inlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __chat_id__: Optional[str] = None,
        __event_emitter__=None,
        __metadata__: Optional[dict] = None,
    ) -> dict:
        question = _last_user_question(body, __metadata__)[:MAX_QUESTION_CHARS]
        if len(question.strip()) < max(1, int(self.valves.MIN_QUESTION_CHARS or 1)):
            return body

        ask_url = (self.valves.ASK_URL or "").strip()
        token = (self.valves.BOT_TOKEN or "").strip()
        if not ask_url or not token:
            # 配置缺失不应让 MS Assistent 整体不可用：保持原模型流程
            return body

        verify = bool(self.valves.VERIFY_TLS)
        ca_pem = (self.valves.CA_PEM or "").strip()
        if verify and ca_pem:
            try:
                verify = ssl.create_default_context(cadata=ca_pem)
            except Exception:
                return body

        uid, who = _identity(__user__)
        chat_key = re.sub(r"[^A-Za-z0-9_.:@#-]", "_", str(__chat_id__ or "api"))[:48] or "api"
        payload = {
            "question": question,
            "clientId": f"owu:ms:{uid}:{chat_key}",
            "user": who,
        }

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
        except Exception:
            await self._emit(__event_emitter__, "运维助手暂不可用，继续由 MS Assistent 回答", True)
            return body

        if resp.status_code != 200:
            await self._emit(__event_emitter__, "运维助手暂不可用，继续由 MS Assistent 回答", True)
            return body
        try:
            data = resp.json()
        except ValueError:
            await self._emit(__event_emitter__, "运维助手返回异常，继续由 MS Assistent 回答", True)
            return body
        if not isinstance(data, dict) or data.get("ok") is not True:
            await self._emit(__event_emitter__, "运维助手返回异常，继续由 MS Assistent 回答", True)
            return body

        answer = str(data.get("answer") or "").strip()
        if data.get("answered") is True and answer:
            note = AUTHORITATIVE_NOTE_TEMPLATE.format(answer=answer)
            body["messages"] = _append_system_context(body.get("messages") or [], note)
            # bot 已给出权威答案：本轮不把工具定义交给外层模型，避免 DSML/工具循环/重复查
            body["tool_ids"] = []
            channel = str(data.get("channel") or "")
            tool = str(data.get("tool") or "")
            label = f"运维助手已返回（{channel}{('/' + tool) if tool else ''}）"
            await self._emit(__event_emitter__, label, True)
            return body

        # bot 没命中（知识库里没有/与运维无关）→ 保持原样，交给 MS Assistent 原有工具和知识
        await self._emit(__event_emitter__, "运维助手未命中，继续由 MS Assistent 回答", True)
        return body
