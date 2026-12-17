# -*- coding: utf-8 -*-
"""Site PM Progress 专项：计划归属、县级统计、周完成和离线数据库边界。"""
import importlib.util
import sqlite3
import sys
import types
from datetime import date, datetime
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


@pytest.fixture
def svc(monkeypatch):
    # 隔离导入数据库边界，测试不读取连接配置，也不允许意外连接业务库。
    database = types.ModuleType("backend.database")

    def forbidden_connection(*args, **kwargs):
        raise AssertionError("专项测试禁止连接真实业务库")

    database.get_raw_connection = forbidden_connection
    spec = importlib.util.spec_from_file_location(
        "_pm_site_progress_offline_test", APP / "backend/services/pm/pm_site_progress.py"
    )
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as isolated:
        isolated.setitem(sys.modules, "backend.database", database)
        spec.loader.exec_module(module)
    return module


def ticket(number="PMT1", **changes):
    row = {
        "pmt_no": number, "pmp_no": "PMP202610010001", "asset_id": "S1",
        "site_name": "Shared site", "title": None, "status": "WaitProcess", "last_close_time": None,
        "last_modified_time": "2026-12-01 00:00:00",
    }
    row.update(changes)
    return row


def site(site_id="S1", county="Bong"):
    return {"site_id": site_id, "province_county": county}


@pytest.fixture
def local_db(svc, monkeypatch):
    connections = []

    class Connection(sqlite3.Connection):
        closed = False

        def close(self):
            self.closed = True
            super().close()

    def build(rows=(), sites=(), *, directory=True, pm_table=True):
        # 仅创建进程内 SQLite，不产生数据库文件或读写任何现有数据库。
        conn = sqlite3.connect(":memory:", factory=Connection)
        connections.append(conn)
        if pm_table:
            conn.execute("""CREATE TABLE eflow_pm (
                pmt_no TEXT, pmp_no TEXT, title TEXT, asset_id TEXT, site_name TEXT, status TEXT,
                last_close_time TEXT, last_modified_time TEXT,
                last_flm_leader_approve_time TEXT, flm_leader_approve_detail TEXT, private_payload TEXT
            )""")
            conn.executemany("INSERT INTO eflow_pm VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                tuple(row.get(key) for key in (
                    "pmt_no", "pmp_no", "title", "asset_id", "site_name", "status",
                    "last_close_time", "last_modified_time",
                    "last_flm_leader_approve_time", "flm_leader_approve_detail",
                )) + ("PRIVATE_SENTINEL",) for row in rows
            ])
        if directory:
            conn.execute("CREATE TABLE eflow_site (site_id TEXT, province_county TEXT)")
            conn.executemany("INSERT INTO eflow_site VALUES (?, ?)", [
                (row["site_id"], row["province_county"]) for row in sites
            ])
        monkeypatch.setattr(svc, "get_raw_connection", lambda: conn)
        return conn

    yield build
    for conn in connections:
        if not conn.closed:
            conn.close()


@pytest.mark.parametrize("plan,expected", [
    ("PMP202601010001", (2026, 1)), ("PMP202603310001", (2026, 1)),
    ("PMP202604010001", (2026, 2)), ("PMP202606300001", (2026, 2)),
    ("PMP202607010001", (2026, 3)), ("PMP202609300001", (2026, 3)),
    ("PMP202610010001", (2026, 4)), ("PMP202612310001", (2026, 4)),
    ("  pmp202402290001  ", (2024, 1)), ("2026Q4", (2026, 4)),
    ("Maintenance 2026-Q4", (2026, 4)), ("2026_q3", (2026, 3)),
    ("PM Task for Q4, 2026", (2026, 4)), ("Q1,2027", (2027, 1)),
    ("PM Task for q2 / 2027", (2027, 2)), ("Q3 2027", (2027, 3)),
])
def test_plan_quarter_uses_plan_date_or_explicit_quarter(svc, plan, expected):
    assert svc.plan_quarter(plan) == expected


