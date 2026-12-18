# -*- coding: utf-8 -*-
"""2G/3G 旧原始表 → 归一化表的纯函数测试（不触网、不碰库）。

2026-12-18 线上故障：库里两张 2G/3G 表是早期脚本按 Excel 原始表头建的
（`siteid` / `latitude` / `azimuth` …），而任务代码读 `enodeb_id` / `site_lat`。
`ngi_schema_repair` 负责把旧行用与人工导入相同的归一化逻辑搬进新表。
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.ngi_data import ngi_schema_repair as repair  # noqa: E402

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)

OLD_2G = {
    "networkno": 1, "bscid": 1, "siteid": 1003, "cellid": 1, "directionid": 1,
    "sitename": "Sigma", "cellname": "Sigma-S1", "cluster": "Cluster5", "gu900": None,
    "mcc": 618, "mnc": 7, "lac": 20, "ci": 10031, "bsic": 42, "bcch": 45,
    "tch": "22,49,51", "trxnumber": 4, "cellula_type": "Macro Cell",
    "frequency_band": "P-GSM900", "longitude": -10.79494, "latitude": 6.33509,
    "antenna_height": 27.5, "antenna_azimuth": 55, "antenna_downtilt": 3.0,
    "dirlongitude": -10.79494, "dirlatitude": 6.33509,
    "_source_file": "ngi_2g_cells.xlsx", "_import_time": "2026-12-07T10:21:49",
}

OLD_3G = {
    "rncid": 103, "nodebname": "10th Street", "nodebid": 3300, "sectorid": 1,
    "cellid": 33001, "cluster": "Cluster2", "status": "on air",
    "cellname": "10th Street-S1", "lac": 10006, "sacpc": 33001, "rac": 50,
    "psc": 461, "nodeblon": -10.78389, "nodeblat": 6.293189,
    "celllon": -10.78389, "celllat": 6.293189, "azimuth": 60,
    "antheight": 30.0, "mtilt": 5.0, "etilt": 8.0, "scenariotype": "Default Scene",
    "uuarfcn": 9613, "duarfcn": 10563, "band": "U2100",
    "_source_file": "ngi_3g_cells.xlsx", "_import_time": "2026-12-07T10:22:36",
}


def test_classify_only_touches_recognized_legacy_shape():
    assert repair.classify_table("2G", set()) == "missing"
    assert repair.classify_table("2G", {"cell_uid", "enodeb_id"}) == "current"
    assert repair.classify_table("2G", set(OLD_2G)) == "legacy"
    assert repair.classify_table("3G", set(OLD_3G)) == "legacy"
    try:
        repair.classify_table("2G", {"foo", "bar"})
    except RuntimeError as e:
        assert "无法识别" in str(e)
    else:
        raise AssertionError("未知表形状必须报错，不能猜着改")


def test_legacy_2g_row_becomes_normalized_record_with_trxnumber():
    rec = repair.records_from_legacy("2G", [OLD_2G], NOW)[0]
    assert rec["cell_uid"] == "2G:1003:1"
    assert rec["enodeb_id"] == "1003" and rec["enodeb_name"] == "Sigma"
    assert rec["cell_name"] == "Sigma-S1" and rec["sector_id"] == 1
    assert rec["pci"] == 42 and rec["tac"] == "20"
    assert rec["dl_center_freq"] == 900.0 and rec["dl_earfcn"] == "45"
    assert rec["band_indicator"] == "P-GSM900"
    assert rec["azimuth"] == 55.0 and rec["height_m"] == 27.5
    assert rec["site_lat"] == 6.33509 and rec["site_lon"] == -10.79494
    assert rec["cell_lat"] == 6.33509 and rec["cell_lon"] == -10.79494
    assert rec["active"] == "on air" and rec["cover_type"] == "Macro Cell"
    assert rec["trxnumber"] == 4.0
    assert rec["snapshot_date"] == NOW.date()
    # 未建列的原始字段仍保留在 raw_json（键名用 Excel 表头）
    import json

    raw = json.loads(rec["raw_json"])
    assert raw["Cluster"] == "Cluster5" and raw["MCC"] == "618"


def test_legacy_3g_row_becomes_normalized_record():
    rec = repair.records_from_legacy("3G", [OLD_3G], NOW)[0]
    assert rec["cell_uid"] == "3G:3300:33001"
    assert rec["enodeb_id"] == "3300" and rec["enodeb_name"] == "10th Street"
    assert rec["cell_name"] == "10th Street-S1" and rec["sector_id"] == 1
    assert rec["pci"] == 461 and rec["tac"] == "10006"
    assert rec["dl_center_freq"] == 2112.6 and rec["dl_earfcn"] == "10563"
    assert rec["band_indicator"] == "U2100"
    assert rec["azimuth"] == 60.0 and rec["height_m"] == 30.0
    assert rec["site_lat"] == 6.293189 and rec["site_lon"] == -10.78389
    assert rec["cell_lat"] == 6.293189 and rec["cell_lon"] == -10.78389
    assert rec["active"] == "on air" and rec["cover_type"] == "Default Scene"


def test_legacy_3g_missing_cell_coord_falls_back_to_nodeb():
    old = {**OLD_3G, "celllon": None, "celllat": None}
    rec = repair.records_from_legacy("3G", [old], NOW)[0]
    assert rec["cell_lat"] == 6.293189 and rec["cell_lon"] == -10.78389


CHECKS = [
    test_classify_only_touches_recognized_legacy_shape,
    test_legacy_2g_row_becomes_normalized_record_with_trxnumber,
    test_legacy_3g_row_becomes_normalized_record,
    test_legacy_3g_missing_cell_coord_falls_back_to_nodeb,
]


if __name__ == "__main__":
    passed = failed = 0
    for fn in CHECKS:
        try:
            fn()
        except AssertionError as e:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[ERROR] {fn.__name__}: {type(e).__name__}: {e}")
        else:
            passed += 1
            print(f"[PASS] {fn.__name__}")
    print(f"\nPASS={passed} FAIL={failed}")
    sys.exit(1 if failed else 0)
