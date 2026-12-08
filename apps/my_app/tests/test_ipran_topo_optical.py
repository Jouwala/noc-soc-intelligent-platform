# -*- coding: utf-8 -*-
"""拓扑光功率贴图与导入器的测试（不连生产库、不连 UME）。

链路名用 `test_ipran_topo_traffic.py` 里那批 2026-11-19 生产真名，保证
同一个解析器在两处叠加链路上口径一致。导入器用一个临时 sqlite 库跑完整
「建表 → 写 → 再写一遍」流程，验证幂等。
"""
import sqlite3

import openpyxl

from backend.services.ipran_topo import layers, topo_optical as opt
from backend.services.ipran_topo import optical_import as imp

SPEC = layers.LAYERS["ipran"]

LINK_KPI = ("M6K_2s16_LBS_UPE59-RPN-02CG-H-VIRTUAL[0-0-7-0]-100GE:1_"
            "M6K_2s16_Nigeria_House_UPE97-RPN-02CG-H-VIRTUAL[0-0-3-0]-100GE:2")
LEFT = "M6K_2s16_LBS_UPE59"
RIGHT = "M6K_2s16_Nigeria_House_UPE97"
LEFT_PORT = "RPN-02CG-H-VIRTUAL[0-0-7-0]-100GE:1"
RIGHT_PORT = "RPN-02CG-H-VIRTUAL[0-0-3-0]-100GE:2"


def _edge(ports, s="a", t="b"):
    return {"s": s, "t": t, "n": len(ports), "gb": 100, "down": 0,
            "crit": 0, "major": 0, "ports": list(ports)}


def _snap(rows):
    return {"rows": rows}


def test_annotate_takes_worst_rx_and_worst_loss_across_both_ends():
    edge = _edge([LINK_KPI])
    snapshot = _snap({
        (LEFT.lower(), LEFT_PORT.lower()): {"out": 0.5, "in": -5.0, "inMin": -9.0},
        (RIGHT.lower(), RIGHT_PORT.lower()): {"out": 1.2, "in": -7.5, "inMin": -12.0},
    })
    stats = opt.annotate([edge], {"a": LEFT, "b": RIGHT}, snapshot, SPEC)

    assert stats["matchedEdges"] == 1
    assert stats["matchedLinks"] == 1
    assert stats["matchedPorts"] == 2
    # 两端收光取最差（-7.5），不是平均
    assert edge["rxDbm"] == -7.5
    # 两个方向：0.5-(-7.5)=8.0 / 1.2-(-5.0)=6.2，取最大
    assert edge["lossDb"] == 8.0
    # 详情按收光从差到好排，第一行是最差的那端
    first = edge["opticalPorts"][0]
    assert first["me"] == RIGHT and first["inDbm"] == -7.5
    assert first["lossDb"] == 6.2 and first["peerInDbm"] == -5.0
    assert {r["side"] for r in edge["opticalPorts"]} == {"src", "dst"}


def test_annotate_keeps_going_when_only_one_end_has_data():
    edge = _edge([LINK_KPI])
    snapshot = _snap({
        (LEFT.lower(), LEFT_PORT.lower()): {"out": 0.5, "in": -13.4, "inMin": None},
    })
    stats = opt.annotate([edge], {"a": LEFT, "b": RIGHT}, snapshot, SPEC)

    assert stats["matchedEdges"] == 1
    assert edge["rxDbm"] == -13.4
    assert edge["lossDb"] is None
    assert len(edge["opticalPorts"]) == 1
    assert edge["opticalPorts"][0]["peerInDbm"] is None


def test_annotate_keeps_negative_loss_as_is():
    """对端收光高于本端发光时衰耗为负 —— 是端口配对/计数器问题，照实显示不截断。"""
    edge = _edge([LINK_KPI])
    snapshot = _snap({
        (LEFT.lower(), LEFT_PORT.lower()): {"out": -8.0, "in": None, "inMin": None},
        (RIGHT.lower(), RIGHT_PORT.lower()): {"out": None, "in": -3.0, "inMin": None},
    })
    opt.annotate([edge], {"a": LEFT, "b": RIGHT}, snapshot, SPEC)
    assert edge["lossDb"] == -5.0
    assert edge["rxDbm"] == -3.0