@pytest.mark.parametrize("plan", [
    "", "unknown", "PMT202610010001", "PMP202602300001", "PMP202302290001",
    "PMP202613010001", "2026Q0", "2026Q5", "2026Q10", "0000Q1", "12026Q4",
    "9999Q4", "0999Q1", "PMP999912310001", "PMP099901010001",
    "Q0, 2026", "Q5, 2026", "Q4, 12026", "Q4, 9999",
])
def test_unparseable_plans_are_not_assigned_a_calendar_quarter(svc, plan):
    assert svc.plan_quarter(plan) is None


def test_latest_actual_plan_survives_future_calendar_and_task_dates(svc, monkeypatch):
    class FutureDate(date):
        @classmethod
        def today(cls):
            return cls(2027, 5, 1)

    class FutureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 5, 1, tzinfo=tz)

    monkeypatch.setattr(svc, "date", FutureDate)
    monkeypatch.setattr(svc, "datetime", FutureDatetime)
    result = svc.aggregate_progress([
        ticket("old", pmp_no="PMP202607010001"),
        ticket("current", created_time="2027-04-01", current_task_start_time="2027-05-01",
               last_modified_time="2027-05-01"),
        ticket("second", pmp_no="2026Q4"), ticket("unknown", pmp_no="invalid"),
    ], [site()])
    assert result["meta"]["quarter"] == "2026Q4"
    assert result["meta"]["quarter_start"] == "2026-10-01"
    assert result["meta"]["quarter_end_exclusive"] == "2027-01-01"
    assert result["meta"]["plans"] == ["2026Q4", "PMP202610010001"]
    assert {row["pmt_no"] for row in result["tickets"]} == {"current", "second"}
    assert "site_progress_unclassified_plan" in result["meta"]["warnings"]


def test_new_actual_plan_advances_quarter_even_if_old_plan_was_modified_later(svc):
    result = svc.aggregate_progress([
        ticket("old", last_modified_time="2028-01-01"),
        ticket("new", pmp_no="PMP202701010001", last_modified_time="2027-01-01"),
    ], [site()])
    assert result["meta"]["quarter"] == "2027Q1"
    assert [row["pmt_no"] for row in result["tickets"]] == ["new"]


def test_explicit_title_quarter_precedes_creation_date_for_early_new_year_plan(svc, local_db):
    conn = local_db([
        ticket("old", title="PM Task for Q4, 2026"),
        ticket("new", pmp_no="PMP202612150001", title="PM Task for Q1, 2027"),
        ticket("same_plan_without_title", pmp_no="PMP202612150001"),
    ], [site()])
    result = svc.build_site_progress()
    assert conn.closed
    assert result["meta"]["quarter"] == "2027Q1"
    assert result["meta"]["plans"] == ["PMP202612150001"]
    assert {row["pmt_no"] for row in result["tickets"]} == {"new", "same_plan_without_title"}
    assert result["summary"]["planned"] == 2


def test_delayed_plan_creation_uses_title_quarter_without_advancing_calendar(svc):
    result = svc.aggregate_progress([
        ticket(pmp_no="PMP202701150001", title="PM Task for Q4, 2026")
    ], [site()])
    assert result["meta"]["quarter"] == "2026Q4"


def test_unlabelled_title_falls_back_to_plan_date(svc):
    result = svc.aggregate_progress([ticket(title="Routine preventive maintenance")], [site()])
    assert result["meta"]["quarter"] == "2026Q4"


def test_conflicting_quarter_titles_for_same_plan_fail_explicitly(svc, local_db):
    conn = local_db([
        ticket("one", title="PM Task for Q4, 2026"),
        ticket("two", title="PM Task for Q1, 2027"),
    ], [site()])
    with pytest.raises(ValueError, match="季度标签冲突"):
        svc.build_site_progress()
    assert conn.closed


def test_equivalent_title_formats_for_same_plan_do_not_conflict(svc):
    result = svc.aggregate_progress([
        ticket("one", title="PM Task for Q4, 2026"), ticket("two", title="2026Q4"),
    ], [site()])
    assert result["meta"]["quarter"] == "2026Q4"
    assert result["summary"]["planned"] == 2


