# -*- coding: utf-8 -*-
"""权限矩阵 A-02：其余写接口逐条分级后的接线与角色回归。

分级台账见 docs/workspace/2027-plan/permission-a02-write-endpoint-inventory-v0.1.md。
本文件锁定三条性质：

1. 本次补保护的 13 条写/动作路由必须显式挂 ``dependencies=[Depends(require_protected)]``；
2. 全量 router 的写方法中，只有台账登记为“普通业务/已有函数内判权”的 54 个函数可以
   不带 ``require_protected``；新增未分级写接口会被拦下，旧登记失效也会被拦下；
3. 远程未登录仍为 401，viewer 为 403，admin 会话过门禁后落到业务校验（不是被 401/403
   挡住）。纯离线：admin 用例只给会被业务校验拒绝的输入或替换会外呼的实现。
"""
from __future__ import annotations

import ast
import sys
from contextlib import contextmanager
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
from backend.routers import (  # noqa: E402
    analysis as analysis_router,
    mw_links as mw_links_router,
    native_boards as native_boards_router,
    realtime_proxy as realtime_proxy_router,
    ume_in_kpi as ume_in_kpi_router,
)
from backend.services import ai_model_config  # noqa: E402
from backend.services.portal import portal_auth  # noqa: E402

REMOTE = ("203.0.113.77", 5000)
LOCAL = ("127.0.0.1", 5001)

# 本次 A-02 补保护的 13 条路由（文件、函数、方法、完整路径）。
NEWLY_PROTECTED = {
    ("ai_model_settings.py", "compare_models", "post", "/api/ai-model-settings/compare"),
    ("analysis.py", "delete_analysis", "delete", "/api/analysis/{analysis_id}"),
    ("eflow_qa.py", "wo_close_submit", "post", "/api/eflow-qa/wo-close/submit"),
    ("incident_overview.py", "assistant_call", "post", "/api/incident-overview/assistant/call"),
    ("incident_overview.py", "assistant_sms", "post", "/api/incident-overview/assistant/sms"),
    ("mw_links.py", "import_kml", "post", "/api/mw-links/import"),
    ("mw_links.py", "rebuild", "post", "/api/mw-links/rebuild"),
    ("realtime_proxy.py", "start_proxy", "post", "/api/realtime-proxy/start"),
    ("realtime_proxy.py", "stop_proxy", "post", "/api/realtime-proxy/stop"),
    ("tables.py", "import_excel_to_table", "post", "/api/tables/import"),
    ("tt_exclude.py", "import_exclude_list", "post", "/api/tables/import-exclude"),
    ("ume_in_kpi.py", "sync", "post", "/api/ume-in/sync"),
    ("native_boards.py", "cache_prewarm", "post", "/api/native-boards/_cache/prewarm"),
}

# 54 个仍不显式挂 require_protected 的写函数：均在 A-02 台账中逐条登记理由。
# 新增写路由若不属于这里，测试会失败，必须先分级并更新台账。
CLASSIFIED_UNPROTECTED_WRITES = {
    ("alerts_v2.py", "triage_alerts"),
    ("analysis.py", "create_analysis"),
    ("ap.py", "ap_create"),
    ("ap.py", "ap_edit"),
    ("ap.py", "ap_dispatch"),
    ("ap.py", "ap_accept"),
    ("ap.py", "ap_start"),
    ("ap.py", "ap_progress"),
    ("ap.py", "ap_submit"),
    ("ap.py", "ap_approve"),
    ("ap.py", "ap_reject"),
    ("ap.py", "ap_cancel"),
    ("ap.py", "ap_upload"),
    ("data_agent.py", "ask"),
    ("data_agent.py", "attribute"),
    ("eflow_flow.py", "flow_simulate"),
    ("eflow_qa.py", "tt_batch_check"),
    ("eflow_qa.py", "tt_postmortem_export_md"),
    ("eflow_qa.py", "wo_close_check"),
    ("feedback.py", "create_feedback"),
    ("feedback.py", "update_feedback"),
    ("feedback.py", "delete_feedback"),
    ("gis.py", "post_realtime_rca_narrative"),
    ("incident_overview.py", "ai_analyze"),
    ("incident_overview.py", "ai_provider"),
    ("ip_trace.py", "trace"),
    ("ip_trace.py", "stop"),
    ("ip_trace.py", "analyze"),
    ("ipt_power.py", "refresh_site"),
    ("network_topology.py", "network_topology_update_layout"),
    ("network_topology.py", "network_topology_update_mappings"),
    ("network_topology.py", "network_topology_create_node"),
    ("network_topology.py", "network_topology_delete_node"),
    ("network_topology.py", "network_topology_create_link"),
    ("network_topology.py", "network_topology_delete_link"),
    ("network_topology.py", "network_topology_swap_direction"),
    ("network_topology.py", "network_topology_set_bend"),
    ("network_topology.py", "network_topology_add_alias"),
    ("phone_query_acl.py", "update_phone_query_acl"),
    ("portal_qa.py", "qa_ask"),
    ("portal_qa.py", "qa_clear"),
    ("portals.py", "login_portal"),
    ("portals.py", "create_client_login_ticket"),
    ("portals.py", "consume_client_login_ticket"),
    ("portals.py", "close_portal"),
    ("site_kpi_rt.py", "query"),
    ("site_kpi_rt.py", "cache_clear"),
    ("tables.py", "save_view_template"),
    ("tables.py", "delete_view_template"),
    ("ume_in_screen.py", "refresh"),
    ("vmax_diagnosis_override.py", "submit_override"),
    ("vmax_diagnosis_override.py", "revoke_override"),
    ("vmax_xdr_records.py", "save_record"),
    ("vmax_xdr_records.py", "delete_saved"),
}

