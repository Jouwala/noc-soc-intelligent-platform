# -*- coding: utf-8 -*-
"""实时告警 V2 页面（?page=alarmV2）的数据与人工处置接口。

GET  /api/alerts-v2          当前 realtime_alarm 全量快照 + alert_triage 回填状态
POST /api/alerts-v2/triage   批量 ACK / RESOLVED（人工处置，不回写上游）

与旧版 ?page=alarm 并存：旧页面与 /api/alarm-dashboard/* 契约完全不变。
人工处置按当前登录账号记账，未登录一律 401；所有 ID 与状态在服务层白名单校验，
不把前端输入拼成 SQL。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.database import get_raw_connection
from backend.services.alerts import alert_v2_service as svc
from backend.services.portal import portal_auth

logger = logging.getLogger("alerts_v2")

router = APIRouter(prefix="/api/alerts-v2", tags=["alerts-v2"])


class TriageBatchRequest(BaseModel):
    # 正常业务上限（500）与空列表/动作白名单由服务层校验，统一返回可读字符串错误；
    # 这里只留一个较高的结构上限，避免超大 JSON 拖垮进程（越界时由前端规范化数组 detail）。
    alert_ids: list[str] = Field(max_length=5000)
    action: str


def _actor(request: Request) -> str:
    user = portal_auth.current_user(request) or {}
    username = str(user.get("username") or "").strip()
    if not username:
        raise HTTPException(status_code=401, detail="未登录：请通过统一门户登录")
    return str(user.get("display_name") or user.get("name") or username).strip() or username


@router.get("")
def list_alerts():
    try:
        with get_raw_connection() as conn:
            return svc.list_alerts(conn)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[alerts-v2] 读取失败: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="实时告警 V2 数据暂不可用") from exc


@router.post("/triage")
def triage_alerts(payload: TriageBatchRequest, request: Request):
    actor = _actor(request)
    try:
        with get_raw_connection() as conn:
            return svc.apply_triage(conn, payload.alert_ids, payload.action, actor)
    except svc.AlertTriageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("[alerts-v2] 处置失败: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="告警处置保存失败，请重试") from exc