def test_stale_duplicate_title_does_not_create_false_plan_conflict(svc):
    result = svc.aggregate_progress([
        ticket("same", title="PM Task for Q4, 2026", last_modified_time="2026-12-01"),
        ticket("same", title="PM Task for Q1, 2027", last_modified_time="2026-12-02"),
        ticket("other", title="PM Task for Q1, 2027"),
    ], [site()])
    assert result["meta"]["quarter"] == "2027Q1"
    assert result["summary"]["planned"] == 2


@pytest.mark.parametrize("status,closed", [
    ("Closed", True), (" closed ", True), ("CLOSED", True),
    ("WaitProcess", False), ("WaitClosed", False), ("Completed", False),
    (None, False), ("", False),
])
def test_only_normalized_closed_status_counts_as_completed(svc, status, closed):
    result = svc.aggregate_progress([
        ticket(status=status, last_close_time="2026-10-05 12:00:00")
    ], [site()])
    assert {key: result["summary"][key] for key in ("planned", "closed", "progress")} == {
        "planned": 1, "closed": int(closed), "progress": 100.0 if closed else 0.0}
    assert sum(result["summary"]["weekly"].values()) == int(closed)
    assert result["tickets"][0]["closed"] is closed
    assert sum(result["rows"][0]["weekly"].values()) == int(closed)


def test_planned_deduplicates_pmt_and_keeps_newest_snapshot(svc):
    result = svc.aggregate_progress([
        ticket("same", status="WaitProcess", last_modified_time="2026-12-01"),
        ticket("same", status=" Closed ", last_close_time="2026-12-07",
               last_modified_time="2026-12-08"),
        ticket("second"), ticket("third", status="Closed", last_close_time="2026-12-08"),
    ], [site()])
    assert {key: result["summary"][key] for key in ("planned", "closed", "progress")} == {
        "planned": 3, "closed": 2, "progress": 66.7}
    assert result["summary"]["weekly"]["2026-W50"] == 2
    assert sum(result["summary"]["weekly"].values()) == 2
    assert result["total"] == len(result["tickets"]) == 3
    assert result["rows"][0]["weekly"]["2026-W50"] == 2
    assert "site_progress_duplicate_ticket" in result["meta"]["warnings"]


@pytest.mark.parametrize("old_plan,new_plan,expected", [
    ("PMP202701010001", "PMP202610010001", "2026Q4"),
    ("PMP202610010001", "PMP202701010001", "2027Q1"),
])
def test_duplicate_snapshots_are_resolved_before_choosing_quarter(
    svc, old_plan, new_plan, expected
):
    result = svc.aggregate_progress([
        ticket("same", pmp_no=old_plan, last_modified_time="2027-01-01"),
        ticket("same", pmp_no=new_plan, last_modified_time="2027-01-02"),
    ], [site()])
    assert result["meta"]["quarter"] == expected
    assert result["meta"]["plans"] == [new_plan]
    assert result["summary"]["planned"] == result["total"] == 1
    assert result["tickets"][0]["pmp_no"] == new_plan
    assert "site_progress_duplicate_ticket" in result["meta"]["warnings"]


def test_join_uses_site_id_and_never_nonunique_site_name(svc):
    result = svc.aggregate_progress([
        ticket("one", asset_id=" S1 "), ticket("two", asset_id="S2"),
        ticket("unmatched", asset_id="missing"),
    ], [site(), site(), site("S2", "Lofa"),
        {**site("S3", "Grand Bassa"), "site_name": "Shared site"}])
    assert {row["pmt_no"]: row["county"] for row in result["tickets"]} == {
        "one": "Bong", "two": "Lofa", "unmatched": None,
    }
    assert result["summary"]["planned"] == 3
    assert result["meta"]["unmatched_sites"] == 1
    assert "site_progress_county_unmatched" in result["meta"]["warnings"]
    assert result["rows"][-1]["county"] is None


def test_conflicting_site_id_counties_keep_null_group_without_fanout(svc):
    result = svc.aggregate_progress([ticket("one"), ticket("two")],
                                    [site(), site("S1", "Lofa")])
    assert len(result["rows"]) == 1
    assert result["rows"][0]["county"] is None
    assert result["rows"][0]["planned"] == 2
    assert result["meta"]["unmatched_sites"] == 1