_WRITE_METHODS = {"post", "put", "delete", "patch"}


def _route_method_and_path(dec: ast.expr) -> tuple[str, str] | None:
    func = getattr(dec, "func", None)
    if not isinstance(func, ast.Attribute) or func.attr not in _WRITE_METHODS:
        return None
    args = getattr(dec, "args", [])
    if not args or not isinstance(args[0], ast.Constant) or not isinstance(args[0].value, str):
        return None
    return func.attr, args[0].value


def _iter_write_routes():
    routers_dir = PROJECT_ROOT / "backend" / "routers"
    for path in sorted(routers_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        prefix = ""
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if not (isinstance(target, ast.Name) and target.id == "router"):
                    continue
                if isinstance(node.value, ast.Call):
                    for kw in node.value.keywords:
                        if kw.arg == "prefix" and isinstance(kw.value, ast.Constant):
                            prefix = str(kw.value.value or "")
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                hit = _route_method_and_path(dec)
                if not hit:
                    continue
                method, suffix = hit
                protected = "require_protected" in ast.unparse(dec)
                yield path.name, node, method, prefix + suffix, protected


def test_newly_protected_routes_are_wired():
    """13 条新增保护必须显式出现在路由装饰器（不是只在函数体里）。"""
    found = set()
    for filename, node, method, path, protected in _iter_write_routes():
        key = (filename, node.name, method, path)
        if key in NEWLY_PROTECTED:
            assert protected, f"路由缺少 require_protected：{filename}:{node.lineno} {method.upper()} {path}"
            found.add(key)
    assert found == NEWLY_PROTECTED, f"以下已登记路由未找到：{NEWLY_PROTECTED - found}"


def test_unprotected_writes_are_fully_classified():
    """写接口的未保护集合必须与台账登记的 54 个函数完全相等。"""
    observed = {
        (filename, node.name)
        for filename, node, _method, _path, protected in _iter_write_routes()
        if not protected and not any(
            default is not None and "require_protected" in ast.unparse(default)
            for default in list(node.args.defaults) + list(node.args.kw_defaults)
        )
    }
    new = observed - CLASSIFIED_UNPROTECTED_WRITES
    stale = CLASSIFIED_UNPROTECTED_WRITES - observed
    assert not new, f"发现未分级的新写接口：{sorted(new)}"
    assert not stale, f"台账登记已失效（请更新台账与测试）：{sorted(stale)}"


_ENDPOINTS = [
    ("post", "/api/ai-model-settings/compare", {"json": {"prompt": "ping"}}),
    ("delete", "/api/analysis/1", {}),
    ("post", "/api/eflow-qa/wo-close/submit", {"json": {}}),
    ("post", "/api/incident-overview/assistant/call", {"json": {}}),
    ("post", "/api/incident-overview/assistant/sms", {"json": {}}),
    ("post", "/api/mw-links/import", {"files": {"file": ("probe.txt", b"x", "text/plain")}}),
    ("post", "/api/mw-links/rebuild", {}),
    ("post", "/api/realtime-proxy/start", {}),
    ("post", "/api/realtime-proxy/stop", {}),
    ("post", "/api/tables/import", {
        "data": {"table_name": "a02_probe", "sheet": ""},
        "files": {"file": ("probe.txt", b"x", "text/plain")},
    }),
    ("post", "/api/tables/import-exclude", {"files": {"file": ("probe.txt", b"x", "text/plain")}}),
    ("post", "/api/ume-in/sync", {}),
    ("post", "/api/native-boards/_cache/prewarm", {}),
]


@pytest.fixture()
def local_client():
    return TestClient(app, client=LOCAL)


@pytest.fixture()
def fake_session(monkeypatch):
    state = {"user": None}

    def _user(_request):
        return state["user"]

    async def _user_async(_request):
        return state["user"]

    monkeypatch.setattr(portal_auth, "current_user", _user)
    monkeypatch.setattr(portal_auth, "current_user_async", _user_async)
    return state


def _viewer_headers() -> dict:
    return {"X-Real-IP": "127.0.0.1", "X-Forwarded-For": "127.0.0.1"}


def test_remote_without_session_is_401():
    client = TestClient(app, client=REMOTE)
    for method, path, kwargs in _ENDPOINTS:
        resp = client.request(method, path, **kwargs)
        assert resp.status_code == 401, f"{method.upper()} {path} 应 401，实际 {resp.status_code}"


def test_viewer_is_403(local_client, fake_session):
    fake_session["user"] = {"username": "a02-viewer", "role": "viewer"}
    for method, path, kwargs in _ENDPOINTS:
        resp = local_client.request(method, path, headers=_viewer_headers(), **kwargs)
        assert resp.status_code == 403, f"{method.upper()} {path} viewer 应 403，实际 {resp.status_code}"


class _EmptyCursor:
    rowcount = 0


class _FakeConnection:
    def execute(self, *_args, **_kwargs):
        return _EmptyCursor()

    def commit(self):
        pass

    def close(self):
        pass


@contextmanager
def _fake_analysis_connection(*_args, **_kwargs):
    yield _FakeConnection()


def test_admin_passes_gate_and_reaches_business_validation(local_client, fake_session, monkeypatch):
    fake_session["user"] = {"username": "a02-admin", "role": "admin"}
    # 会外呼/写盘的实现全部替换；未替换的只给会被业务校验拒绝的输入。
    monkeypatch.setattr(ai_model_config, "compare_models", lambda **_kwargs: [])
    monkeypatch.setattr(analysis_router, "get_raw_connection", _fake_analysis_connection)
    monkeypatch.setattr(mw_links_router.store, "table_status", lambda: {"exists": True, "rows": 1})
    monkeypatch.setattr(mw_links_router.store, "export_geojson_files",
                        lambda: {"features": 0, "written": []})
    monkeypatch.setattr(realtime_proxy_router.ctl, "ensure_all", lambda: [])
    monkeypatch.setattr(realtime_proxy_router.ctl, "kill_all", lambda: [])
    monkeypatch.setattr(ume_in_kpi_router.svc, "run_ume_in_kpi_sync", lambda **_kwargs: {"ok": True})
    monkeypatch.setattr(native_boards_router.svc, "prewarm", lambda: {"ok": True})

    expected = {
        ("post", "/api/ai-model-settings/compare"): 200,
        ("delete", "/api/analysis/1"): 404,
        ("post", "/api/eflow-qa/wo-close/submit"): 400,
        ("post", "/api/incident-overview/assistant/call"): 200,
        ("post", "/api/incident-overview/assistant/sms"): 200,
        ("post", "/api/mw-links/import"): 400,
        ("post", "/api/mw-links/rebuild"): 200,
        ("post", "/api/realtime-proxy/start"): 200,
        ("post", "/api/realtime-proxy/stop"): 200,
        ("post", "/api/tables/import"): 400,
        ("post", "/api/tables/import-exclude"): 400,
        ("post", "/api/ume-in/sync"): 200,
        ("post", "/api/native-boards/_cache/prewarm"): 200,
    }
    for method, path, kwargs in _ENDPOINTS:
        resp = local_client.request(method, path, headers=_viewer_headers(), **kwargs)
        assert resp.status_code == expected[(method, path)], (
            f"{method.upper()} {path} admin 应过门禁并落到 {expected[(method, path)]}，"
            f"实际 {resp.status_code}: {resp.text[:200]}"
        )
