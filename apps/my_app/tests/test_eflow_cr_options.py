# -*- coding: utf-8 -*-
"""CR 类别编码 → 显示名的离线回归测试（不联网、不读生产库）。"""
from __future__ import annotations

from backend.services.eflow import eflow_cr_options as opt
from backend.services.eflow import eflow_data_mapper as mapper


def test_fallback_covers_current_categories_and_subcategories():
    assert opt.CR_CATEGORY_FALLBACK["1022006"] == "RAN"
    assert opt.CR_CATEGORY_FALLBACK["1022002"] == "CS Core"
    assert opt.CR_SUBCATEGORY_FALLBACK["1022604"] == "ZTE_BTS"
    assert opt.CR_SUBCATEGORY_FALLBACK["1022404"] == "ZXCTN 6120H-S"
    assert len(opt.CR_CATEGORY_FALLBACK) == 8
    assert len(opt.CR_SUBCATEGORY_FALLBACK) == 57


def test_parse_option_rows_normalises_display_whitespace():
    rows = opt.parse_option_rows([
        {"_id": "1022002", "Name": "CS Core "},
        {"_id": "1022401", "Name": " ZENIC ONE R22\n"},
        {"_id": "1022404", "Name": "ZXCTN\xa06120H-S"},
    ])
    assert rows == {
        "1022002": "CS Core",
        "1022401": "ZENIC ONE R22",
        "1022404": "ZXCTN 6120H-S",
    }


def test_load_merges_live_dictionary_and_keeps_fallback(monkeypatch):
    def fake_fetch(model, referer):
        assert referer
        if model == "ChangeCategory":
            return {"1022006": "RAN-LIVE", "1022999": "New Category"}
        return {"1022604": "ZTE_BTS-LIVE"}

    monkeypatch.setattr(opt, "_fetch_option_map", fake_fetch)
    maps = opt.load_cr_option_maps("https://example.invalid/")
    assert maps["changeCategory"]["1022006"] == "RAN-LIVE"
    assert maps["changeCategory"]["1022999"] == "New Category"
    assert maps["changeCategory"]["1022001"] == "VAS/OCS"
    assert maps["subCategory"]["1022604"] == "ZTE_BTS-LIVE"
    assert maps["subCategory"]["1022404"] == "ZXCTN 6120H-S"


def test_load_falls_back_when_upstream_dictionary_fails(monkeypatch):
    def boom(model, referer):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(opt, "_fetch_option_map", boom)
    maps = opt.load_cr_option_maps("https://example.invalid/")
    assert maps["changeCategory"]["1022006"] == "RAN"
    assert maps["subCategory"]["1022604"] == "ZTE_BTS"


def test_display_maps_codes_and_leaves_legacy_labels_readable():
    maps = {
        "changeCategory": dict(opt.CR_CATEGORY_FALLBACK),
        "subCategory": dict(opt.CR_SUBCATEGORY_FALLBACK),
    }
    assert opt.cr_option_display("changeCategory", "1022006", maps) == "RAN"
    assert opt.cr_option_display("subCategory", "1022604", maps) == "ZTE_BTS"
    # 旧导出/历史数据已经是显示名时不能二次改坏
    assert opt.cr_option_display("changeCategory", "CS Core ", maps) == "CS Core"
    assert opt.cr_option_display("subCategory", "ZXCTN\xa06120H-S", maps) == "ZXCTN 6120H-S"
    assert opt.cr_option_display("changeCategory", None, maps) == ""


def test_fetch_cr_via_list_writes_category_labels_not_codes(monkeypatch):
    raw_rows = [{
        "woNum": "CR-TEST-1",
        "status": "Closed",
        "changeCategory": "1022006",
        "subCategory": "1022604",
        "createTime": 1785950625715,
    }]
    monkeypatch.setattr(mapper, "fetch_paginated_data", lambda *a, **k: raw_rows)
    monkeypatch.setattr(mapper, "load_cr_option_maps", lambda referer: {
        "changeCategory": dict(opt.CR_CATEGORY_FALLBACK),
        "subCategory": dict(opt.CR_SUBCATEGORY_FALLBACK),
    })

    _label, rows = mapper._fetch_cr_via_list()
    assert rows[0]["Change Request Id"] == "CR-TEST-1"
    assert rows[0]["Status"] == "Closed"
    assert rows[0]["Change Category"] == "RAN"
    assert rows[0]["Sub Category"] == "ZTE_BTS"
