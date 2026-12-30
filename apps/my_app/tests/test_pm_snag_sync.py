# -*- coding: utf-8 -*-
"""Site PM Snag 本地同步、增量水位、全量导出与附件读取的离线测试。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base
from backend.models.pm_snag import PmSiteSnag, PmSiteSnagSyncState
from backend.services.pm import pm_snag_normalize as norm
from backend.services.pm import pm_snag_service as svc
from backend.services.pm import pm_snag_sync as sync


def _ms(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
               .replace(tzinfo=timezone.utc).timestamp() * 1000)


CREATED_MS = _ms("2026-12-10 08:00:00")
MOD_1 = _ms("2026-12-10 09:00:00")
MOD_2 = _ms("2026-12-10 09:10:00")
NOW_MS = _ms("2026-12-10 10:00:00")


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine, tables=[PmSiteSnag.__table__, PmSiteSnagSyncState.__table__],
    )
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _raw(wo_id: int, *, modified: int = MOD_1, status: str = "WaitProcess",
         parent: str = "PMT202606230162", remark: str = "cabinet fan is not working") -> dict:
    return {
        "woId": wo_id, "woNum": f"PL{wo_id}", "parentWoNum": parent,
        "status": status, "completionStatus": "No", "assetId": "4295",
        "assetName": "Gbarnga City", "createTime": CREATED_MS,
        "plannedStartTime": CREATED_MS, "lastModifiedTime": modified,
        "remark": remark, "contentId": "G.108", "contentName": "Cabinet Fans working",
    }


def _detail_raw(wo_id: int, *, remark: str = "cabinet fan is not working",
                operator: str = "FE_FE_118", status: str = "WaitProcess",
                modified: int = MOD_1) -> dict:
    return {
        "flowEntity": {
            "woId": wo_id, "woNum": f"PL{wo_id}", "parentWoNum": "PMT202606230162",
            "status": status, "completionStatus": "No", "createTime": CREATED_MS,
            "plannedStartTime": CREATED_MS, "lastModifiedTime": modified,
            "candidateOperatorRealName": "P:FE_FE_118", "handlingResult": "",
        },
        "assetEntity": {"assetId": "4295", "siteId": "4295", "assetName": "Gbarnga City"},
        "opEntities": [{"opName": "Process", "operator": operator, "remark": "Checked"}],
        "relationEntities": [{
            "id": 1, "contentId": "G.108", "contentName": "Cabinet Fans working",
            "remark": remark, "severity": "Major", "result": "2",
        }],
        "attachmentEntities": [{
            "id": "d3114833-8cb8-4b90-a0a1-1e1e6d7c85f7", "type": "before",
            "name": "photo.jpg", "ftpPath": "/attachment/admin/photo.jpg", "fileSize": 12,
        }],
    }


def _detail(wo_id: int, *, remark: str = "cabinet fan is not working",
            operator: str = "FE_FE_118", status: str = "WaitProcess",
            modified: int = MOD_1) -> dict:
    return norm._sanitize_detail(_detail_raw(
        wo_id, remark=remark, operator=operator, status=status, modified=modified,
    ))


def _index():
    return {"4295": {("gbarnga city", "Bong", "REGULAR")}}


def test_fetch_list_window_reads_short_pages_and_flags_explicit_cap(monkeypatch):
    source = [{"woId": str(i), "parentWoNum": f"PMT{i}"} for i in range(1200)]
    starts = []

    def fake_post(path, payload):
        starts.append(payload["start"])
        start, length = payload["start"], payload["length"]
        return {"result": source[start:start + length], "total": 10}

    monkeypatch.setattr(svc, "_post_json", fake_post)
    rows, _reported, truncated = sync._fetch_list_window(
        None, None, order="lastModifiedTime desc", max_rows=5000,
    )
    assert len(rows) == 1200 and starts == [0, 500, 1000]
    assert truncated is False

    starts.clear()
    capped, total, truncated = sync._fetch_list_window(
        None, None, order="lastModifiedTime desc", max_rows=1000,
    )
    assert len(capped) == 1000 and total == 10 and truncated is True
    assert starts == [0, 500]


def test_full_sync_stores_only_pmt_rows_merges_items_and_deletes_missing(monkeypatch, session):
    raw_rows = [
        _raw(1), _raw(2, modified=MOD_2, remark="second"), _raw(9, parent="OTHER"),
    ]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (raw_rows, 3, False))
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(
        int(wo_id), remark={1: "cabinet fan is not working", 2: "second"}.get(int(wo_id), ""),
    ))

    result = sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    assert result["rows"] == 2 and result["changed"] == 2 and result["failed_details"] == 0
    assert session.query(PmSiteSnag).count() == 2
    saved = session.get(PmSiteSnag, 2)
    assert saved.county == "Bong" and saved.snag_description == "G.108 · Cabinet Fans working: Second."
    assert saved.check_item == "Cabinet Fans working"
    assert saved.result == "Fail (2)"
    attachments = json.loads(saved.attachments_json)
    assert attachments[0]["_ftp_path"] == "/attachment/admin/photo.jpg"
    state = session.get(PmSiteSnagSyncState, 1)
    assert state.watermark_ms == MOD_2 and state.last_full_at is not None

    # 第二次全量：只重取修改时间/状态变化的工单；上游已消失的本地行删除。
    calls = []
    changed = [_raw(2, modified=MOD_2 + 1000, status="Closed", remark="closed now")]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (changed, 1, False))
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: calls.append(wo_id) or _detail(int(wo_id)))
    second = sync.sync_site_snags("full", now_ms=NOW_MS + 60000, session=session)
    assert calls == [2] and second["deleted"] == 1
    assert session.query(PmSiteSnag).count() == 1
    assert session.get(PmSiteSnag, 2).snag_description == "G.108 · Cabinet Fans working: Cabinet fan is not working."


def test_truncated_full_sync_fails_before_any_local_change(monkeypatch, session):
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: ([_raw(1)], 1, True))
    with pytest.raises(RuntimeError, match="未改动本地数据"):
        sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    assert session.query(PmSiteSnag).count() == 0
    assert session.get(PmSiteSnagSyncState, 1) is None


def test_full_sync_refuses_to_wipe_local_when_upstream_list_empty(monkeypatch, session):
    """上游全量返回空列表（或只剩非 PMT 行）时不能删空本地表，状态也不能动。"""
    first = [_raw(1), _raw(2, modified=MOD_2)]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (first, 2, False))
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(int(wo_id)))
    sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    state = session.get(PmSiteSnagSyncState, 1)
    before = (state.watermark_ms, state.last_full_at)
    assert session.query(PmSiteSnag).count() == 2

    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: ([], 0, False))
    with pytest.raises(RuntimeError, match="未改动本地数据"):
        sync.sync_site_snags("full", now_ms=NOW_MS + 60000, session=session)
    assert session.query(PmSiteSnag).count() == 2
    state = session.get(PmSiteSnagSyncState, 1)
    assert (state.watermark_ms, state.last_full_at) == before

    # 列表非空但没有任何 PMT 工单，同样不能当成「所有工单都已消失」删库
    others = [_raw(9, parent="OTHER")]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (others, 1, False))
    with pytest.raises(RuntimeError, match="未改动本地数据"):
        sync.sync_site_snags("full", now_ms=NOW_MS + 120000, session=session)
    assert session.query(PmSiteSnag).count() == 2
    state = session.get(PmSiteSnagSyncState, 1)
    assert (state.watermark_ms, state.last_full_at) == before


def test_full_sync_detail_failure_keeps_watermark_floor_and_retries_full(monkeypatch, session):
    """全量明细失败不能把水位退到既有水位之前；不推进 last_full_at，下轮 auto 重走全量。"""
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(int(wo_id)))
    monkeypatch.setattr(
        sync, "_fetch_list_window",
        lambda *a, **k: ([_raw(1), _raw(2, modified=MOD_2)], 2, False),
    )
    sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    state = session.get(PmSiteSnagSyncState, 1)
    prior_watermark, prior_full = state.watermark_ms, state.last_full_at
    assert prior_watermark == MOD_2 and prior_full is not None

    # 次日的全量：工单 1 已更新为 Closed（修改时间仍早于既有水位），但明细读取失败
    later = NOW_MS + 24 * 3600 * 1000 + 60000
    changed_old = _raw(1, modified=MOD_1 + 1000, status="Closed")
    monkeypatch.setattr(
        sync, "_fetch_list_window",
        lambda *a, **k: ([changed_old, _raw(2, modified=MOD_2)], 2, False),
    )

    def failing_detail(wo_id, **_kw):
        if int(wo_id) == 1:
            raise RuntimeError("upstream detail down")
        return _detail(int(wo_id))

    monkeypatch.setattr(svc, "_get_detail", failing_detail)
    result = sync.sync_site_snags("full", now_ms=later, session=session)
    state = session.get(PmSiteSnagSyncState, 1)
    assert result["failed_details"] == 1
    assert state.watermark_ms == prior_watermark, "全量水位不得低于既有水位"
    assert state.last_full_at == prior_full, "有明细失败时不得推进 last_full_at"
    assert state.last_failed_details == 1
    kept = session.get(PmSiteSnag, 1)
    assert kept.status == "WaitProcess" and kept.source_modified_ms == MOD_1

    # 下一轮 auto 因 last_full_at 未推进仍走全量；明细恢复后失败项被修正
    calls = []

    def fixed_detail(wo_id, **_kw):
        calls.append(int(wo_id))
        return _detail(
            int(wo_id),
            status="Closed" if int(wo_id) == 1 else "WaitProcess",
            modified=MOD_1 + 1000 if int(wo_id) == 1 else MOD_2,
        )

    monkeypatch.setattr(svc, "_get_detail", fixed_detail)
    retry = sync.sync_site_snags("auto", now_ms=later + 60000, session=session)
    assert retry["mode"] == "full" and retry["failed_details"] == 0
    assert 1 in calls
    state = session.get(PmSiteSnagSyncState, 1)
    assert state.last_failed_details == 0
    assert state.last_full_at is not None and state.last_full_at != prior_full
    fixed = session.get(PmSiteSnag, 1)
    assert fixed.status == "Closed" and fixed.source_modified_ms == MOD_1 + 1000


def test_incremental_uses_watermark_skips_unchanged_and_keeps_failed_rows(monkeypatch, session):
    first = [_raw(1), _raw(2, modified=MOD_2)]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (first, 2, False))
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(int(wo_id)))
    sync.sync_site_snags("full", now_ms=NOW_MS, session=session)

    windows = []
    called = []

    def fake_window(start, end, *, order, max_rows):
        windows.append((start, end, order, max_rows))
        # 工单 1 未变化；工单 2 有更新但明细失败。
        return [_raw(1, modified=MOD_1), _raw(2, modified=MOD_2 + 5000)], 2, False

    def fake_detail(wo_id, **_kw):
        called.append(int(wo_id))
        if int(wo_id) == 2:
            raise RuntimeError("upstream detail down")
        return _detail(int(wo_id))

    monkeypatch.setattr(sync, "_fetch_list_window", fake_window)
    monkeypatch.setattr(svc, "_get_detail", fake_detail)
    result = sync.sync_site_snags("incremental", now_ms=NOW_MS + 600000, session=session)
    assert windows[0][0] == MOD_2 and windows[0][2] == "lastModifiedTime asc"
    assert called == [2]  # 未变化的工单 1 不重取明细
    assert result["failed_details"] == 1
    state = session.get(PmSiteSnagSyncState, 1)
    assert state.last_failed_details == 1
    assert state.watermark_ms == MOD_2 + 5000 - 1  # 水位不越过失败项，下次重试
    assert session.get(PmSiteSnag, 2).status == "WaitProcess"  # 保留旧行

    # 下一次增量从失败项水位重试，成功后水位前进、失败告警清除。
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (
        [_raw(2, modified=MOD_2 + 5000)], 1, False,
    ))
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(int(wo_id)))
    retry = sync.sync_site_snags("incremental", now_ms=NOW_MS + 1200000, session=session)
    assert retry["failed_details"] == 0
    assert session.get(PmSiteSnagSyncState, 1).last_failed_details == 0
    assert session.get(PmSiteSnagSyncState, 1).watermark_ms == MOD_2 + 5000


def test_sync_bypasses_stale_detail_cache(monkeypatch, session):
    """列表水位前进时必须重新取明细；旧缓存不能披着新 source_modified_ms 入库，否则永久跳过修正。"""
    svc.clear_cache()
    upstream = {"remark": "old cached remark", "modified": MOD_1}
    detail_calls = []

    def fake_post(path, _payload):
        assert path.startswith(svc.DETAIL_PATH)
        detail_calls.append(path)
        return _detail_raw(1, remark=upstream["remark"], modified=upstream["modified"])

    monkeypatch.setattr(svc, "_post_json", fake_post)
    monkeypatch.setattr(svc, "_person_names", lambda: {})
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(
        sync, "_fetch_list_window",
        lambda *a, **k: ([_raw(1, modified=upstream["modified"])], 1, False),
    )
    sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    assert session.get(PmSiteSnag, 1).snag_description == "G.108 · Cabinet Fans working: Old cached remark."

    # 其它读取路径把旧明细放进 5 分钟进程缓存
    svc._get_detail(1)
    assert svc._DETAIL_CACHE.get("1") is not None
    calls_before = len(detail_calls)

    # 上游工单已更新：列表 lastModifiedTime 前进，明细内容也变了
    upstream.update(remark="new upstream remark", modified=MOD_2)
    result = sync.sync_site_snags("incremental", now_ms=NOW_MS + 600000, session=session)
    assert result["changed"] == 1
    saved = session.get(PmSiteSnag, 1)
    assert saved.source_modified_ms == MOD_2
    assert saved.snag_description == "G.108 · Cabinet Fans working: New upstream remark."
    assert len(detail_calls) == calls_before + 1, "同步必须重新请求明细而不是命中旧缓存"

    # 再跑一轮增量：已是最新内容，不能把旧缓存再写回来
    again = sync.sync_site_snags("incremental", now_ms=NOW_MS + 1200000, session=session)
    assert again["changed"] == 0
    assert session.get(PmSiteSnag, 1).snag_description == "G.108 · Cabinet Fans working: New upstream remark."
    svc.clear_cache()


def _seed_local(monkeypatch, session):
    raw_rows = [
        _raw(1, remark="Node B grounding issue"),
        _raw(2, modified=MOD_2, remark="Cabinet fan heating"),
        _raw(3, modified=MOD_2 + 10, status="Closed", remark="Antenna bracket loose"),
    ]
    monkeypatch.setattr(sync, "_fetch_list_window", lambda *a, **k: (raw_rows, 3, False))
    monkeypatch.setattr(svc, "_site_index", _index)
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id, **_kw: _detail(
        int(wo_id), remark={
            1: "Node B grounding issue", 2: "Cabinet fan heating", 3: "Antenna bracket loose",
        }[int(wo_id)], status="Closed" if int(wo_id) == 3 else "WaitProcess",
    ))
    sync.sync_site_snags("full", now_ms=NOW_MS, session=session)
    state = session.get(PmSiteSnagSyncState, 1)
    state.last_synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.commit()


def test_local_query_search_filters_and_all_export_use_complete_result_set(monkeypatch, session):
    _seed_local(monkeypatch, session)
    page1 = svc.list_site_snags("2026-12-01", "2026-12-15", page=1, page_size=2, session=session)
    page2 = svc.list_site_snags("2026-12-01", "2026-12-15", page=2, page_size=2, session=session)
    assert page1["total"] == 3 and len(page1["rows"]) == 2
    assert [r["serial"] for r in page1["rows"]] == [1, 2]
    assert [r["serial"] for r in page2["rows"]] == [3]
    assert "_ftp_path" not in page1["rows"][0]["attachments"][0]

    found = svc.list_site_snags(
        "2026-12-01", "2026-12-15", page=1, page_size=1,
        q="GROUND node", session=session,
    )
    assert found["total"] == 1 and found["rows"][0]["wo_num"] == "PL1"
    filtered = svc.list_site_snags(
        "2026-12-01", "2026-12-15", page=1, page_size=1,
        filters={"status": "closed"}, session=session,
    )
    assert filtered["total"] == 1 and filtered["rows"][0]["wo_num"] == "PL3"
    by_result = svc.list_site_snags(
        "2026-12-01", "2026-12-15", page=1, page_size=1,
        filters={"result": "fail"}, session=session,
    )
    assert by_result["total"] == 3 and by_result["rows"][0]["result"] == "Fail (2)"

    exported = svc.list_all_site_snags("2026-12-01", "2026-12-15", session=session)
    assert exported["total"] == 3 and [r["serial"] for r in exported["rows"]] == [1, 2, 3]
    narrowed = svc.list_all_site_snags(
        "2026-12-01", "2026-12-15", q="heating", session=session,
    )
    assert narrowed["total"] == 1 and narrowed["rows"][0]["wo_id"] == 2


def test_local_query_warns_when_sync_state_missing_or_stale(monkeypatch, session):
    empty = svc.list_site_snags("2026-12-01", "2026-12-15", session=session)
    assert empty["total"] == 0 and "snag_sync_not_ready" in empty["meta"]["warnings"]

    _seed_local(monkeypatch, session)
    fresh = svc.list_site_snags("2026-12-01", "2026-12-15", session=session)
    assert "snag_sync_stale" not in fresh["meta"]["warnings"]
    state = session.get(PmSiteSnagSyncState, 1)
    state.last_synced_at = datetime(2026, 12, 10, 6, 0, 0)
    session.commit()
    stale = svc.list_site_snags("2026-12-01", "2026-12-15", session=session)
    assert "snag_sync_stale" in stale["meta"]["warnings"]


def test_attachment_path_comes_from_local_row_and_bytes_are_verified(monkeypatch, session):
    _seed_local(monkeypatch, session)
    monkeypatch.setattr(svc, "SessionLocal", sessionmaker(bind=session.get_bind(), autoflush=False))
    captured = {}

    def fake_raw(path, payload):
        captured.update(payload)
        return {}, b"\xff\xd8\xff\xe0jpeg"

    monkeypatch.setattr(svc, "_post_raw", fake_raw)
    content, mime = svc.get_attachment(1, "d3114833-8cb8-4b90-a0a1-1e1e6d7c85f7")
    assert content.startswith(b"\xff\xd8\xff") and mime == "image/jpeg"
    assert captured["ftpFilePath"] == "/attachment/admin/photo.jpg"
    with pytest.raises(svc.SnagNotFoundError):
        svc.get_attachment(1, "00000000-0000-0000-0000-000000000000")


def test_route_export_uses_all_rows_and_validates_filters(monkeypatch):
    from fastapi import HTTPException
    from backend.routers import pm_analysis as router

    captured = {}

    def fake_all(*args, **kwargs):
        captured.update(kwargs)
        return {"total": 0, "rows": []}

    monkeypatch.setattr(router.snags, "list_all_site_snags", fake_all)
    router.site_snags_export(
        start="2026-12-01", end="2026-12-15", plans="PMP1,PMP2",
        q=" grounded ", col_filters='{"county":" Nimba "}',
    )
    assert captured["q"] == " grounded "
    assert captured["filters"] == {"county": "Nimba"}
    with pytest.raises(HTTPException) as exc:
        router.site_snags_export(
            start="", end="", plans="", q="", col_filters='{"raw_secret":"x"}',
        )
    assert exc.value.status_code == 422


def test_stored_search_index_includes_check_item_and_action_taken():
    row = norm._search_row_from_stored({
        "site_name": "Gbarnga City", "county": "Bong", "site_id": "4295",
        "category": "REGULAR", "pm_date": "2026-12-10", "plan_date": "2026-12-11",
        "wo_num": "PL1", "parent_wo_num": "PMT9", "status": "Closed",
        "result": "Fail (2)",
        "snag_description": "cabinet fan is not working",
        "check_item_id": "G.108", "check_item": "Cabinet Fans working",
        "action_taken": "Replaced fan",
    })
    assert norm._matches_search(row, "g.108 replaced") is True
    assert norm._matches_search(row, "", {"work_order": "PMT9"}) is True
    assert norm._matches_search(row, "", {"result": "fail"}) is True
    assert norm._matches_search(row, "fail (2)") is True
