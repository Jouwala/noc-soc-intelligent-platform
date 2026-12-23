"""站点 PM Snag Tracker：锁住 Punchlist 字段语义、脱敏与照片类型边界。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.pm import pm_snag_service as svc  # noqa: E402
from backend.services.pm import pm_snag_normalize as norm  # noqa: E402


def _sample_detail():
    return {
        "flowEntity": {
            "woId": 2798, "woNum": "PL202612140024", "parentWoNum": "PMT202606230162",
            "status": "WaitProcess", "completionStatus": "No",
            "displayName": "Cabinet Fans", "createTime": 1797271099601,
            "plannedStartTime": 1797271099537, "plannedEndTime": 0,
            "candidateOperatorRealName": "P:FE_FE_118,P:FE_MG_102",
            "handlingResult": "", "processImplementationResult": "",
            "ticketType": "Preventive Maintenance",
        },
        "assetEntity": {
            "assetId": "4295", "siteId": "4295", "assetName": "Gbarnga City",
            "responsiblePerson": "PRIVATE_CONTACT", "contactInfo": "PRIVATE_PHONE",
        },
        "opEntities": [
            {
                "opName": "Create", "operator": "admin", "remark": "",
                "contactWay": "PRIVATE_PHONE", "candidateOperatorContact": "PRIVATE_PHONE",
                "candidateOperator": json.dumps([
                    {"id": "FE_FE_118", "name": "Emmanuel Egbe", "type": "person"},
                    {"id": "FE_MG_102", "name": "FE_MG_102", "type": "person"},
                    {"id": "G:ZTE_FE_FE", "name": "ZTE_FE_FE", "type": "group"},
                ]),
            },
            {"opName": "Process", "operator": "FE_FE_118", "remark": "Replaced fan"},
        ],
        "relationEntities": [{
            "id": 337503, "contentId": "G.108", "contentName": "Cabinet Fans working",
            "remark": " cabinet fan is not working ", "processRemark": "",
            "status": "1", "result": "2", "processResult": "2", "severity": "Major",
            "defaultFieldConfig": "[{\"secret\":\"drop me\"}]",
            "reviewRemark": "PRIVATE_AUDIT_NOTE",
        }],
        "attachmentEntities": [
            {
                "id": "d3114833-8cb8-4b90-a0a1-1e1e6d7c85f7", "type": "before",
                "pmTaskType": "beforeAttachment", "name": "photo.jpg",
                "ftpPath": "/attachment/admin/2026/12/14/file.jpg", "fileSize": 303564,
            },
            {"id": "not-safe", "type": "before", "ftpPath": "/attachment/../secret"},
        ],
    }


def _index():
    return {"4295": {("gbarnga city", "Bong", "REGULAR")}}


def test_detail_maps_snag_remark_and_only_uses_confirmed_person_fields():
    detail = svc._sanitize_detail(_sample_detail())
    assert detail["assigned_to"] == ["Emmanuel Egbe"]
    assert detail["processed_by"] == ["Emmanuel Egbe"]
    assert detail["action_note"] == "Replaced fan"
    # 原始明细的联系人、候选人联系电话、检查项元配置与审核备注都不是响应字段。
    serialized = json.dumps(detail, ensure_ascii=False)
    for private in ("PRIVATE_CONTACT", "PRIVATE_PHONE", "PRIVATE_AUDIT_NOTE", "drop me"):
        assert private not in serialized
    assert len(detail["attachments"]) == 1


def test_process_operator_outside_candidate_list_resolves_from_person_directory():
    """Process 操作人可能不在任何 candidateOperator 名单里，仍应按目录还原姓名。"""
    raw = _sample_detail()
    raw["opEntities"].append({
        "opName": "Process", "operator": "FE_FE_999", "remark": "Checked site",
    })
    detail = norm._sanitize_detail(raw, {"FE_FE_999": "Grace Doe"})
    assert detail["assigned_to"] == ["Emmanuel Egbe"]
    assert detail["processed_by"] == ["Emmanuel Egbe", "Grace Doe"]


def test_candidate_real_name_ids_are_restored_from_person_directory():
    """候选明细缺失时，flow 的 candidateOperatorRealName 里是工号也能还原姓名。"""
    raw = _sample_detail()
    raw["flowEntity"]["candidateOperatorRealName"] = "P:FE_FE_118,P:FE_MG_102"
    for op in raw["opEntities"]:
        op["candidateOperator"] = ""
    detail = norm._sanitize_detail(raw, {
        "FE_FE_118": "Emmanuel Egbe", "FE_MG_102": "Franklin Peter",
    })
    assert detail["assigned_to"] == ["Emmanuel Egbe", "Franklin Peter"]
    assert detail["processed_by"] == ["Emmanuel Egbe"]


def test_unmapped_handler_keeps_original_value_and_system_accounts_are_ignored():
    raw = _sample_detail()
    raw["flowEntity"]["candidateOperatorRealName"] = "P:UNKNOWN_88"
    for op in raw["opEntities"]:
        op["candidateOperator"] = ""
    raw["opEntities"].append({"opName": "Process", "operator": "UNKNOWN_99"})
    raw["opEntities"].append({"opName": "Process", "operator": "auto_robot"})
    detail = norm._sanitize_detail(raw, {
        "UNKNOWN_88": "UNKNOWN_88", "admin": "Administrator",
        "auto_robot": "Automation Bot", "FE_FE_118": "Emmanuel Egbe",
    })
    assert detail["assigned_to"] == ["UNKNOWN_88"]
    assert detail["processed_by"] == ["Emmanuel Egbe", "UNKNOWN_99"]
    assert "Administrator" not in detail["assigned_to"]
    assert "Automation Bot" not in detail["processed_by"]


def test_detail_service_loads_cached_person_directory(monkeypatch):
    class FakeCursor:
        def execute(self, sql):
            assert "FROM person" in sql
            return self

        def fetchall(self):
            return [
                ("FE_FE_118", "Emmanuel Egbe"),
                ("FE_MG_102", "FE_MG_102"),
                ("admin", "Administrator"),
                ("auto_robot", "Automation Bot"),
            ]

    class FakeConnection:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    calls = []

    def fake_connection():
        calls.append(1)
        return FakeConnection()

    svc.clear_cache()
    monkeypatch.setattr(svc, "get_raw_connection", fake_connection)
    assert svc._person_names() == {"FE_FE_118": "Emmanuel Egbe"}
    assert svc._person_names() == {"FE_FE_118": "Emmanuel Egbe"}
    assert len(calls) == 1
    svc.clear_cache()
    svc._person_names()
    assert len(calls) == 2
    svc.clear_cache()


def test_detail_service_passes_person_directory_to_handler_resolution(monkeypatch):
    raw = _sample_detail()
    raw["opEntities"].append({"opName": "Process", "operator": "FE_FE_999"})
    svc.clear_cache()
    monkeypatch.setattr(svc, "_post_json", lambda path, payload: raw)
    monkeypatch.setattr(svc, "_person_names", lambda: {"FE_FE_999": "Grace Doe"})
    detail = svc._get_detail(2798)
    assert detail["processed_by"] == ["Emmanuel Egbe", "Grace Doe"]
    svc.clear_cache()


def test_detail_service_still_works_when_person_directory_unavailable(monkeypatch):
    raw = _sample_detail()
    raw["flowEntity"]["candidateOperatorRealName"] = "P:UNKNOWN_88"
    for op in raw["opEntities"]:
        op["candidateOperator"] = ""
    raw["opEntities"][1]["operator"] = "UNKNOWN_99"
    svc.clear_cache()
    monkeypatch.setattr(svc, "_post_json", lambda path, payload: raw)

    def broken_directory():
        raise RuntimeError("person table unavailable")

    monkeypatch.setattr(svc, "_person_names", broken_directory)
    detail = svc._get_detail(2799)
    assert detail["assigned_to"] == ["UNKNOWN_88"]
    assert detail["processed_by"] == ["UNKNOWN_99"]
    svc.clear_cache()


def test_relation_becomes_row_with_site_reference_and_no_invented_fields():
    detail = norm._sanitize_detail(_sample_detail())
    row = norm._row_from_detail(detail, {}, _index())
    assert row["wo_num"] == "PL202612140024"
    assert row["parent_wo_num"] == "PMT202606230162"
    assert row["site_id"] == "4295" and row["site_name"] == "Gbarnga City"
    assert row["county"] == "Bong" and row["category"] == "REGULAR" and row["site_matched"]
    assert row["snag_description"] == "cabinet fan is not working"
    assert row["check_item_id"] == "G.108"
    assert row["action_taken"] == "Replaced fan"
    assert row["status"] == "WaitProcess"
    assert row["pm_date"] and row["plan_date"]
    assert row["auditor"] is None and row["spare_needed"] is None
    assert row["attachments"] == [{
        "id": "d3114833-8cb8-4b90-a0a1-1e1e6d7c85f7", "kind": "before",
        "name": "photo.jpg", "size": 303564,
    }]


def test_county_category_stay_empty_when_site_id_and_name_do_not_both_match():
    detail = norm._sanitize_detail(_sample_detail())
    wrong_name = norm._row_from_detail(detail, {}, {"4295": {("another site", "Bong", "REGULAR")}})
    duplicate = norm._row_from_detail(detail, {}, {"4295": {
        ("gbarnga city", "Bong", "REGULAR"), ("gbarnga city", "Lofa", "ERA"),
    }})
    for row in (wrong_name, duplicate):
        assert row["county"] is None and row["category"] is None
        assert row["site_matched"] is False
        # 站点 ID 和站名仍来自 Punchlist 本身，不因目录未匹配而丢。
        assert row["site_id"] == "4295"


def test_multiple_check_items_stay_in_one_punchlist_row():
    raw = _sample_detail()
    second = dict(raw["relationEntities"][0], id=337504, remark="second snag")
    raw["relationEntities"].append(second)
    row = norm._row_from_detail(norm._sanitize_detail(raw), {}, _index())
    assert row["snag_description"] == "cabinet fan is not working\nsecond snag"
    assert row["row_key"] == "2798:punchlist"


@pytest.mark.parametrize("data,mime", [
    (b"\xff\xd8\xff\xe0demo", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\ndemo", "image/png"),
    (b"GIF89ademo", "image/gif"),
    (b"RIFF\x00\x00\x00\x00WEBPdemo", "image/webp"),
])
def test_photo_mime_is_detected_from_bytes(data, mime):
    assert svc._image_mime(data) == mime


def test_html_or_script_response_is_never_served_as_photo():
    assert svc._image_mime(b"<html><script>alert(1)</script></html>") is None
    assert svc._image_mime(b"") is None


def test_date_range_is_inclusive_utc_day():
    start, end, start_day, end_day = svc._range_ms("2026-12-01", "2026-12-15")
    assert datetime_from_ms(start).isoformat() == "2026-12-01T00:00:00+00:00"
    assert datetime_from_ms(end).isoformat() == "2026-12-15T23:59:59.999000+00:00"
    assert (start_day, end_day) == ("2026-12-01", "2026-12-15")


def datetime_from_ms(value):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def test_list_reads_all_short_pages_even_when_total_is_low_or_missing(monkeypatch):
    """上游 total 只作元数据，少报或缺失不能造成提前停止；分页按工单计数。"""
    source = [{"woId": str(i), "parentWoNum": f"PMT{i}"} for i in range(1200)]
    starts = []

    def fake_post(path, payload):
        start, length = payload["start"], payload["length"]
        starts.append(start)
        return {"result": source[start:start + length], "total": 10}

    svc._LIST_CACHE.clear()
    monkeypatch.setattr(svc, "_post_json", fake_post)
    rows, _reported, truncated = svc._get_list(1, 2)
    assert len(rows) == 1200 and [r["woId"] for r in rows] == [r["woId"] for r in source]
    assert starts == [0, 500, 1000]
    assert truncated is False


def test_raw_row_cap_sets_truncated_not_hidden_loss(monkeypatch):
    """5200 条原始行中每 50 条一条非 PMT；到 5000 上限必须告警，不能看过滤后数量猜。"""
    source = [
        {"woId": str(i), "parentWoNum": f"PMT{i}" if i % 50 else "OTHER"}
        for i in range(5200)
    ]

    def fake_post(path, payload):
        start, length = payload["start"], payload["length"]
        return {"result": source[start:start + length], "total": 5200}

    svc._LIST_CACHE.clear()
    monkeypatch.setattr(svc, "_post_json", fake_post)
    rows, total, truncated = svc._get_list(3, 4)
    assert len(rows) == 4900
    assert total == 5200 and truncated is True
    assert all(str(r["woId"]) != "5000" for r in rows)


def test_one_punchlist_with_many_relations_is_one_page_row(monkeypatch):
    """分页、总数与序号都以 Punchlist 工单为单位，不再被检查项放大。"""
    raw = _sample_detail()
    raw["relationEntities"].append(dict(raw["relationEntities"][0], id=337504, remark="second snag"))
    detail = norm._sanitize_detail(raw)
    support = {"woId": "2798", "parentWoNum": "PMT202606230162"}
    monkeypatch.setattr(svc, "_get_list", lambda start, end: ([support], 1, False))
    monkeypatch.setattr(svc, "_site_index", lambda: _index())
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id: detail)
    result = svc.list_site_snags("2026-12-01", "2026-12-15", page=1, page_size=20)
    assert result["total"] == 1 and len(result["rows"]) == 1
    assert result["rows"][0]["serial"] == 1
    assert result["rows"][0]["snag_description"] == "cabinet fan is not working\nsecond snag"


def test_detail_failure_uses_stable_warning_code_and_keeps_serial_gap(monkeypatch):
    """前端按稳定码翻译告警；坏一条明细不能伪装成整页无问题或重排剩余序号。"""
    detail = norm._sanitize_detail(_sample_detail())
    source = [{"woId": str(i), "parentWoNum": "PMT1"} for i in (1, 2, 3)]
    monkeypatch.setattr(svc, "_get_list", lambda start, end: (source, 3, False))
    monkeypatch.setattr(svc, "_site_index", lambda: {})
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id: (_ for _ in ()).throw(RuntimeError()) if str(wo_id) == "2" else detail)
    result = svc.list_site_snags("2026-12-01", "2026-12-15", page=1, page_size=20)
    assert result["total"] == 3 and result["meta"]["failed_details"] == 1
    assert [row["serial"] for row in result["rows"]] == [1, 3]
    assert "snag_detail_failed" in result["meta"]["warnings"]


def test_attachment_must_belong_to_verified_punchlist(monkeypatch):
    detail = norm._sanitize_detail(_sample_detail())
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id: detail)
    with pytest.raises(svc.SnagNotFoundError):
        svc.get_attachment(2798, "00000000-0000-0000-0000-000000000000")
    with pytest.raises(svc.SnagNotFoundError):
        svc.get_attachment(2798, "not-a-valid-id")


def test_attachment_returns_only_verified_image_bytes(monkeypatch):
    detail = norm._sanitize_detail(_sample_detail())
    valid_id = detail["attachments"][0]["id"]
    monkeypatch.setattr(svc, "_get_detail", lambda wo_id: detail)
    monkeypatch.setattr(svc, "_post_raw", lambda path, payload: ({}, b"\xff\xd8\xff\xe0jpeg"))
    content, mime = svc.get_attachment(2798, valid_id)
    assert content.startswith(b"\xff\xd8\xff") and mime == "image/jpeg"
    monkeypatch.setattr(svc, "_post_raw", lambda path, payload: ({}, b"<html>not an image</html>"))
    with pytest.raises(svc.SnagNotFoundError):
        svc.get_attachment(2798, valid_id)


def _list_index_raw(**overrides):
    row = {
        "woId": 2798, "woNum": "PL202612140024", "parentWoNum": "PMT202606230162",
        "assetId": "4295", "assetName": "Gbarnga City", "status": "WaitProcess",
        "createTime": 1797271099601, "plannedStartTime": 1797271099537,
        "remark": "cabinet fan is not working and it's heating", "contentId": "G.108",
        "contentName": "Cabinet Fans working Properly", "processRemark": "",
        "handlingResult": "", "processImplementationResult": "", "severity": "Major",
        "candidateOperatorRealName": "P:FE_FE_118,P:FE_MG_102",
    }
    row.update(overrides)
    return row


def test_search_index_maps_extended_list_fields_to_display_columns():
    row = norm._search_row(_list_index_raw(), _index())
    assert row["county"] == "Bong" and row["category"] == "REGULAR"
    assert row["site_name"] == "Gbarnga City" and row["pm_date"] == "2026-12-14"
    assert "cabinet fan is not working" in row["snag_description"]
    assert "G.108" in row["snag_description"] and "Cabinet Fans" in row["snag_description"]
    assert "PL202612140024" in row["work_order"] and "PMT202606230162" in row["work_order"]
    assert row["status"] == "WaitProcess"


def test_fuzzy_search_folds_case_accents_and_requires_all_terms():
    row = norm._search_row(_list_index_raw(
        assetName="Gbárnga City", remark="Café fan is heating",
    ), {"4295": {("gbárnga city", "Bong", "REGULAR")}})
    assert norm._fold_search("  Gbárnga  CAFÉ ") == "gbarnga cafe"
    assert norm._matches_search(row, "GBARNGA café") is True
    assert norm._matches_search(row, "gbarnga grounded") is False


def test_hidden_severity_and_detail_only_handler_names_are_not_search_claims():
    """界面未展示的 severity、需明细解析的真实姓名不能凭原始候选码假装可搜。"""
    row = norm._search_row(_list_index_raw(), _index())
    assert norm._matches_search(row, "Major") is False
    assert norm._matches_search(row, "Emmanuel Egbe") is False
    assert norm._matches_search(row, "FE_FE_118") is False
    assert norm._matches_search(row, "WaitProcess cabinet") is True


def test_column_filters_are_per_column_case_insensitive_contains():
    row = norm._search_row(_list_index_raw(), _index())
    assert norm._matches_search(row, "", {"county": "bO", "snag_description": "HEATING"}) is True
    assert norm._matches_search(row, "", {"status": "approve"}) is False
    assert norm._matches_search(row, "", {"county": "nimba"}) is False
    with pytest.raises(ValueError):
        norm._matches_search(row, "", {"raw_secret": "x"})


def test_search_filters_full_result_before_serial_and_pagination(monkeypatch):
    first = _list_index_raw()
    second = _list_index_raw(
        woId=2797, woNum="PL202612140023", remark="Node B not grounded",
        contentId="H.103", status="WaitApprove",
    )
    source = [first, second]
    requested = []

    def fake_detail(wo_id):
        requested.append(int(wo_id))
        raw = _sample_detail()
        raw["flowEntity"]["woId"] = int(wo_id)
        raw["flowEntity"]["woNum"] = f"PL-{wo_id}"
        return norm._sanitize_detail(raw)

    monkeypatch.setattr(svc, "_get_list", lambda start, end: (source, 2, False))
    monkeypatch.setattr(svc, "_site_index", lambda: _index())
    monkeypatch.setattr(svc, "_get_detail", fake_detail)
    found = svc.list_site_snags(
        "2026-12-01", "2026-12-15", page=1, page_size=1, q="NODE grounded",
    )
    assert found["total"] == 1 and found["meta"]["source_rows"] == 2
    assert found["meta"]["matched_rows"] == 1
    assert [row["serial"] for row in found["rows"]] == [1]
    assert requested == [2797]
    requested.clear()
    filtered = svc.list_site_snags(
        "2026-12-01", "2026-12-15", page=1, page_size=1, filters={"status": "approve"},
    )
    assert filtered["total"] == 1 and requested == [2797]
    assert filtered["rows"][0]["wo_num"] == "PL-2797"


def test_route_validates_column_filters_and_forwards_search(monkeypatch):
    from fastapi import HTTPException
    from backend.routers import pm_analysis as router

    captured = {}

    def fake_list(*args, **kwargs):
        captured.update(kwargs)
        return {"total": 0, "rows": []}

    monkeypatch.setattr(router.snags, "list_site_snags", fake_list)
    router.site_snags(
        start="2026-12-01", end="2026-12-15", page=1, page_size=20,
        plans="PMP1,PMP2", q=" grounded ", col_filters='{"county":" Nimba ","status":" "}',
    )
    assert captured["q"] == " grounded "
    assert captured["filters"] == {"county": "Nimba"}
    for bad in ("{", "[]", '{"raw_secret":"x"}', '{"county":1}', '{"county":"' + "x" * 201 + '"}'):
        with pytest.raises(HTTPException) as exc:
            router.site_snags(
                start="", end="", page=1, page_size=20, plans="", q="", col_filters=bad,
            )
        assert exc.value.status_code == 422
