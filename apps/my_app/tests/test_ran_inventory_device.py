# -*- coding: utf-8 -*-
"""按设备拆列：三类都取 vendorunittypename，板卡 / 射频 / 天馈互不混列。"""
from datetime import date

from backend.services.ran_inventory.ran_inventory_service import _aggregate


def _ne(uid, name, online=True):
    return {
        "id": uid,
        "connectionState": "1" if online else "0",
        "name": name,
        "nbiId": uid,
    }


def _unit(uid, family, variant, unit_type="pack"):
    return {
        "neuuid": uid,
        "inventoryunittype": unit_type,
        "packfunction": family,
        "vendorunittypename": variant,
        "inventorystatus": "1",
    }


def test_device_columns_use_variant_and_keep_categories_apart():
    hw = [
        _unit("a", "VBP", "VBPe3p"),
        _unit("a", "VBP", "VBPe3p"),
        _unit("a", "VSW", "VSWd1"),
        _unit("a", "R9242E", "R9242E M8090", unit_type="RRU"),
        _unit("a", "RETC", "AIMM20M11S0v03", unit_type="antenna"),
        _unit("b", "VBP", ""),
        _unit("c", "VBP", "VBPe3p"),
    ]
    ne = [_ne("a", "SiteA"), _ne("b", "SiteB"), _ne("c", "Off", online=False)]
    payload, _ = _aggregate(hw, [], [], ne, today=date(2026, 12, 3))

    defs = payload["device_defs"]
    by_name = {d["name"]: d for d in defs}
    # 列名是细型号，cat 决定挂在哪一组
    assert by_name["VBPe3p"]["cat"] == "pack"
    assert by_name["VSWd1"]["cat"] == "pack"
    assert by_name["R9242E M8090"]["cat"] == "RRU"
    assert by_name["AIMM20M11S0v03"]["cat"] == "antenna"
    assert by_name["VBPe3p"]["n"] == 2
    # 细型号空时回退采购族，避免这台设备从列里消失
    assert by_name["VBP"]["cat"] == "pack"

    by_id = {r["id"]: r for r in payload["ne"]}
    assert "c" not in by_id

    def counts_of(row):
        return {defs[i]["name"]: n for i, n in row["dc"]}

    assert counts_of(by_id["a"]) == {
        "VBPe3p": 2,
        "VSWd1": 1,
        "R9242E M8090": 1,
        "AIMM20M11S0v03": 1,
    }
    assert counts_of(by_id["b"]) == {"VBP": 1}
