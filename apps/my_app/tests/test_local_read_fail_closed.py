# -*- coding: utf-8 -*-
"""本机权威读路径的 fail-closed 守卫（2027-01-01）。

锁死：看板/站点可用率/IP RAN 图表/avail_recon/邮件默认名单都不再回退
192.168.100.19 远端；本机读取失败或为空时显式报错/记录，而不是静默给旧数据。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_dashboard_query_never_falls_back_to_remote(monkeypatch):
    from backend.services import dashboard_service as ds

    def boom(*args, **kwargs):
        raise RuntimeError("本机 PG 不可用")

    monkeypatch.setattr(ds, "_query_pg_schema", boom)
    monkeypatch.setattr(ds, "MIRROR_ENABLED", False)
    with pytest.raises(RuntimeError, match="已禁用远端回退"):
        ds.query("SELECT 1", ds.PG_ALIAS_PREFIX + "native_db", 10)

    with pytest.raises(RuntimeError, match="不是本机可读数据源"):
        ds.query("SELECT 1", "db.sqlite3", 10)


def test_dashboard_empty_pg_result_is_returned_not_replaced_by_old_data(monkeypatch):
    from backend.services import dashboard_service as ds

    payload = {"success": True, "columns": ["x"], "rows": [],
               "count": 0, "truncated": False, "elapsed_ms": 1.0}
    monkeypatch.setattr(ds, "_query_pg_schema", lambda *a, **k: payload)
    monkeypatch.setattr(ds, "MIRROR_ENABLED", True)
    assert ds.query("SELECT 1", ds.PG_ALIAS_PREFIX + "native_db", 10) is payload


def test_pg_query_data_is_fail_closed(monkeypatch):
    from backend.services.db import pg_query

    monkeypatch.setattr(pg_query, "READ_ENABLED", False)
    with pytest.raises(RuntimeError, match="已禁用远端 .19 回退"):
        pg_query.query_data("SELECT 1", "db.sqlite3", 1)
    assert pg_query.primary_source_label() == "本机 PG 读通道不可用"

    monkeypatch.setattr(pg_query, "READ_ENABLED", True)
    monkeypatch.setattr("backend.database.DB_MODE", "pg")
    monkeypatch.setattr(
        pg_query, "query_pg",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("表不存在")))
    with pytest.raises(RuntimeError, match="已禁用远端回退"):
        pg_query.query_data("SELECT 1", "db.sqlite3", 1)


def test_site_availability_marks_error_instead_of_remote_fallback(monkeypatch):
    from backend.services.site import site_availability_service as svc

    monkeypatch.setattr(svc, "DB_MODE", "pg")
    svc._load_errors.clear()

    def boom(*args, **kwargs):
        raise RuntimeError("PG 故障")

    monkeypatch.setattr(svc, "_load_pg_tech", boom)
    assert svc._load_tech("G", "2026-12") == {}
    assert "tech:G" in svc._load_errors_snapshot()
    assert not hasattr(svc, "_load_remote_tech")

    monkeypatch.setattr(svc, "_load_pg_tech", lambda *a, **k: {})
    assert svc._load_tech("U", "2026-12") == {}
    assert "本机 PG 该月无数据" in svc._load_errors_snapshot()["tech:U"]


def test_ipran_chart_reads_local_only(monkeypatch):
    from backend.services.ipran import ipran_chart_service as svc

    assert not hasattr(svc, "_query_remote_api")
    assert not hasattr(svc, "_read_from_excel_fallback")
    monkeypatch.setattr(svc, "_read_from_sqlite", lambda *a, **k: None)
    assert svc.query_data("ME", "SmartGroup:3", "HQ_M6K_FW_bnctp_15mins") is None


def test_avail_recon_rejects_remote_source_and_master_fallback(monkeypatch):
    from backend.services.avail import avail_recon_sync as svc

    with pytest.raises(svc.AvailReconError, match="不支持的源库"):
        svc._q("olbr_ms_master_database.sqlite3", "SELECT 1")

    monkeypatch.setattr(svc, "_regions_from_local", lambda: {})
    with pytest.raises(svc.AvailReconError, match="已禁用远端回退"):
        svc._load_site_regions()


def test_email_remote_default_loaders_are_gone(monkeypatch):
    from backend.services.email import email_recipient_store as store

    assert not hasattr(store, "_read_remote_dir")
    assert not hasattr(store, "_read_unc_dir")
    for loader in (store._default_ms_sla, store._default_sp,
                   store._default_packet_loss, store._default_battery):
        assert loader() == ([], [])

    store.clear_cache()
    monkeypatch.setattr(store, "_read_db", lambda key: None)
    assert store.get_email_recipients("kpi_ms_contract") == (None, "")