@pytest.mark.parametrize("missing_time", [None, "", "invalid", "2026-02-30 12:00:00"])
def test_missing_close_time_nulls_whole_county_without_fallback(svc, missing_time):
    result = svc.aggregate_progress([
        ticket("known", status="Closed", last_close_time="2026-12-07"),
        ticket("missing", status="Closed", last_close_time=missing_time,
               last_modified_time="2026-12-14", last_process_time="2026-12-15",
               last_flm_leader_approve_time="2026-12-16"),
        ticket("other", asset_id="S2", status="Closed", last_close_time="2026-12-07"),
    ], [site(), site("S2", "Lofa")])
    by_county = {row["county"]: row for row in result["rows"]}
    assert set(by_county["Bong"]["weekly"].values()) == {None}
    assert by_county["Bong"]["closed"] == 2
    assert by_county["Bong"]["progress"] == 100.0
    assert by_county["Lofa"]["weekly"]["2026-W50"] == 1
    assert sum(by_county["Lofa"]["weekly"].values()) == 1
    assert result["meta"]["closed_without_time"] == 1
    assert "site_progress_completion_time_missing" in result["meta"]["warnings"]
    missing = next(row for row in result["tickets"] if row["pmt_no"] == "missing")
    assert missing["completed_at"] is None and missing["completed_week"] is None


def test_cross_quarter_close_stays_with_plan_and_uses_iso_week_year(svc):
    result = svc.aggregate_progress([
        ticket("year_end", status="Closed", last_close_time="2027-01-01T23:30:00Z"),
        ticket("next_quarter", status="Closed", last_close_time="2027-01-04 00:00:00"),
    ], [site()])
    assert result["meta"]["quarter"] == "2026Q4"
    by_id = {row["pmt_no"]: row for row in result["tickets"]}
    assert by_id["year_end"]["completed_week"] == "2026-W53"
    assert by_id["next_quarter"]["completed_week"] == "2027-W01"
    assert result["weeks"][-1] == {"key": "2027-W01", "week": 1,
                                      "start": "2027-01-04", "end": "2027-01-10"}
    assert result["rows"][0]["weekly"]["2026-W53"] == 1
    assert result["rows"][0]["weekly"]["2027-W01"] == 1
    assert result["weeks"][0]["start"] == "2026-09-28"


def test_summary_weekly_totals_match_county_rows_and_keep_real_zeros(svc):
    result = svc.aggregate_progress([
        ticket("one", asset_id="S1", status="Closed", last_close_time="2026-10-05"),
        ticket("two", asset_id="S2", status="Closed", last_close_time="2026-10-05"),
        ticket("three", asset_id="S2", status="Closed", last_close_time="2026-12-07"),
        ticket("open", asset_id="S2"),
    ], [site(), site("S2", "Lofa")])
    summary = result["summary"]
    assert summary["weekly"] == {
        week["key"]: sum((row["weekly"][week["key"]] or 0) for row in result["rows"])
        for week in result["weeks"]
    }
    assert summary["weekly"]["2026-W41"] == 2
    assert summary["weekly"]["2026-W50"] == 1
    assert summary["weekly"]["2026-W42"] == 0
    assert sum(summary["weekly"].values()) == summary["closed"] == 3


def test_summary_weekly_is_unknown_when_any_closed_ticket_lacks_verifiable_time(svc):
    result = svc.aggregate_progress([
        ticket("known", asset_id="S1", status="Closed", last_close_time="2026-10-05"),
        ticket("missing", asset_id="S2", status="Closed", last_close_time=None),
        ticket("open", asset_id="S2"),
    ], [site(), site("S2", "Lofa")])
    assert set(result["summary"]["weekly"].values()) == {None}
    assert set(result["summary"]["weekly"]) == {week["key"] for week in result["weeks"]}
    by_county = {row["county"]: row for row in result["rows"]}
    assert by_county["Bong"]["weekly"]["2026-W41"] == 1
    assert set(by_county["Lofa"]["weekly"].values()) == {None}
    assert result["summary"]["planned"] == 3
    assert result["summary"]["closed"] == 2


