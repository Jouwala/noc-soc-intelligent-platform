"""站点 PM Snag Tracker：锁住 Punchlist 字段语义、脱敏与照片类型边界。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.pm import pm_snag_service as svc  # noqa: E402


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


def test_relation_becomes_row_with_site_reference_and_no_invented_fields():
    detail = svc._sanitize_detail(_sample_detail())
    rows = svc._rows_from_detail(detail, {}, _index())
    assert len(rows) == 1
    row = rows[0]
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
    detail = svc._sanitize_detail(_sample_detail())
    wrong_name = svc._rows_from_detail(detail, {}, {"4295": {("another site", "Bong", "REGULAR")}})
    duplicate = svc._rows_from_detail(detail, {}, {"4295": {
        ("gbarnga city", "Bong", "REGULAR"), ("gbarnga city", "Lofa", "ERA"),
    }})
    for rows in (wrong_name, duplicate):
        assert rows[0]["county"] is None and rows[0]["category"] is None
        assert rows[0]["site_matched"] is False
        # 站点 ID 和站名仍来自 Punchlist 本身，不因目录未匹配而丢。
        assert rows[0]["site_id"] == "4295"


def test_multiple_check_items_each_become_an_issue_row():
    raw = _sample_detail()
    second = dict(raw["relationEntities"][0], id=337504, remark="second snag")
    raw["relationEntities"].append(second)
    rows = svc._rows_from_detail(svc._sanitize_detail(raw), {}, _index())
    assert [r["snag_description"] for r in rows] == ["cabinet fan is not working", "second snag"]
    assert len({r["row_key"] for r in rows}) == 2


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