def test_annotate_leaves_edge_untouched_without_match():
    edge = _edge([LINK_KPI])
    stats = opt.annotate([edge], {"a": LEFT, "b": RIGHT}, {"rows": {}}, SPEC)
    assert stats["matchedEdges"] == 0
    assert "rxDbm" not in edge and "opticalPorts" not in edge


def test_annotate_ignores_links_that_do_not_parse():
    edge = _edge(["不是一条合法链路名"])
    snapshot = _snap({(LEFT.lower(), LEFT_PORT.lower()): {"out": 1, "in": 2, "inMin": 3}})
    stats = opt.annotate([edge], {"a": LEFT, "b": RIGHT}, snapshot, SPEC)
    assert stats["totalLinks"] == 0 and stats["matchedEdges"] == 0


# ---------------------------------------------------------------------------
# 导入器：临时 sqlite 库，覆盖「建表 + 幂等 upsert + 按 Begin Time 覆盖」
# ---------------------------------------------------------------------------
def _write_xlsx(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet0"
    ws.append(["Begin Time", "End Time", "Granularity", "ME", "ME IP",
               "Measure Object", "Counter", "Counter Value"])
    for r in rows:
        ws.append(r)
    wb.save(path)


def test_read_rows_parses_oss_export_format(tmp_path):
    xlsx = tmp_path / "report.xlsx"
    _write_xlsx(xlsx, [
        ["2026-12-06 00:00:00", "2026-12-07 00:00:00", "1 day", LEFT, "10.16.1.59",
         LEFT_PORT, opt.OUT_AVG, "\t-3.4459"],
        ["2026-12-06 00:00:00", "2026-12-07 00:00:00", "1 day", LEFT, "10.16.1.59",
         LEFT_PORT, opt.IN_AVG, "\t-6.8000"],
        ["2026-12-06 00:00:00", "2026-12-07 00:00:00", "1 day", LEFT, "10.16.1.59",
         LEFT_PORT, opt.OUT_AVG, "not-a-number"],
    ])
    rows = imp.read_rows(xlsx)
    assert len(rows) == 2
    assert rows[0][opt.COL_VALUE] == -3.4459  # 前导 \t 已剥掉
    assert rows[0][opt.COL_ME] == LEFT
    assert rows[0]["ME IP"] == "10.16.1.59"
    assert rows[0]["Imported At"]
    summary = imp.summarize(rows)
    assert "网元 1" in summary and opt.OUT_AVG in summary


# ---------------------------------------------------------------------------
# 读端：自动采集表优先、按每个 ME 各自最新一天；没有配置/空表时退到导入表
# ---------------------------------------------------------------------------
def _mkdb(path, tables):
    conn = sqlite3.connect(path)
    for name, rows in tables.items():
        conn.execute(
            f'CREATE TABLE "{name}" ("Begin Time" TEXT, "ME" TEXT, "Measure Object" TEXT,'
            f' "Counter" TEXT, "Counter Value" TEXT)')
        conn.executemany(f'INSERT INTO "{name}" VALUES (?,?,?,?,?)', rows)
    conn.commit()
    conn.close()
    return path


def test_read_snapshot_prefers_ume_and_uses_each_me_latest_day(tmp_path, monkeypatch):
    """A 有 12-05/12-06 两天、B 只有 12-05：各取各自最新，不能因为 A 超前就把 B 丢掉。"""
    sync = [
        ("2026-12-05 00:00:00", "A", "P1", opt.OUT_AVG, "\t-3.0"),
        ("2026-12-06 00:00:00", "A", "P1", opt.OUT_AVG, "\t-2.0"),
        ("2026-12-06 00:00:00", "A", "P1", opt.IN_AVG, "\t-7.0"),
        ("2026-12-06 00:00:00", "A", "P1", opt.IN_MIN, "\t-8.5"),
        ("2026-12-05 00:00:00", "B", "P2", opt.OUT_AVG, "\t-4.0"),
        ("2026-12-05 00:00:00", "B", "P2", opt.IN_AVG, "\t-9.0"),
    ]
    db = _mkdb(tmp_path / "kpi.sqlite3", {
        "SYNC_T": sync,
        opt.TABLE: [("2026-12-01 00:00:00", "A", "P1", opt.OUT_AVG, "-9.9")],
    })
    monkeypatch.setattr(opt, "get_raw_connection", lambda *a, **k: sqlite3.connect(db))
    monkeypatch.setattr(opt, "IPRAN_KPI_QUERY_CONFIGS",
                        {"IPRAN_OPTICAL": {"table_name": "SYNC_T"}})

    snap = opt.read_snapshot()
    assert snap["source"] == "ume" and snap["table"] == "SYNC_T"
    assert snap["rows"][("a", "p1")] == {
        "out": -2.0, "in": -7.0, "inMin": -8.5, "port": "P1"}
    assert snap["rows"][("b", "p2")] == {
        "out": -4.0, "in": -9.0, "inMin": None, "port": "P2"}
    # 多数网元采用的时刻（A 有 3 行在 12-06），不是被超前网元顶出来的最大值
    assert snap["sampledAt"] == "2026-12-06 00:00:00"


def test_read_snapshot_falls_back_to_import_table(tmp_path, monkeypatch):
    db = _mkdb(tmp_path / "kpi.sqlite3", {
        "SYNC_T": [],
        opt.TABLE: [("2026-12-01 00:00:00", "A", "P1", opt.OUT_AVG, "\t-9.9")],
    })
    monkeypatch.setattr(opt, "get_raw_connection", lambda *a, **k: sqlite3.connect(db))
    monkeypatch.setattr(opt, "IPRAN_KPI_QUERY_CONFIGS",
                        {"IPRAN_OPTICAL": {"table_name": "SYNC_T"}})

    snap = opt.read_snapshot()
    assert snap["source"] == "import" and snap["table"] == opt.TABLE
    assert snap["rows"][("a", "p1")]["out"] == -9.9


def test_read_snapshot_reports_error_when_both_tables_empty(tmp_path, monkeypatch):
    db = _mkdb(tmp_path / "kpi.sqlite3", {"SYNC_T": [], opt.TABLE: []})
    monkeypatch.setattr(opt, "get_raw_connection", lambda *a, **k: sqlite3.connect(db))
    monkeypatch.setattr(opt, "IPRAN_KPI_QUERY_CONFIGS",
                        {"IPRAN_OPTICAL": {"table_name": "SYNC_T"}})

    snap = opt.read_snapshot()
    assert snap["rows"] == {} and snap["error"]


def test_import_rows_is_idempotent_and_replace_scoped_by_begin(tmp_path, monkeypatch):
    xlsx = tmp_path / "report.xlsx"
    _write_xlsx(xlsx, [
        ["2026-12-06 00:00:00", "2026-12-07 00:00:00", "1 day", LEFT, "10.16.1.59",
         LEFT_PORT, opt.OUT_AVG, "\t-3.4"],
        ["2026-12-06 00:00:00", "2026-12-07 00:00:00", "1 day", LEFT, "10.16.1.59",
         LEFT_PORT, opt.IN_AVG, "\t-6.8"],
    ])
    db = tmp_path / "kpi.sqlite3"
    monkeypatch.setattr(imp, "get_raw_connection", lambda *a, **k: sqlite3.connect(db))
    rows = imp.read_rows(xlsx)

    assert imp.import_rows(rows) == 2
    assert imp.import_rows(rows) == 2  # 同一主键覆盖写，不重复
    conn = sqlite3.connect(db)
    assert conn.execute(f'SELECT COUNT(*) FROM "{opt.TABLE}"').fetchone()[0] == 2

    # 换一天再导入：--replace 只删这份文件涉及的 Begin Time，旧快照保留
    rows2 = [dict(r, **{opt.COL_BEGIN: "2026-12-07 00:00:00"}) for r in rows]
    imp.import_rows(rows2, replace=True)
    assert conn.execute(f'SELECT COUNT(*) FROM "{opt.TABLE}"').fetchone()[0] == 4
    old = conn.execute(
        f'SELECT COUNT(*) FROM "{opt.TABLE}" WHERE "{opt.COL_BEGIN}" = ?',
        ("2026-12-06 00:00:00",)).fetchone()[0]
    assert old == 2
    conn.close()
