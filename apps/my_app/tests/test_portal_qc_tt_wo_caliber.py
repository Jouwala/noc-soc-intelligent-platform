# -*- coding: utf-8 -*-
"""门户 QC「TT / WO 两张卡」口径守卫（pytest，无副作用、不碰生产库）。

## 为什么有这个测试（2026-12-08）

用户报：`GET /api/portal-qc/detail?metric=tt` 的明细里混进了 status = Closed 的单，
点名 `TT202603260036`。查库结论**不是**告警没消，而是**根本没有告警**：

    tt_no=TT202603260036  status=Closed  creator=NOC_FO_102
    alarm_id=None  alarm_code=None  tt_source=Manually   (title 就叫 test，建单 2 分钟后
    batch terminate)

`alarm_clear_time` 是「告警消除时间」，手工/测试单没有告警，这一列永远是 NULL，
于是旧口径（只判 `alarm_clear_time` 为空）把它们**永久**算作「告警未清除」。
用户随后明确了两张卡**同一套原则**：

    TT: creator = assign_rule（派单规则自动建） + 告警未清除 + 单子未关闭
    WO: creator ∈ {fe_robot, auto_robot, system}（WO 没有 assign_rule 这一档）
        + 告警未清除 + 单子未关闭

实测（2026-12-08）：TT 54 → 17、WO 218 → 6，两张卡的 Closed 都归零。

本测试钉死五件事，防止口径被改回去或改歪：

1. 两个谓词里都**不得出现字面 `%`** —— 连接包装层在带参数时会把 `%` 转义成 `%%`，
   一旦有人把过滤写成 `LIKE 'assign_rule%'`，语义会静默变化。
2. TT 只认 assign_rule（含展示写法 `assign_rule(assign_rule)`）；WO 只认
   fe_robot / auto_robot / system，**不含 admin / 人名**。
3. 大小写与前后空白归一。
4. **已关闭的单不进统计**（用户最初报的那个问题），两张卡都要守住。
5. 大数字与 `_detail_source` 的下钻行数**逐条相等**（用户点开明细能数得出来）。
"""
from __future__ import annotations

import sqlite3

from backend.routers import portal_qc

TT_ROWS = [
    # ① 派单规则建、告警没消、在途 → 算（唯一一类应计入的）
    ("TT-AUTO-1", "Waiting for FO Process", "assign_rule", None, "2026-12-08 10:00:00"),
    # ② 展示写法 'assign_rule(assign_rule)' → 也要算
    ("TT-AUTO-2", "Waiting for Third Accept", "assign_rule(assign_rule)", None, "2026-12-08 11:00:00"),
    # ③ 大小写 / 空白变体 → 归一后算
    ("TT-AUTO-3", "Waiting for FO Accept", "  Assign_Rule  ", "", "2026-12-08 12:00:00"),
    # ④ 用户报的那类：手工单、已 Closed、压根没有告警
    ("TT202603260036", "Closed", "NOC_FO_102", None, "2026-03-26 11:06:54"),
    # ⑤ 手工单但还没关（同样没有告警）→ 也不算：它与「告警是否消除」无关
    ("TT-MANUAL-2", "Waiting for BO Accept", "NOC_FO_101", None, "2026-12-01 09:00:00"),
    # ⑥ 派单规则建、但告警已消 → 不算
    ("TT-AUTO-4", "Waiting for FO Process", "assign_rule", "2026-12-08 08:00:00", "2026-12-08 07:00:00"),
    # ⑦ 派单规则建、告警没消、但单子已关（含挂起中关闭）→ 2026-12-08 第二轮要求剔除
    ("TT-AUTO-5", "Closed", "assign_rule", None, "2026-12-07 10:00:00"),
    ("TT-AUTO-6", "Closed(Suspended)", "assign_rule", None, "2026-12-07 11:00:00"),
    # ⑧ WO 侧的机器人身份出现在 TT 上不算（两张卡的白名单互不串用）
    ("TT-ROBOT-1", "Waiting for FO Process", "fe_robot", None, "2026-12-08 09:00:00"),
    # ⑨ creator 为 NULL / 空 → 不算（不猜它是自动单）
    ("TT-NULL-1", "Waiting for FO Process", None, None, "2026-12-08 09:30:00"),
    ("TT-EMPTY-1", "Waiting for FO Process", "", None, "2026-12-08 09:40:00"),
]