def test_empty_or_unclassified_data_never_fabricates_current_quarter(svc):
    empty = svc.aggregate_progress([], [])
    invalid = svc.aggregate_progress([ticket(pmp_no="unknown")], [site()])
    for result in (empty, invalid):
        assert result["meta"]["quarter"] is None
        assert result["summary"] == {"planned": 0, "closed": 0, "progress": None, "weekly": {}}
        assert result["weeks"] == result["rows"] == result["tickets"] == []
        assert result["total"] == 0
    assert "site_progress_unclassified_plan" in invalid["meta"]["warnings"]


@pytest.mark.parametrize("number", [None, "", "   "])
def test_missing_ticket_identifier_fails_explicitly(svc, number):
    with pytest.raises(ValueError, match="PMT"):
        svc.aggregate_progress([ticket(number)], [site()])


def test_sqlite_build_maps_stored_asset_columns_and_projects_safe_fields(svc, local_db):
    conn = local_db([
        ticket("one", status="Closed", last_close_time="2026-10-05"),
        ticket("two", asset_id="S2"), ticket("old", pmp_no="PMP202607010001"),
    ], [site(), site("S2", "Lofa")])
    result = svc.build_site_progress()
    assert conn.closed
    assert {key: result["summary"][key] for key in ("planned", "closed", "progress")} == {
        "planned": 2, "closed": 1, "progress": 50.0}
    assert sum(result["summary"]["weekly"].values()) == 1
    assert result["meta"]["warnings"] == []
    assert {row["site_id"] for row in result["tickets"]} == {"S1", "S2"}
    assert {row["site_name"] for row in result["tickets"]} == {"Shared site"}
    assert set(result["tickets"][0]) == {
        "pmt_no", "pmp_no", "site_id", "site_name", "county", "status",
        "closed", "completed_at", "completed_week",
    }
    assert "PRIVATE_SENTINEL" not in repr(result)


def test_sqlite_missing_site_directory_keeps_every_ticket_in_null_group(svc, local_db):
    conn = local_db([ticket("one"), ticket("two", asset_id="S2")], directory=False)
    result = svc.build_site_progress()
    assert conn.closed
    assert result["summary"]["planned"] == result["total"] == 2
    assert result["rows"][0]["county"] is None
    assert all(row["county"] is None for row in result["tickets"])
    assert result["meta"]["unmatched_sites"] == 2
    assert "site_progress_county_unmatched" in result["meta"]["warnings"]
    assert "site_progress_site_reference_unavailable" in result["meta"]["warnings"]


def test_sqlite_missing_pm_source_fails_instead_of_returning_empty_success(svc, local_db):
    conn = local_db(pm_table=False)
    with pytest.raises(sqlite3.OperationalError, match="eflow_pm"):
        svc.build_site_progress()
    assert conn.closed


def test_sqlite_aggregation_failure_still_closes_connection(svc, local_db):
    conn = local_db([ticket(None)], [site()])
    with pytest.raises(ValueError, match="PMT"):
        svc.build_site_progress()
    assert conn.closed


@pytest.mark.parametrize("rows", [[], [ticket(pmp_no="unclassified")]])
def test_missing_directory_warning_survives_no_classified_plan(svc, local_db, rows):
    conn = local_db(rows, directory=False)
    result = svc.build_site_progress()
    assert conn.closed
    assert result["meta"]["quarter"] is None
    assert "site_progress_site_reference_unavailable" in result["meta"]["warnings"]


def test_connection_failure_propagates_explicitly(svc, monkeypatch):
    def fail():
        raise ConnectionError("offline test unavailable")

    monkeypatch.setattr(svc, "get_raw_connection", fail)
    with pytest.raises(ConnectionError, match="offline test unavailable"):
        svc.build_site_progress()


def test_sqlite_read_limit_fails_without_partial_statistics(svc, local_db, monkeypatch):
    monkeypatch.setattr(svc, "_MAX_TICKETS", 2)
    conn = local_db([ticket("one"), ticket("two"), ticket("three")], [site()])
    with pytest.raises(ValueError, match="上限"):
        svc.build_site_progress()
    assert conn.closed


