# -*- coding: utf-8 -*-
"""按设备台账的站点属性与容量列：10th Street 样例、方位角排序、缺数降级为 '-'。"""
from backend.services.ran_inventory import ran_inventory_site_capacity as cap


def test_format_2g_matches_10th_street_example():
    rows = [
        ("P-GSM900", 60, 4), ("P-GSM900", 140, 4), ("P-GSM900", 230, 4),
        ("DCS1800", 60, 3), ("DCS1800", 140, 3), ("DCS1800", 230, 3),
    ]
    assert cap.format_2g(rows) == "P4/4/4;D3/3/3"


def test_format_2g_sorts_by_azimuth_and_sums_same_sector():
    rows = [("DCS1800", 230, 2), ("P-GSM900", 140, 1), ("P-GSM900", 60, 2),
            ("P-GSM900", 60, 1)]
    assert cap.format_2g(rows) == "P3/1;D2"


def test_format_3g_counts_cells_per_sector_in_azimuth_order():
    rows = [("U2100", 230), ("U2100", 60), ("U2100", 60), ("U2100", 60),
            ("U900", 140), ("U900", 60)]
    assert cap.format_3g(rows) == "U900 1/1;U2100 3/1"


def test_format_freq_groups_by_frequency_and_drops_trailing_zero():
    rows = [(1832.2, 60), (801.0, 60), (2310.0, 100), (2310.0, 0)]
    assert cap.format_freq(rows) == "801 1;1832.2 1;2310 1/1"


def test_empty_inputs_return_empty_string():
    assert cap.format_2g([]) == ""
    assert cap.format_3g([]) == ""
    assert cap.format_freq([]) == ""


def test_enrich_fills_fields_and_uses_dash_when_missing(monkeypatch):
    monkeypatch.setattr(cap, "load_site_attributes", lambda: {"10THSTREET": "REGULAR"})
    monkeypatch.setattr(cap, "load_capacities", lambda: {
        "10THSTREET": {"cap2g": "P4/4/4;D3/3/3", "cap4g": "1815.1 1/1/1"},
    })
    payload = {"ne": [{"site": "10th Street"}, {"site": "Nowhere"}]}
    cap.enrich(payload)
    got, empty = payload["ne"]
    assert got["site_type"] == "REGULAR"
    assert got["cap2g"] == "P4/4/4;D3/3/3"
    assert got["cap3g"] == "-"
    assert got["cap4g"] == "1815.1 1/1/1"
    assert got["cap5g"] == "-"
    # 找不到的站点五个字段全部 '-'，不能写 0
    assert empty == {
        "site": "Nowhere", "site_type": "-", "cap2g": "-",
        "cap3g": "-", "cap4g": "-", "cap5g": "-",
    }


def test_enrich_degrades_to_dash_when_db_fails(monkeypatch):
    def boom():
        raise RuntimeError("pg down")

    monkeypatch.setattr(cap, "load_site_attributes", boom)
    monkeypatch.setattr(cap, "load_capacities", boom)
    payload = {"ne": [{"site": "10th Street"}]}
    cap.enrich(payload)  # 不抛异常
    assert payload["ne"][0]["site_type"] == "-"
    assert payload["ne"][0]["cap2g"] == "-"
    assert payload["ne"][0]["cap5g"] == "-"
