# -*- coding: utf-8 -*-
"""权限矩阵 A-01（Issue #558）：凭据 / 任务排期启停 / 远端主机 / 收件人接口补 require_protected。

背景（2026-12-30 权限矩阵审计，docs/workspace/2027-plan/permission-matrix-and-audit-v0.1.md）：
下列路由此前只受 main.py 的会话中间件保护（判「有无会话」），任何已登录会话（含 viewer）
都能调用 —— P0 缺口：

- routers/credentials.py      全部 5 条（列表 / 更新 / reveal 明文 / 连接测试 / 清熔断）
- routers/tasks.py            /schedule、/toggle（run/stop/config 等原本就有）
- routers/settings.py         PUT /remote-host、POST /test-connection
- routers/email_recipients.py PUT ""、POST /reset

本文件锁定三层性质（对应验收标准「未登录 401、viewer 403、admin/local/token 可用」）：

1. **接线**（AST 静态解析，零运行时依赖）：四个 router 文件的路由装饰器必须显式挂
   `dependencies=[Depends(require_protected)]`（显式豁免清单见
   `_EXEMPT_SESSION_READS`）—— 新人加路由漏挂会被这里拦下；
2. **远程未登录 401**：会话中间件先拒（修复前后一致的底线）；
3. **特权判据**（backend/security.py::is_privileged）：viewer 会话 403（缺口本体）；
   admin 会话 / 本机回环直连放行，落到路由自身的业务校验（400/200，证明不是被
   401/403 挡住的）；正确 X-API-Token 用最小应用单独验证满足该依赖（远程仅带
   token 无会话仍被会话中间件 401，token 不改变会话判定）。

纯离线：不连上游、不写真实配置；remote-host 的写路径与探针 monkeypatch 掉。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.main import app  # noqa: E402
import backend.security as sec  # noqa: E402
from backend.services.portal import portal_auth  # noqa: E402

# 远程客户端身份：非回环 IP，会话中间件与 require_protected 都按远程处理。
# 用 RFC 5737 文档地址，不写现场内网地址。
REMOTE = ("203.0.113.77", 5000)
# 本机直连：回环 + 无转发头（与调度脚本 / 看门狗 / TestClient 约定同身份）
LOCAL = ("127.0.0.1", 5001)

ROUTER_FILES = [
    "backend/routers/credentials.py",
    "backend/routers/tasks.py",
    "backend/routers/settings.py",
    "backend/routers/email_recipients.py",
]

# ---------------------------------------------------------------------------
# 1. 接线守卫：四个 router 的路由必须显式挂 require_protected（豁免逐条登记）
# ---------------------------------------------------------------------------
# 会话级只读端点（中间件已要求登录，无写副作用、不泄露凭据，无须再次判特权）。
# 每条豁免必须写明理由；新增豁免先在这里登记，不要静默漏挂。
_EXEMPT_SESSION_READS = {
    ("backend/routers/tasks.py", "/api/eflow/status"): "同步状态只读，任务页轮询依赖",
    ("backend/routers/tasks.py", "/api/tasks"): "任务清单只读，主页首屏依赖",
    ("backend/routers/tasks.py", "/api/tasks/running"): "运行状态只读，高频轮询（15s 级）",
    ("backend/routers/tasks.py", "/api/tasks/history"): "执行历史只读",
    ("backend/routers/tasks.py", "/api/tasks/failures"): "失败聚类只读",
    ("backend/routers/tasks.py", "/api/tasks/{task_id}"): "任务详情只读",
    ("backend/routers/tasks.py", "/api/tasks/{task_id}/status"): "运行中布尔值只读",
    ("backend/routers/tasks.py", "/api/tasks/{task_id}/stats"): "健康度统计只读",
    ("backend/routers/tasks.py", "/api/tasks/{task_id}/history"): "单任务历史只读",
    ("backend/routers/tasks.py", "/api/tasks/{task_id}/config"): "单任务配置读取（cron/开关，无凭据）",
    ("backend/routers/settings.py", "/remote-host"): "当前生效主机名只读，无凭据",
}


def _decorator_has_require_protected(node: ast.AST) -> bool:
    """装饰器里是否出现 require_protected（dependencies=[Depends(require_protected)]）。"""
    for dec in getattr(node, "decorator_list", []):
        try:
            src = ast.unparse(dec)
        except Exception:  # pragma: no cover - 语法极端形态兜底
            continue
        if "require_protected" in src:
            return True
    return False


def _route_path_of(dec: ast.expr) -> str | None:
    """取路由装饰器的路径字面量（router.get("/api/...") 的第一个常量参数）。"""
    func = getattr(dec, "func", None)
    if not isinstance(func, ast.Attribute) or func.attr not in {"get", "post", "put", "delete", "patch"}:
        return None
    args = getattr(dec, "args", [])
    if args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
        return args[0].value
    return None


@pytest.mark.parametrize("rel_path", ROUTER_FILES)
def test_every_route_depends_on_require_protected(rel_path: str):
    """路由装饰器必须挂 require_protected，或在 _EXEMPT_SESSION_READS 显式登记豁免。"""
    path = PROJECT_ROOT / rel_path
    assert path.exists(), f"被守卫的 router 文件不存在: {rel_path}"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    unprotected: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            route_path = _route_path_of(dec)
            if route_path is None:
                continue
            if (rel_path, route_path) in _EXEMPT_SESSION_READS:
                continue
            if not _decorator_has_require_protected(node):
                line = getattr(node, "lineno", "?")
                unprotected.append(f"{rel_path}:{line} {route_path} ({node.name})")
    assert not unprotected, (
        "以下路由未挂 require_protected 也未登记豁免（权限矩阵 A-01 回归线）:\n"
        + "\n".join(unprotected)
        + "\n若确属会话级只读端点，请在 _EXEMPT_SESSION_READS 登记并写明理由。"
    )


# ---------------------------------------------------------------------------
# 2/3. 行为测试
# ---------------------------------------------------------------------------
# 每类写端点取一条代表：请求体给非法值，让「放行后」落到业务校验而不是真写。
# 预期放行结果：凭据/收件人未知 key → 400；任务未知 id → 200+success:false。
_REPRESENTATIVE_WRITES = [
    ("put", "/api/credentials", {"key": "__no_such_group__"}, 400),
    ("post", "/api/tasks/__no_such_task__/toggle", {"enabled": False}, 200),
    ("post", "/api/tasks/__no_such_task__/schedule", {"cron": "0 8 * * *"}, 200),
    ("put", "/api/email-recipients", {"key": "__no_such_group__"}, 400),
    ("post", "/api/email-recipients/reset", {"key": "__no_such_group__"}, 400),
]
_REVEAL = ("get", "/api/credentials/__no_such_group__/reveal", None, 400)
_SENSITIVE_READS = [
    ("get", "/api/credentials", None),
    ("get", "/api/email-recipients", None),
]


@pytest.fixture()
def local_client():
    """本机直连身份（回环、无转发头）—— is_privileged 的「本机直连」路径。"""
    return TestClient(app, client=LOCAL)


@pytest.fixture()
def fake_session(monkeypatch):
    """同时替换 current_user 与 current_user_async（中间件用 async 版，2026-11-23 起）。"""
    state = {"user": None}

    def _user(_request):
        return state["user"]

    async def _user_async(_request):
        return state["user"]

    monkeypatch.setattr(portal_auth, "current_user", _user)
    monkeypatch.setattr(portal_auth, "current_user_async", _user_async)
    return state


def _viewer_headers() -> dict:
    """模拟浏览器经 nginx：回环 socket + 转发头 → 不算本机直连，只认会话。"""
    return {"X-Real-IP": "127.0.0.1", "X-Forwarded-For": "127.0.0.1"}


def test_remote_without_session_is_401():
    """远程未登录：会话中间件 401（修复前后一致的底线）。"""
    client = TestClient(app, client=REMOTE)
    for method, path, body, _ok in _REPRESENTATIVE_WRITES + [_REVEAL]:
        resp = client.request(method, path, json=body)
        assert resp.status_code == 401, (
            f"{method.upper()} {path} 远程未登录应 401，实际 {resp.status_code}"
        )
    for method, path, _ok in _SENSITIVE_READS:
        resp = client.request(method, path)
        assert resp.status_code == 401, (
            f"{method.upper()} {path} 远程未登录应 401，实际 {resp.status_code}"
        )


def test_viewer_session_is_403(local_client, fake_session):
    """已登录 viewer（浏览器经 nginx）：所有代表端点 403 —— 本次修复的缺口本体。

    修复前这些请求带着 viewer 会话一路改到库里；现在 require_protected 拒绝。
    """
    fake_session["user"] = {"username": "alice", "role": "viewer"}
    for method, path, body, _ok in _REPRESENTATIVE_WRITES + [_REVEAL]:
        resp = local_client.request(method, path, json=body, headers=_viewer_headers())
        assert resp.status_code == 403, (
            f"{method.upper()} {path} viewer 应 403，实际 {resp.status_code}"
        )
    for method, path, _ok in _SENSITIVE_READS:
        resp = local_client.request(method, path, headers=_viewer_headers())
        assert resp.status_code == 403, (
            f"{method.upper()} {path} viewer 应 403，实际 {resp.status_code}"
        )
    resp = local_client.put("/api/settings/remote-host", json={"host": "127.0.0.1"},
                            headers=_viewer_headers())
    assert resp.status_code == 403


def test_admin_session_passes_gate(local_client, fake_session, monkeypatch):
    """admin 会话过门禁：落到业务校验（400/200），不是被 401/403 挡住。

    admin 必须能在设置页操作（2026-12-08 的教训：只认本机/令牌时 admin 按钮全 403）。
    """
    fake_session["user"] = {"username": "admin", "role": "admin"}
    monkeypatch_rh(monkeypatch)
    for method, path, body, ok in _REPRESENTATIVE_WRITES:
        resp = local_client.request(method, path, json=body, headers=_viewer_headers())
        assert resp.status_code == ok, (
            f"{method.upper()} {path} admin 应过门禁落到 {ok}，实际 {resp.status_code}: "
            f"{resp.text[:120]}"
        )
    resp = local_client.get("/api/credentials/__no_such_group__/reveal",
                            headers=_viewer_headers())
    assert resp.status_code == 400
    resp = local_client.put("/api/settings/remote-host", json={"host": "127.0.0.1"},
                            headers=_viewer_headers())
    assert resp.status_code == 200
    # test-connection：探针 monkeypatch（避免真实 16 秒超时），admin 应 200
    import backend.routers.settings as settings_router
    monkeypatch.setattr(settings_router, "_probe_ftp", lambda h, p: {"reachable": False})
    monkeypatch.setattr(settings_router, "_probe_api", lambda h, p: {"reachable": False})
    resp = local_client.post("/api/settings/test-connection", json={"host": "203.0.113.1"},
                             headers=_viewer_headers())
    assert resp.status_code == 200


def monkeypatch_rh(monkeypatch):
    """remote-host 写路径换内存实现，避免测试碰生产 settings.json。"""
    # settings.py 以 `from ... import set_remote_host` 绑定了本地名字；
    # 必须替换 router 模块里的绑定，改 config 模块不会影响已导入的名字。
    import backend.routers.settings as settings_router
    monkeypatch.setattr(settings_router, "set_remote_host", lambda host: host)


def test_local_direct_passes_gate(local_client, monkeypatch):
    """本机回环直连（调度脚本 / 看门狗）：无需会话直接放行，落到业务校验。"""
    monkeypatch_rh(monkeypatch)
    resp = local_client.put("/api/credentials", json={"key": "__no_such_group__"})
    assert resp.status_code == 400
    resp = local_client.post("/api/tasks/__no_such_task__/toggle", json={"enabled": False})
    assert resp.status_code == 200
    resp = local_client.put("/api/email-recipients", json={"key": "__no_such_group__"})
    assert resp.status_code == 400


def test_api_token_satisfies_require_protected(monkeypatch):
    """正确 X-API-Token 满足 require_protected；错令牌/无令牌 403。

    注意：完整端点仍先经过 main.py 会话中间件，远程仅带 token 而无会话
    仍是 401（既有行为，token 不改变会话判定）。因此这里用只挂
    require_protected 的最小 FastAPI 应用验证依赖本身。
    """
    from fastapi import Depends, FastAPI

    monkeypatch.setattr(sec, "API_TOKEN", "test-token-558")
    probe = FastAPI()

    @probe.get("/probe", dependencies=[Depends(sec.require_protected)])
    def _probe():
        return {"ok": True}

    client = TestClient(probe, client=REMOTE)
    assert client.get("/probe", headers={"X-API-Token": "test-token-558"}).status_code == 200
    assert client.get("/probe", headers={"X-API-Token": "wrong"}).status_code == 403
    assert client.get("/probe").status_code == 403


def test_import_surface_unmoved():
    """守卫引用的安全 API 未被挪动（防止重构后本文件静默失真）。"""
    assert callable(sec.require_protected)
    assert callable(sec.is_privileged)
    assert callable(portal_auth.current_user)
