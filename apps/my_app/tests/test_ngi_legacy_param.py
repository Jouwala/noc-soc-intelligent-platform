# -*- coding: utf-8 -*-
"""2G（GSM）/ 3G（WCDMA）工参导入的单测。

## 为什么要有这组用例

这几件事错了都不报错、只是数据静默变脏：

1. **频点/频段分组**：2G 按 900 / 1800 频段分组（BCCH 有 73 个信道，按信道分色图例会
   变成 73 行），3G 的 `DUARFCN` 是信道号、不是 MHz。分错了，图例颜色/半径就错了，
   用户看不出来但报表口径已经错了。
2. **坐标回退**：3G 有小区只有站点坐标、没有小区坐标（实测 1 行 `CellLON` 为空），
   必须退回 `NodeBLON`，否则该小区被前端静默跳过。
3. **表头位置**：2G/3G 是 1 行表头（与 NGI 的 3 行模板不同）。把表头当数据或反过来，
   都会静默产出脏数据。
4. **DDL 与字段映射同步**：`ngi_store.DDL` 与 `G2_FIELDS` / `G3_FIELDS` 是手写的，
   漂移时 PG 报错要到导入时才看得见。

不触网、不碰库：xlsx 现造在临时目录，PG 只比对 DDL 文本与字段元组。

运行：
    cd D:/02_olbr_portal/apps/my_app
    python tests/test_ngi_legacy_param.py
"""
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from backend.services.ngi_data import ngi_legacy_import as legacy  # noqa: E402
from backend.services.ngi_data import ngi_param, ngi_store  # noqa: E402


# ────────────────────────── 频点换算 ──────────────────────────
def test_gsm_band_frequency():
    """2G 按 900 / 1800 频段分组（不按 73 个 BCCH 分色）；未知频段返回 None。"""
    assert legacy.gsm_band_mhz("P-GSM900") == 900.0
    assert legacy.gsm_band_mhz("DCS1800") == 1800.0
    assert legacy.gsm_band_mhz("E-GSM900") == 900.0
    assert legacy.gsm_band_mhz(None) is None
    assert legacy.gsm_band_mhz("U2100") is None


def test_umts_dl_frequency():
    """U2100 / U900 下行 UARFCN 换算；用下行信道而不是 UUARFCN（相差 950）。"""
    assert legacy.umts_dl_mhz("U2100", 10563) == 2112.6
    assert legacy.umts_dl_mhz("U900", 3016) == 940.8
    assert legacy.umts_dl_mhz("U2100", 9613) is None     # 上行信道不在下行范围
    assert legacy.umts_dl_mhz("U2100", None) is None
    assert legacy.umts_dl_mhz(None, 10563) is None


# ────────────────────────── 造工作簿 ──────────────────────────
G2_HEADER = ["SiteID", "SiteName", "CellID", "CellName", "DirectionID", "BSIC", "LAC",
             "BCCH", "Frequency Band", "longitude", "Latitude", "Dirlongitude",
             "DirLatitude", "Antenna Azimuth", "Antenna Height", "Antenna Downtilt",
             "Cellula Type", "TrxNumber", "Equipment Vender"]
G2_ROW = [1003, "Sigma", 1, "Sigma-S1", 1, 42, 20, 45, "P-GSM900",
          -10.79494, 6.33509, -10.79494, 6.33509, 55, 27.5, 3, "Macro Cell", 4, ""]

G3_HEADER = ["NodeBID", "NodeBNAME", "CellID", "CellName", "SectorID", "PSC", "LAC",
             "NodeBLAT", "NodeBLON", "CellLAT", "CellLON", "Azimuth", "DUARFCN",
             "BAND", "ANTHeight", "MTILT", "ETILT", "STATUS", "ScenarioType"]
# 第 2 行故意把 CellLON 留空：必须回退到 NodeBLON
G3_ROWS = [
    [3300, "10th Street", 33001, "10th Street-S1", 1, 461, 10006,
     6.293189, -10.78389, 6.293189, -10.78389, 60, 10563, "U2100", 30, 5, 8, "on air", "Default Scene"],
    [3752, "Buchanan", 37521, "Buchanan-S1", 1, 34, 10007,
     7.22771, -9.12345, 7.22771, None, 60, 3016, "U900", 30, 4, 6, "on air", "Default Scene"],
]


def _write_xlsx(path: Path, sheet: str, header: list, rows: list) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(header)
    for row in rows:
        ws.append(row)
    wb.save(path)


def test_read_workbook_header_row_one_and_required_columns():
    """2G/3G 的表头在第 1 行；缺必需列时明确报错，而不是静默写脏数据。"""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ngi_2g_cells.xlsx"
        _write_xlsx(p, "Project Parameters", G2_HEADER, [G2_ROW])
        rows, stats = legacy.read_workbook(p, "2G")
        assert len(rows) == 1 and stats["header_row"] == 1
        assert rows[0]["CellName"] == "Sigma-S1"

        bad = [h for h in G2_HEADER if h != "BCCH"]
        p2 = Path(d) / "bad.xlsx"
        _write_xlsx(p2, "Project Parameters", bad, [G2_ROW])
        try:
            legacy.read_workbook(p2, "2G")
        except RuntimeError as e:
            assert "BCCH" in str(e)
        else:
            raise AssertionError("缺列时 read_workbook 应该抛 RuntimeError")


