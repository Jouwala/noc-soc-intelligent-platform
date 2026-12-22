# -*- coding: utf-8 -*-
"""实时告警 V2：字段映射与人工处置状态回归（纯本地 SQLite，不连生产库）。"""

import sqlite3
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.routers import alerts_v2
from backend.services.alerts import alert_v2_service as svc


def _conn():
    # TestClient 在独立线程里执行路由，与 get_raw_connection(check_same_thread=False) 对齐。
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE realtime_alarm (
            id INTEGER, aid TEXT, alarmkey TEXT, alarmcode INTEGER,
            alarm_title TEXT, codename TEXT, alarmtypename TEXT,
            perceivedseverity INTEGER, perceivedseverityname TEXT,
            clearstate INTEGER, clearstatename TEXT, ackstate INTEGER,
            ackstatename TEXT, alarmraisedtime INTEGER, servertime INTEGER,
            durationname TEXT, site_id TEXT, site_name TEXT, region TEXT,
            networktype TEXT, type TEXT, restypename TEXT, object_name TEXT,
            cell_name TEXT, vendor TEXT, transmission_type TEXT, tt_id TEXT,
            assigned_status TEXT, assigned_user TEXT, acktime INTEGER,
            additionaltext TEXT, match_count REAL, rootcount INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE alert_triage (
            alert_id TEXT PRIMARY KEY, status TEXT NOT NULL,
            updated_by TEXT NOT NULL, updated_at INTEGER NOT NULL
        )
        """
    )
    rows = [
        (2001, "a1", "key-1", 9990, "3G site down", "3G SITE DOWN", "Communication Alarm",
         1, "Critical", 0, "Uncleared", 2, "Unack", 1797945703000, 1797945728570,
         "30 s", "4159", "Buchanan Street", "Montserrado", "RAN", "4159-3G",
         "ZTE_RAN_NODEB", "4159", "4159-A3", "ZTE", "MW", None, "4", None, 0,
         "Alarm Object:CELL;", 1.0, None),
        (2002, "a2", "key-2", 9910, "2G site down", "2G SITE DOWN", "Communication Alarm",
         3, "Minor", 0, "Uncleared", 2, "Unack", 1797945600000, 1797945601000,
         "10min 2s", "4550", "Qcell R.I.A", "Margibi", "RAN", "4550-2G",
         "ZTE_RAN_ENODEB", "4550", None, "ZTE", "Star link", "TT202612220001", "1",
         "assign_rule", 0, "PSD caused by: 3G", 1.0, 2),
    ]
    conn.executemany(
        "INSERT INTO realtime_alarm VALUES (" + ",".join("?" for _ in rows[0]) + ")",
        rows,
    )
    conn.commit()
    return conn


@pytest.mark.parametrize(
    "raw,expected",
    [(1, "CRITICAL"), (2, "HIGH"), (3, "MEDIUM"), (4, "MEDIUM"), (5, "LOW"), (None, "LOW")],
)
def test_severity_mapping_keeps_four_console_levels(raw, expected):
    item = svc.map_alert({"id": "x", "perceivedseverity": raw})
    assert item["severity"] == expected


@pytest.mark.parametrize(
    "raw_name,raw_num,expected",
    [
        ("Critical", None, "CRITICAL"),
        ("Major", None, "HIGH"),
        ("Minor", 4, "MEDIUM"),
        ("Warning", None, "MEDIUM"),
        ("Event", None, "LOW"),
        (None, 2, "HIGH"),
        ("unknown", None, "LOW"),
    ],
)
def test_severity_uses_name_first_then_numeric_fallback(raw_name, raw_num, expected):
    item = svc.map_alert({
        "id": "x", "perceivedseverity": raw_num, "perceivedseverityname": raw_name,
    })
    assert item["severity"] == expected
    assert item["severity_source"] == (raw_name or (f"P{raw_num}" if raw_num else None))


def test_list_maps_domain_fields_and_triage_defaults():
    result = svc.list_alerts(_conn())
    assert result["counts"] == {"total": 2, "firing": 2, "acked": 0, "resolved": 0, "critical": 1}
    newest, older = result["items"]
    assert newest["id"] == "2001"
    assert newest["raised_at"] == "2026-12-22T13:21:43.000Z"
    assert newest["severity"] == "CRITICAL"
    assert newest["severity_source"] == "Critical"
    assert newest["tech"] == "3G"
    assert newest["site_name"] == "Buchanan Street"
    assert newest["rule_name"] == "3G site down"
    assert newest["metrics"]["alarm_code"] == 9990
    assert newest["raw"]["ackstatename"] == "Unack"
    assert newest["status"] == "FIRING"
    assert older["severity"] == "MEDIUM"
    assert older["severity_source"] == "Minor"
    assert older["tt_id"] == "TT202612220001"


def test_bulk_ack_then_resolve_is_persisted_and_counted():
    conn = _conn()
    ack = svc.apply_triage(conn, ["2001", "2002", "2001"], "ACKED", "operator")
    conn.commit()
    assert ack["updated"] == 2
    assert ack["alert_ids"] == ["2001", "2002"]
    assert ack["status"] == "ACKED"

    mid = svc.list_alerts(conn)
    assert mid["counts"]["firing"] == 0
    assert mid["counts"]["acked"] == 2
    assert all(item["triage_updated_by"] == "operator" for item in mid["items"])

    resolved = svc.apply_triage(conn, ["2001"], "RESOLVED", "operator")
    conn.commit()
    assert resolved["status"] == "RESOLVED"
    final = svc.list_alerts(conn)
    assert final["counts"]["critical"] == 0
    assert final["counts"]["acked"] == 1
    assert final["counts"]["resolved"] == 1


def test_resolved_cannot_regress_to_acked():
    conn = _conn()
    svc.apply_triage(conn, ["2001"], "RESOLVED", "operator")
    conn.commit()
    with pytest.raises(svc.AlertTriageError) as exc:
        svc.apply_triage(conn, ["2002", "2001"], "ACKED", "operator")
    assert exc.value.status_code == 409
    # 同批的另一条也不能被部分写入
    conn.rollback()
    assert svc.list_alerts(conn)["items"][0]["status"] == "RESOLVED"
    assert svc.list_alerts(conn)["items"][1]["status"] == "FIRING"


def test_missing_alert_rejects_whole_batch():
    conn = _conn()
    with pytest.raises(svc.AlertTriageError) as exc:
        svc.apply_triage(conn, ["2001", "gone"], "ACKED", "operator")
    assert exc.value.status_code == 404
    conn.rollback()
    assert svc.list_alerts(conn)["counts"]["acked"] == 0


def test_more_than_500_ids_has_readable_422_detail():
    conn = _conn()
    with pytest.raises(svc.AlertTriageError) as exc:
        svc.apply_triage(conn, [f"id-{i}" for i in range(501)], "ACKED", "operator")
    assert exc.value.status_code == 422
    assert exc.value.detail == "一次最多处置 500 条告警"


def test_atomic_conditional_upsert_blocks_resolved_to_acked():
    """已 RESOLVED 的行走同一条 upsert 的 WHERE 拒绝回退，而不是靠先查后写。"""
    conn = _conn()
    svc.apply_triage(conn, ["2001"], "RESOLVED", "first")
    conn.commit()
    with pytest.raises(svc.AlertTriageError) as exc:
        svc.apply_triage(conn, ["2001"], "ACKED", "second")
    assert exc.value.status_code == 409
    conn.rollback()
    assert svc.list_alerts(conn)["items"][0]["status"] == "RESOLVED"


def test_router_requires_login_and_passes_actor(monkeypatch):
    conn = _conn()

    @contextmanager
    def fake_conn():
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    monkeypatch.setattr(alerts_v2, "get_raw_connection", fake_conn)
    monkeypatch.setattr(alerts_v2.portal_auth, "current_user", lambda request: None)
    with pytest.raises(HTTPException) as exc:
        alerts_v2.triage_alerts(
            alerts_v2.TriageBatchRequest(alert_ids=["2001"], action="ACKED"), object()
        )
    assert exc.value.status_code == 401

    monkeypatch.setattr(
        alerts_v2.portal_auth,
        "current_user",
        lambda request: {"username": "ops1", "display_name": "Ops One"},
    )
    result = alerts_v2.triage_alerts(
        alerts_v2.TriageBatchRequest(alert_ids=["2001"], action="ACKED"), object()
    )
    assert result["updated"] == 1
    assert result["updated_by"] == "Ops One"
    assert svc.list_alerts(conn)["items"][0]["status"] == "ACKED"


def test_router_surfaces_conflict_status(monkeypatch):
    conn = _conn()

    @contextmanager
    def fake_conn():
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    monkeypatch.setattr(alerts_v2, "get_raw_connection", fake_conn)
    monkeypatch.setattr(alerts_v2.portal_auth, "current_user", lambda request: {"username": "ops1"})
    alerts_v2.triage_alerts(
        alerts_v2.TriageBatchRequest(alert_ids=["2001"], action="RESOLVED"), object()
    )
    with pytest.raises(HTTPException) as exc:
        alerts_v2.triage_alerts(
            alerts_v2.TriageBatchRequest(alert_ids=["2001"], action="ACKED"), object()
        )
    assert exc.value.status_code == 409


def test_http_router_list_then_bulk_triage(monkeypatch):
    conn = _conn()

    @contextmanager
    def fake_conn():
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    app = FastAPI()
    app.include_router(alerts_v2.router)
    monkeypatch.setattr(alerts_v2, "get_raw_connection", fake_conn)
    monkeypatch.setattr(
        alerts_v2.portal_auth, "current_user",
        lambda request: {"username": "ops1", "display_name": "Ops One"},
    )
    client = TestClient(app)
    listed = client.get("/api/alerts-v2")
    assert listed.status_code == 200
    assert listed.json()["counts"]["firing"] == 2

    triaged = client.post(
        "/api/alerts-v2/triage",
        json={"alert_ids": ["2001", "2002"], "action": "ACKED"},
    )
    assert triaged.status_code == 200
    assert triaged.json()["updated"] == 2
    assert triaged.json()["updated_by"] == "Ops One"
    assert client.get("/api/alerts-v2").json()["counts"]["acked"] == 2

    bad = client.post("/api/alerts-v2/triage", json={"alert_ids": [], "action": "ACKED"})
    assert bad.status_code == 422
    assert isinstance(bad.json()["detail"], str)
    too_many = client.post(
        "/api/alerts-v2/triage",
        json={"alert_ids": [f"id-{i}" for i in range(501)], "action": "ACKED"},
    )
    assert too_many.status_code == 422
    assert too_many.json()["detail"] == "一次最多处置 500 条告警"
