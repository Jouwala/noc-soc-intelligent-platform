# -*- coding: utf-8 -*-
"""DWDM 光功率采集与拓扑读端之间的契约守卫。

覆盖三件容易「改了一边、另一边静默失效」的事：

1. 保存查询定义 → `POST /current` 请求体：`items` / `gr` / `uilocations` / `reslocation`
   必须原样带过去（漏了就会查成全网或空集，而不是报错）；
2. 采集端写的 `Counter` 显示名必须正好是 `topo_optical._COUNTER_FIELD` 的键
   （写 `C047…` ID 的话读端会当未知计数器全部跳过，页面仍显示无数据）；
3. `(Incomplete)` 值不能当 -60 dBm 上色（UME 用这个后缀表示「值还不完整」）。
"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.services.ipran_topo import dwdm_power, layers, topo_optical  # noqa: E402


def test_definition_payload_keeps_saved_query_scope():
    definition = {
        "id": "cid",
        "motid": "BNOTN.PMP",
        "nfctid": "bn.me.ZXONE.9700",
        "querycondition": {
            "filterlayer": "bnctp",
            "gr": 900,
            "items": ["C047010001", "C047010257"],
            "uilocations": [{"id": "u1", "haslogicmoc": False}],
        },
        "reslocation": [{"id": "r1", "displayName": "EONA1820[0-3-6]"}],
    }
    p = dwdm_power._definition_payload(definition)
    assert p["id"] == "cid"
    assert p["motid"] == "BNOTN.PMP"
    assert p["nfctid"] == "bn.me.ZXONE.9700"
    assert p["filterlayer"] == "bnctp"
    assert p["gr"] == "900"
    assert p["items"] == ["C047010001", "C047010257"]
    assert p["uilocations"] == [{"id": "u1", "haslogicmoc": False}]
    assert p["reslocation"] == [{"id": "r1", "displayName": "EONA1820[0-3-6]"}]


def test_counter_names_are_the_reader_contract():
    """采集端写的 Counter 必须是读端认识的显示名（不是 C047… ID）。"""
    assert set(dwdm_power.COUNTER_NAMES.values()) <= set(topo_optical._COUNTER_FIELD)
    assert dwdm_power.TABLE == topo_optical._sync_table_name("dwdm")


def test_expand_locations_adds_same_shelf_partner_boards():
    """板卡位置扩同 shelf slot±2；带 PTP 的端口级位置保持原样。"""
    uid = "me$ME{me},EQ={/r=0/sh=1/sl=8}"
    ptp = "me$ME{me},EQ={/r=0/sh=1/sl=8},PTP={/p=401_1}"
    out = dwdm_power.expand_locations([
        {"id": uid, "haslogicmoc": False},
        {"id": ptp, "haslogicmoc": False},
    ])
    ids = [u["id"] for u in out]
    assert uid in ids and ptp in ids
    assert "me$ME{me},EQ={/r=0/sh=1/sl=6}" in ids
    assert "me$ME{me},EQ={/r=0/sh=1/sl=10}" in ids
    # PTP 条目不能再扩出别的端口
    assert len([i for i in ids if i.startswith(ptp)]) == 1


def test_to_eav_rows_keeps_only_line_side_ports():
    columns = [
        {"id": "collecttime"}, {"id": "gr"}, {"id": "me"}, {"id": "ipAddress"},
        {"id": "mo"}, {"id": "C047010001"}, {"id": "C047010257"},
    ]
    rows = [
        # 收光端口
        {"values": ["00:10:40", "15 minutes", "ODC", "192.10.55.1",
                    "SEOBA2220[0-2-4]-OMS_CTP_So:1(IN)", "", "-13.81"]},
        # 发光端口
        {"values": ["00:10:40", "15 minutes", "ODC", "192.10.55.1",
                    "SEOBA2220[0-2-4]-OTS_TTP_So:1(OUT)", "6.37", ""]},
        # 不完整值：原样入库，由读端识别后跳过（不能在这里改写成 -60）
        {"values": ["00:10:40", "15 minutes", "Tokadeh", "192.10.106.1",
                    "EONA3120[0-2-6]-OTS_TTP_Si:1(IN)", "", "-60.00(Incomplete)"]},
        # 两个方向都没有值：不产生行
        {"values": ["00:10:40", "15 minutes", "RIA", "192.10.66.1",
                    "EONA2520[0-3-6]-Inside_In:1(DCM1)", "", ""]},
        # 缺 ME：跳过
        {"values": ["00:10:40", "15 minutes", "", "", "X", "1", ""]},
    ]
    headers, data = dwdm_power.to_eav_rows(rows, columns, "2026-12-08 11:19:00")
    assert headers == ["Begin Time", "ME", "Measure Object", "Counter", "Counter Value"]
    # OMS / Inside 行被过滤；只留两条 OTS 线路端口（含 Incomplete 原样入库）
    assert len(data) == 2
    assert data[0][2] == "SEOBA2220[0-2-4]-OTS_TTP_So:1(OUT)"
    assert data[0][3] == "Output Optical Power (dBm)"
    assert data[1][2] == "EONA3120[0-2-6]-OTS_TTP_Si:1(IN)"
    assert data[1][4] == "-60.00(Incomplete)"


def test_read_table_skips_incomplete_values():
    """`-60.00(Incomplete)` 读成「没有数据」，而不是最差收光。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        'CREATE TABLE "T" ("Begin Time" TEXT, "ME" TEXT, "Measure Object" TEXT, '
        '"Counter" TEXT, "Counter Value" TEXT)')
    conn.executemany(
        'INSERT INTO "T" VALUES (?,?,?,?,?)',
        [
            ("2026-12-08 11:19:00", "Tokadeh", "P1",
             "Input Optical Power(dBm)", "-60.00(Incomplete)"),
            ("2026-12-08 11:19:00", "Tokadeh", "P2",
             "Input Optical Power(dBm)", "-14.90"),
            ("2026-12-08 11:19:00", "Tokadeh", "P2",
             "Output Optical Power (dBm)", "8.26"),
        ])
    snap = topo_optical._read_table(conn, "T")
    conn.close()
    assert ("tokadeh", "p1") not in snap["rows"]
    assert snap["rows"][("tokadeh", "p2")] == {
        "out": 8.26, "in": -14.9, "inMin": None, "port": "P2"}
    assert snap["sampledAt"] == "2026-12-08 11:19:00"
    assert snap["meCount"] == 1


