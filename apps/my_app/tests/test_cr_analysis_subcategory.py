# -*- coding: utf-8 -*-
"""CR 子类别按申请人（creator）拆分、空值归一与下钻一致性（2026-12-23）。

锁住四件事：
  1. sub_sql 按 category / sub_category / TRIM(COALESCE(creator,'')) 分组，
     空值、空串、纯空白合并成同一行占位「(未指定)」；
  2. 每行都返回 creator，前端 rowKey 与下钻过滤依赖它；
  3. 用该行的 category + sub_category + creator 下钻，行数严格等于卡片数字
     （AGENTS.md 三.1b「卡片数字 == 明细行数」）。
  4. creator_name 按 person 目录映射成自然姓名供展示，但 creator 原值保持
     不变（下钻过滤必须继续用原值）；目录缺失时 creator_name 回退原值。
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.services.cr import cr_analysis_service as svc  # noqa: E402
from backend.services.cr import cr_caliber as cal  # noqa: E402


class _KeepOpenConnection(sqlite3.Connection):
    """服务层在 finally 里会 close；内存库一关数据就没了，测试里保持连接。"""

    def close(self):
        pass


def _db() -> sqlite3.Connection:
    """仅建进程内 SQLite，绝不连接真实业务库。"""
    conn = sqlite3.connect(":memory:", factory=_KeepOpenConnection)
    # 明细下钻会 SELECT 全部 DETAIL_COLUMNS，测试表按同一份清单建列，避免漏列。
    cols = list(cal.DETAIL_COLUMNS)
    conn.execute("CREATE TABLE eflow_cr (" + ", ".join(f"{c} TEXT" for c in cols) + ")")
    conn.execute("CREATE TABLE person (objectid TEXT, name TEXT)")
    conn.executemany(
        "INSERT INTO person (objectid, name) VALUES (?, ?)",
        [("Alice", "Alice Ng"), ("Bob", "Bob Smith"), ("same", "same"), ("", "空白工号")],
    )
    rows = [
        {"request_registration_time": "2026-03-01 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": "Alice", "planned_start_time": "2026-03-02 00:00:00",
         "actual_start_time": "2026-03-01 12:00:00", "status": "Closed", "change_request_id": "CR1"},
        {"request_registration_time": "2026-03-02 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": "Alice", "planned_start_time": "2026-03-03 00:00:00",
         "actual_start_time": None, "status": "Waiting for Implement", "change_request_id": "CR2"},
        {"request_registration_time": "2026-03-03 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": "", "planned_start_time": "",
         "actual_start_time": "2026-03-04 00:00:00", "status": "Closed", "change_request_id": "CR3"},
        {"request_registration_time": "2026-03-04 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": None, "planned_start_time": None,
         "actual_start_time": None, "status": "Waiting for BO/FO Head Approval", "change_request_id": "CR4"},
        {"request_registration_time": "2026-03-05 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": "   ", "planned_start_time": "2026-03-06 00:00:00",
         "actual_start_time": "2026-03-05 11:00:00", "status": "Closed", "change_request_id": "CR5"},
        {"request_registration_time": "2026-03-06 10:00:00", "change_category": "RAN",
         "sub_category": "BTS", "creator": "Bob", "planned_start_time": None,
         "actual_start_time": None, "status": "Waiting for BO/FO Head Approval", "change_request_id": "CR6"},
    ]
    conn.executemany(
        "INSERT INTO eflow_cr (" + ", ".join(cols) + ") VALUES (" + ", ".join("?" for _ in cols) + ")",
        [tuple(row.get(c) for c in cols) for row in rows],
    )
    return conn


def test_subcategory_rows_split_by_creator_and_blank_normalized(monkeypatch):
    conn = _db()
    monkeypatch.setattr(svc, "get_raw_connection", lambda: conn)

    ov = svc.build_overview("2026-01-01", "2026-12-31")
    subs = {(r["category"], r["sub_category"], r["creator"]): r for r in ov["sub_categories"]}

    assert set(subs) == {
        ("RAN", "BTS", "Alice"),
        ("RAN", "BTS", "Bob"),
        ("RAN", "BTS", svc.CREATOR_UNSPECIFIED),
    }
    assert subs[("RAN", "BTS", "Alice")]["total"] == 2
    assert subs[("RAN", "BTS", "Alice")]["executed"] == 1
    assert subs[("RAN", "BTS", "Alice")]["creator_name"] == "Alice Ng"
    assert subs[("RAN", "BTS", "Bob")]["total"] == 1
    assert subs[("RAN", "BTS", "Bob")]["executed"] == 0
    assert subs[("RAN", "BTS", "Bob")]["creator_name"] == "Bob Smith"
    # NULL / 空串 / 纯空白必须合并成同一行，不能拆成三行同名占位
    blank = subs[("RAN", "BTS", svc.CREATOR_UNSPECIFIED)]
    assert blank["total"] == 3
    assert blank["executed"] == 2
    assert blank["creator_name"] == svc.CREATOR_UNSPECIFIED


def test_subcategory_drilldown_matches_card_numbers(monkeypatch):
    conn = _db()
    monkeypatch.setattr(svc, "get_raw_connection", lambda: conn)
    ov = svc.build_overview("2026-01-01", "2026-12-31")

    for row in ov["sub_categories"]:
        for metric in ("total", "executed"):
            drill = svc.build_drilldown(
                "2026-01-01", "2026-12-31", metric=metric,
                category=row["category"], sub_category=row["sub_category"],
                creator=row["creator"],
            )
            assert drill["total"] == row[metric], (row, metric, drill)
            assert len(drill["rows"]) == row[metric]
            assert drill["creator"] == row["creator"]


def test_creator_filter_is_parameterised(monkeypatch):
    """creator 走占位符参数：注入样式字符串只当普通值匹配，不改变 WHERE 语义。"""
    conn = _db()
    monkeypatch.setattr(svc, "get_raw_connection", lambda: conn)

    drill = svc.build_drilldown(
        "2026-01-01", "2026-12-31", metric="total",
        category="RAN", sub_category="BTS", creator="' OR 1=1 --",
    )
    assert drill["total"] == 0
    assert drill["rows"] == []


def test_creator_name_falls_back_when_person_directory_missing(monkeypatch):
    """person 表不可用时概览不能失败：只回退展示名，creator 原值与下钻不变。"""
    conn = _db()
    conn.execute("DROP TABLE person")
    monkeypatch.setattr(svc, "get_raw_connection", lambda: conn)

    ov = svc.build_overview("2026-01-01", "2026-12-31")
    alice = next(r for r in ov["sub_categories"] if r["creator"] == "Alice")
    assert alice["creator_name"] == "Alice"
    assert alice["total"] == 2
    assert ov["meta"]["warnings"] == []


if __name__ == "__main__":  # 便于本机直接单测
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
