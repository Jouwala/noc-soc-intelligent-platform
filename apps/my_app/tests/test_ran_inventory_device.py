# -*- coding: utf-8 -*-
"""按设备拆列 + 状态分组：三类都取 vendorunittypename，online / disconnect 分别汇总。"""
from datetime import date

from backend.services.ran_inventory.ran_inventory_device_mail import (
    _online_payload, _summary, name_is_bp,
)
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
    # 字典覆盖全部状态（含 disconnect），否则离线行会显示成 #下标
    assert by_name["VBPe3p"]["n"] == 3
    # 细型号空时回退采购族，避免这台设备从列里消失
    assert by_name["VBP"]["cat"] == "pack"

    by_id = {r["id"]: r for r in payload["ne"]}
    assert by_id["a"]["state"] == "online"
    assert by_id["c"]["state"] == "disconnect"

    def counts_of(row):
        return {defs[i]["name"]: n for i, n in row["dc"]}

    assert counts_of(by_id["a"]) == {
        "VBPe3p": 2,
        "VSWd1": 1,
        "R9242E M8090": 1,
        "AIMM20M11S0v03": 1,
    }
    assert counts_of(by_id["b"]) == {"VBP": 1}
    assert counts_of(by_id["c"]) == {"VBPe3p": 1}

    # 状态卡片/图表用的三套汇总：online、disconnect 各自独立，all 是两者之和
    scopes = payload["scopes"]
    assert scopes["online"]["counts"]["ne"] == 2
    assert scopes["online"]["counts"]["hw"] == 6
    assert scopes["disconnect"]["counts"]["ne"] == 1
    assert scopes["disconnect"]["counts"]["hw"] == 1
    assert scopes["all"]["counts"]["ne"] == 3
    assert scopes["all"]["counts"]["hw"] == 7
    assert payload["counts"] == {"ne_total": 3, "ne_online": 2, "ne_offline": 1}


def test_state_scopes_split_sw_opt_and_keep_disconnect_detail():
    hw = [_unit("a", "VBP", "VBPe3p"), _unit("b", "VSW", "VSWd1")]
    sw = [
        {"neuuid": "a", "pkgtype": "patchPackage", "pkgver": "P1",
         "mainpkgver": "M1", "swstatus": "2", "timeofactivation": "2026-01-01"},
        {"neuuid": "b", "pkgtype": "versionPackage", "pkgver": "V2",
         "mainpkgver": "M2", "swstatus": "2", "timeofactivation": "2026-01-02"},
    ]
    opt = [
        {"neuuid": "a", "vendorname": "V1", "inventorystatus": "1"},
        {"neuuid": "b", "vendorname": "V2", "inventorystatus": "2"},
    ]
    ne = [_ne("a", "SiteA"), _ne("b", "SiteB", online=False)]
    payload, detail = _aggregate(hw, sw, opt, ne, today=date(2026, 12, 3))

    online = payload["scopes"]["online"]
    offline = payload["scopes"]["disconnect"]
    both = payload["scopes"]["all"]
    assert online["counts"] == {
        "ne": 1, "sites": 1, "hw": 1, "sw": 1, "opt": 1,
        "hw_bad": 0, "opt_bad": 0, "patch_total": 1, "patch_ne": 1,
        "avg_age": None, "old_ne": 0,
    }
    assert offline["counts"]["ne"] == 1
    assert offline["counts"]["sw"] == 1 and offline["counts"]["opt"] == 1
    assert offline["counts"]["patch_total"] == 0
    assert both["counts"]["hw"] == 2 and both["counts"]["sw"] == 2
    assert both["counts"]["patch_total"] == 1
    assert online["opt_vendors"] == [{"name": "V1", "n": 1}]
    assert offline["opt_vendors"] == [{"name": "V2", "n": 1}]

    # 下钻明细也保留 disconnect 网元的记录
    assert detail["hw"]["b"][0]["mt"] == "VSWd1"
    assert detail["sw"]["b"][0]["t"] == "versionPackage"
    assert detail["opt"]["b"][0]["v"] == "V2"


def test_mail_payload_keeps_only_online_rows():
    payload = {
        "snapshot": "s",
        "device_defs": [],
        "ne": [
            {"id": "a", "state": "online"},
            {"id": "b", "state": "disconnect"},
        ],
    }
    out = _online_payload(payload)
    assert [r["id"] for r in out["ne"]] == ["a"]
    # 原 payload 不被就地修改
    assert [r["id"] for r in payload["ne"]] == ["a", "b"]


def test_bp_column_keeps_only_names_containing_bp():
    """与页面 BP / BBU Other 同一口径：名字含 BP 进 BP，其余板卡进 BBU Other。"""
    defs = [
        {"cat": "pack", "name": "VBPe3p"},
        {"cat": "pack", "name": "VSWd1"},
        {"cat": "pack", "name": "UBPG3"},
        {"cat": "pack", "name": "vbpd0"},
        {"cat": "RRU", "name": "R9264 M1821"},
    ]
    dm = {0: 1, 1: 1, 2: 2, 3: 1, 4: 3}
    assert name_is_bp("VBPe3p") and name_is_bp("ubpg3")
    assert not name_is_bp("VSWd1")
    assert not name_is_bp("ZXSDR PB1120A")
    assert _summary(dm, defs, "pack", "bp") == "2*UBPG3+1*VBPe3p+1*vbpd0"
    assert _summary(dm, defs, "pack", "other") == "1*VSWd1"
    assert _summary(dm, defs, "RRU") == "3*R9264 M1821"