def test_sqlite_full_projection_is_not_truncated_to_legacy_detail_limit(svc, local_db):
    count = 5001
    conn = local_db([ticket(f"PMT{index:05d}") for index in range(count)], [site()])
    result = svc.build_site_progress()
    assert conn.closed
    assert result["total"] == result["summary"]["planned"] == len(result["tickets"]) == count
    assert len({row["pmt_no"] for row in result["tickets"]}) == count


def approval(stamp="2026-12-2 17:25:00", result="Approve to Close", next_status="Closed"):
    return (f"Operation Step:FLM Leader Approve. Operation Result:{result}. "
            f"Operation Time:{stamp}. Operator:PRIVATE_OPERATOR. Operator Group:. "
            f"Next Status:{next_status}. Assign To:. Assignee Group:. Remark:")


def test_verified_terminal_approval_recovers_week_and_does_not_leak_history(svc, local_db):
    conn = local_db([ticket(status="Closed", last_flm_leader_approve_time="2026-12-02 17:25:00",
                            flm_leader_approve_detail=approval())], [site()])
    result = svc.build_site_progress()
    assert conn.closed
    assert result["tickets"][0]["completed_at"] == "2026-12-02 17:25:00"
    assert result["tickets"][0]["completed_week"] == "2026-W49"
    assert result["rows"][0]["weekly"]["2026-W49"] == 1
    assert sum(result["rows"][0]["weekly"].values()) == result["summary"]["closed"] == 1
    assert result["meta"]["closed_without_time"] == 0
    assert "PRIVATE_OPERATOR" not in repr(result)


@pytest.mark.parametrize("reverse", [False, True])
def test_rejected_then_approved_uses_latest_action_not_first_text(svc, reverse):
    actions = [approval("2026-12-2 15:25:32", "Reject to Reprocess", "Waiting for ReProcess"),
               approval("2026-12-14 16:04:01")]
    if reverse:
        actions.reverse()
    result = svc.aggregate_progress([ticket(
        status="Closed", last_flm_leader_approve_time="2026-12-14 16:04:01",
        flm_leader_approve_detail="\n".join(actions),
    )], [site()])
    assert result["tickets"][0]["completed_week"] == "2026-W51"
    assert result["rows"][0]["weekly"]["2026-W49"] == 0
    assert result["rows"][0]["weekly"]["2026-W51"] == 1


@pytest.mark.parametrize("changes", [
    {"flm_leader_approve_detail": None}, {"flm_leader_approve_detail": "invalid"},
    {"flm_leader_approve_detail": approval(result="Reject to Reprocess", next_status="Waiting for ReProcess")},
    {"flm_leader_approve_detail": approval(next_status="Waiting for ReProcess")},
    {"flm_leader_approve_detail": approval(stamp="invalid")},
    {"flm_leader_approve_detail": approval().replace("FLM Leader Approve", "Process")},
    {"flm_leader_approve_detail": approval() + "\n" + approval(result="Reject to Reprocess")},
    {"flm_leader_approve_detail": approval() + "\n" + approval("2026-12-03 12:00:00")},
    {"last_flm_leader_approve_time": "2026-12-01 17:25:00"},
    {"last_flm_leader_approve_time": None}, {"last_flm_leader_approve_time": "invalid"},
    {"status": "WaitFLMLeaderApprove"},
])
def test_unverified_or_nonterminal_approval_never_fabricates_completion(svc, changes):
    result = svc.aggregate_progress([ticket(
        status="Closed", last_flm_leader_approve_time="2026-12-02 17:25:00",
        flm_leader_approve_detail=approval(),
    ) | changes], [site()])
    assert result["tickets"][0]["completed_at"] is None
    assert result["tickets"][0]["completed_week"] is None


def test_explicit_close_timestamp_takes_precedence_over_verified_approval(svc):
    result = svc.aggregate_progress([ticket(
        status="Closed", last_close_time="2026-12-14 18:00:00",
        last_flm_leader_approve_time="2026-12-02 17:25:00", flm_leader_approve_detail=approval(),
    )], [site()])
    assert result["tickets"][0]["completed_week"] == "2026-W51"