# ────────────────────────── 归一与坐标回退 ──────────────────────────
def test_normalize_2g_sets_freq_uid_and_coords():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ngi_2g_cells.xlsx"
        _write_xlsx(p, "Project Parameters", G2_HEADER, [G2_ROW])
        rows, _ = legacy.read_workbook(p, "2G")
    rows = legacy.normalize_rows("2G", rows)
    r = rows[0]
    assert r["_rat"] == "2G" and r["_active"] == "on air"
    assert r["_freq"] == 900.0
    assert r["_cell_lat"] == 6.33509 and r["_cell_lon"] == -10.79494
    assert ngi_param.normalize_uid("2G", r) == "2G:1003:1"


def test_normalize_3g_falls_back_to_nodeb_coordinates():
    """3G 小区缺 CellLON 时退回 NodeBLON（前端只认 cell_lat/lon，缺了会被跳过）。"""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ngi_3g_cells.xlsx"
        _write_xlsx(p, "WCDMA Project Parameters", G3_HEADER, G3_ROWS)
        rows, _ = legacy.read_workbook(p, "3G")
    rows = legacy.normalize_rows("3G", rows)
    assert rows[1]["_cell_lon"] == -9.12345, rows[1]
    assert rows[1]["_freq"] == 940.8
    assert ngi_param.normalize_uid("3G", rows[1]) == "3G:3752:37521"


def test_normalize_param_records_maps_common_columns():
    """入库记录必须落成前端共用的列名（enodeb_id / cell_name / azimuth …）。"""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ngi_3g_cells.xlsx"
        _write_xlsx(p, "WCDMA Project Parameters", G3_HEADER, G3_ROWS)
        rows, _ = legacy.read_workbook(p, "3G")
    rows = legacy.normalize_rows("3G", rows)
    recs = ngi_store.normalize_param_records(
        "3G", rows, date(2026, 12, 2), datetime(2026, 12, 2, tzinfo=timezone.utc))
    r = recs[0]
    assert r["enodeb_id"] == "3300"
    assert r["enodeb_name"] == "10th Street"
    assert r["cell_name"] == "10th Street-S1"
    assert r["sector_id"] == 1
    assert r["pci"] == 461
    assert r["dl_center_freq"] == 2112.6
    assert r["dl_earfcn"] == "10563"
    assert r["azimuth"] == 60
    assert r["cell_lat"] == 6.293189 and r["cell_lon"] == -10.78389
    assert r["active"] == "on air"


# ────────────────────────── DDL 与字段映射一致 ──────────────────────────
def test_ddl_covers_2g_3g_fields():
    ddl = ngi_store.DDL
    for table, fields in ((ngi_store.G2_TABLE, ngi_store.G2_FIELDS),
                          (ngi_store.G3_TABLE, ngi_store.G3_FIELDS)):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in ddl, table
        for col, _header, _kind in fields:
            assert col in ddl, f"{table} 的 DDL 缺列 {col}"
        assert "PRIMARY KEY (cell_uid)" in ddl


def test_field_sets_use_common_columns():
    """2G/3G 的列名必须与 LTE 共用的 COLUMNS 对齐，否则前端解包取不到值。"""
    from backend.services.ngi_data.ngi_cell_api import COLUMNS

    common = set(COLUMNS) - {"cell_uid"}
    for rat in ("2G", "3G"):
        cols = {c for c, _h, _k in ngi_store._FIELD_SETS[rat][1]}
        cols.discard("rat")  # rat 是入库附加列，不在前端 COLUMNS 里
        # 前端合同必须被完整覆盖；2G 额外保留一个只供资产台账容量列使用的 trxnumber。
        assert common <= cols, (rat, sorted(common - cols))
        extra = cols - common
        assert extra <= {"trxnumber"} and (rat != "3G" or not extra), (rat, sorted(extra))


def test_normalize_2g_records_keep_trxnumber_for_capacity():
    """2G Capacity 依赖 TrxNumber；它必须作为专用列入库，不能只在 raw_json 里找。"""
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "ngi_2g_cells.xlsx"
        _write_xlsx(p, "Project Parameters", G2_HEADER, [G2_ROW])
        rows, _ = legacy.read_workbook(p, "2G")
    rows = legacy.normalize_rows("2G", rows)
    recs = ngi_store.normalize_param_records(
        "2G", rows, date(2026, 12, 2), datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert recs[0]["trxnumber"] == 4.0


def test_g2_ddl_has_trxnumber_upgrade_column():
    """已存在的归一化 2G 表也要有升级路径，否则老表仍无 trxnumber。"""
    assert "ADD COLUMN IF NOT EXISTS trxnumber" in ngi_store.DDL


CHECKS = [
    test_gsm_band_frequency,
    test_umts_dl_frequency,
    test_read_workbook_header_row_one_and_required_columns,
    test_normalize_2g_sets_freq_uid_and_coords,
    test_normalize_3g_falls_back_to_nodeb_coordinates,
    test_normalize_param_records_maps_common_columns,
    test_ddl_covers_2g_3g_fields,
    test_field_sets_use_common_columns,
    test_normalize_2g_records_keep_trxnumber_for_capacity,
    test_g2_ddl_has_trxnumber_upgrade_column,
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
