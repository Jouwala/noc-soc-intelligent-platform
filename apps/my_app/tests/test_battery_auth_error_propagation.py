# -*- coding: utf-8 -*-
"""Battery 鉴权失败必须透出上游根因，不能被通用「会话已失效」覆盖（2026-12-22）。"""
import pytest

from backend.services import auto_retry
from backend.services.battary_kpi_fetch import battery_kpi_service as bat


class _FakeAuthManager:
    @staticmethod
    def get_auth(*args, **kwargs):
        raise RuntimeError(
            "[AUTH] 登录最终失败 (192.168.170.2:443): 登录失败 - 未获取到 "
            "Z-AUTH-CODE cookie (HTTP 200 OK, 服务端原因: User password has expired (code=3))"
        )


class _FakeFetcher:
    @staticmethod
    def login_rsa(_credentials):
        return None

    @staticmethod
    def load_auth_info_fallback():
        return {"cookie": "old-cookie", "forgery_token": "old-token",
                "host": "192.168.170.2", "port": 443}


def test_acquire_auth_keeps_shared_auth_root_cause(monkeypatch):
    monkeypatch.setattr(bat, "_import_auth_manager", lambda: _FakeAuthManager)
    monkeypatch.setattr(bat, "probe_battery_session", lambda *a, **k: False)

    with pytest.raises(RuntimeError) as ei:
        bat._acquire_auth(_FakeFetcher(), {
            "host": "192.168.170.2", "port": 443,
            "username": "u", "password": "p",
        })

    msg = str(ei.value)
    assert "User password has expired (code=3)" in msg
    assert "Battery UME 鉴权失败" in msg
    assert "各层失败原因" in msg
    # 这条根因必须能被 auto_retry 的永久错误判定命中，避免到期后继续撞锁。
    assert any(k in msg for k in auto_retry.NON_RETRYABLE_KEYS)