WO_ROWS = [
    # ① 机器人建、告警没消、在途 → 算
    ("WO-ROBOT-1", "Waiting for Accept", "fe_robot", None, "2026-12-08 10:00:00"),
    ("WO-ROBOT-2", "Wait For Confirm", "AUTO_ROBOT", None, "2026-12-08 11:00:00"),
    ("WO-ROBOT-3", "Waiting for Process", " system ", None, "2026-12-08 12:00:00"),
    # ② 机器人建但已关闭 → 不算
    ("WO-ROBOT-4", "Closed", "fe_robot", None, "2026-12-01 10:00:00"),
    # ③ 人工建（哪怕在途、哪怕有告警没消）→ 不算：同一套原则只认系统自动建
    ("WO-MANUAL-1", "Waiting for Accept", "NOC_FO_101", None, "2026-12-08 09:00:00"),
    ("WO-ADMIN-1", "Waiting for Accept", "admin", None, "2026-12-08 09:10:00"),
    # ④ 机器人建、但告警已消 → 不算
    ("WO-ROBOT-5", "Waiting for Accept", "fe_robot", "2026-12-08 08:00:00", "2026-12-08 07:00:00"),
]


def _make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    for table in ("eflow_tt", "eflow_wo"):
        conn.execute(
            f"CREATE TABLE {table} ("
            " no TEXT, status TEXT, creator TEXT, alarm_clear_time TEXT, created_time TEXT)"
        )
    conn.executemany("INSERT INTO eflow_tt VALUES (?,?,?,?,?)", TT_ROWS)
    conn.executemany("INSERT INTO eflow_wo VALUES (?,?,?,?,?)", WO_ROWS)
    return conn


def test_predicates_have_no_percent():
    """带参数时字面 % 会被转成 %% —— Creator 过滤一旦写成 LIKE，语义静默变化。"""
    for name, pred in (("_TT_UNCLEARED", portal_qc._TT_UNCLEARED),
                       ("_WO_UNCLEARED", portal_qc._WO_UNCLEARED)):
        assert "%" not in pred, f"{name} 里出现 '%'（会被转义成 %% 的隐患）"
        assert "LIKE" not in pred.upper(), f"{name} 不应使用 LIKE"


def test_tt_counts_only_assign_rule_open_uncleared():
    conn = _make_conn()
    rows = conn.execute(
        f"SELECT no FROM eflow_tt WHERE {portal_qc._TT_UNCLEARED} ORDER BY no"
    ).fetchall()
    assert [r[0] for r in rows] == ["TT-AUTO-1", "TT-AUTO-2", "TT-AUTO-3"], (
        "只应计入 creator=assign_rule、告警未清除且在途的行（含展示写法与大小写变体）"
    )
    conn.close()


def test_tt_closed_rows_are_excluded():
    """用户最初报的问题：已关闭的单（哪怕机器人建、告警没消）不得再计入。"""
    conn = _make_conn()
    hit = conn.execute(
        f"SELECT no FROM eflow_tt WHERE {portal_qc._TT_UNCLEARED} AND no LIKE 'TT-AUTO-%' "
        "ORDER BY no"
    ).fetchall()
    assert [r[0] for r in hit] == ["TT-AUTO-1", "TT-AUTO-2", "TT-AUTO-3"]
    for closed in ("TT-AUTO-5", "TT-AUTO-6", "TT202603260036"):
        assert closed not in [r[0] for r in hit], f"{closed}（已关闭）不应被统计"
    conn.close()


def test_wo_counts_only_robot_open_uncleared():
    for name, pred in (("_WO_UNCLEARED", portal_qc._WO_UNCLEARED),):
        assert portal_qc._WO_AUTO_CREATOR in pred
    conn = _make_conn()
    rows = conn.execute(
        f"SELECT no FROM eflow_wo WHERE {portal_qc._WO_UNCLEARED} ORDER BY no"
    ).fetchall()
    assert [r[0] for r in rows] == ["WO-ROBOT-1", "WO-ROBOT-2", "WO-ROBOT-3"], (
        "只应计入 fe_robot / auto_robot / system、告警未清除且在途的 WO"
    )
    conn.close()


def test_summary_equals_drill_total():
    """卡片大数字与下钻明细必须同源同数 —— 用户点开弹窗数得出来。"""
    conn = _make_conn()
    for metric, table, expected in (("tt", "eflow_tt", 3), ("wo", "eflow_wo", 3)):
        pred = portal_qc._TT_UNCLEARED if metric == "tt" else portal_qc._WO_UNCLEARED
        summary = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {pred}").fetchone()[0]
        src, where, params = portal_qc._detail_source(conn, metric)
        assert src == table
        drill = conn.execute(f"SELECT COUNT(*) FROM {src} WHERE {where}", params).fetchone()[0]
        assert summary == drill == expected, (
            f"{metric}: 大数字({summary}) 与下钻行数({drill}) 必须相等且为 {expected}"
        )
    conn.close()


def test_both_cards_share_the_open_clause():
    """两张卡都必须带「未关闭」这一层（同一套原则），且终态词表一致。"""
    for pred in (portal_qc._TT_UNCLEARED, portal_qc._WO_UNCLEARED):
        assert portal_qc._TT_WO_OPEN in pred
    assert "Closed(Suspended)" in portal_qc._TT_WO_OPEN