def test_dwdm_reverse_direction_is_inferred_by_partner_board():
    """DWDM 单向 span 的反向方向：同 ME 同 shelf 伙伴板卡配对，并标 inferred。"""
    snap_rows = {}

    def put(me, mo, out=None, in_=None):
        snap_rows[(me.lower(), mo.lower())] = {
            "out": out, "in": in_, "inMin": None, "port": mo}

    # 正向：A SEOBA[0-1-8] OUT -> B EONA[0-2-6] IN
    put("A", "SEOBA2220[0-1-8]-OTS_TTP_So:1(OUT)", out=11.3)
    put("B", "EONA3120[0-2-6]-OTS_TTP_Si:1(IN)", in_=-21.3)
    # 反向：B SEOBA[0-2-8] OUT -> A EONA[0-1-6] IN（同 shelf 的伙伴板卡）
    put("B", "SEOBA2220[0-2-8]-OTS_TTP_So:1(OUT)", out=7.2)
    put("A", "EONA3120[0-1-6]-OTS_TTP_Si:1(IN)", in_=-28.3)
    edge = {
        "s": "a", "t": "b",
        "ports": ["A-SEOBA2220[0-1-8]-OTS_TTP_So:1(OUT)_"
                  "B-EONA3120[0-2-6]-OTS_TTP_Si:1(IN)"],
    }
    stats = topo_optical.annotate(
        [edge], {"a": "A", "b": "B"}, {"rows": snap_rows}, layers.LAYERS["dwdm"])
    assert stats["inferredLinks"] == 1
    assert len(edge["opticalPorts"]) == 4
    rev = [p for p in edge["opticalPorts"] if p.get("inferred")]
    assert len(rev) == 2
    assert any(p["outDbm"] == 7.2 and p["peerInDbm"] == -28.3 for p in rev)
    assert edge["rxDbm"] == -28.3
    assert edge["lossDb"] == 35.5


if __name__ == "__main__":
    test_definition_payload_keeps_saved_query_scope()
    test_counter_names_are_the_reader_contract()
    test_expand_locations_adds_same_shelf_partner_boards()
    test_to_eav_rows_keeps_only_line_side_ports()
    test_read_table_skips_incomplete_values()
    test_dwdm_reverse_direction_is_inferred_by_partner_board()
    print("PASS=6 FAIL=0")
