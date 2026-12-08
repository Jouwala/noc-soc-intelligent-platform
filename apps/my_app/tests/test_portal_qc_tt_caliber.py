# -*- coding: utf-8 -*-
"""门户 QC「TT 卡」口径守卫（pytest，无副作用、不碰生产库）。

## 为什么有这个测试（2026-12-08）

用户报：`GET /api/portal-qc/detail?metric=tt` 的明细里混进了 status = Closed 的单，
点名 `TT202603260036`。查库结论**不是**告警没消，而是**根本没有告警**：

    tt_no=TT202603260036  status=Closed  creator=NOC_FO_102
    alarm_id=None  alarm_code=None  tt_source=Manually   (title 就叫 test，建单 2 分钟后
    batch terminate)

`alarm_clear_time` 是「告警消除时间」，手工/测试单没有告警，这一列永远是 NULL，
于是旧口径（只判 `alarm_clear_time` 为空）把它们**永久**算作「告警未清除」。
实测全表 43961 行：未清除 54 条，其中 33 条是这类无告警单（5 条已 Closed）。

新口径按用户要求叠加 **Creator 白名单**：只算 eFlow 派单规则自动建的单
（`creator` = `assign_rule`，展示链路里也可能写成 `assign_rule(assign_rule)`）。
改后 54 → 21，且 21 条全部真正在途。

本测试钉死四件事，防止口径被改回去或改歪：

1. 谓词里**不得出现字面 `%`** —— 连接包装层在带参数时会把 `%` 转义成 `%%`，
   一旦有人把 Creator 过滤写成 `LIKE 'assign_rule%'`，语义会静默变化。
2. 两种 Creator 写法都认；大小写/前后空白归一。
3. **用户报的那类单（手工、Closed、无告警）不进统计**，且同一条谓词下
   `_detail_source` 的行数与卡片大数字**逐条相等**（用户点开明细能数得出来）。
4. WO 口径**本轮不动**（仍是纯「告警未清除」）—— 防止顺手把 TT 的白名单套到 WO 上
   （eflow_wo 的 creator 没有 assign_rule 这一档，套上去会把 WO 卡清零）。
"""
from __future__ import annotations

import sqlite3

from backend.routers import portal_qc


def _make_conn() -> sqlite3.Connection:
    """造一张最小 eflow_tt：只放本口径真正读的列。

    行的一一对应关系（见下表注释），改口径时先看这张表的期望值再改断言。
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE eflow_tt ("
        " tt_no TEXT, status TEXT, creator TEXT, alarm_clear_time TEXT,"
        " created_time TEXT, title TEXT)"
    )
    conn.executemany(
        "INSERT INTO eflow_tt VALUES (?,?,?,?,?,?)",
        [
            # ① 派单规则建、告警没消 → 算（唯一一类应计入的）
            ("TT-AUTO-1", "Waiting for FO Process", "assign_rule", None, "2026-12-08 10:00:00", "x"),
            # ② 同一类但存的是展示写法 'assign_rule(assign_rule)' → 也要算
            ("TT-AUTO-2", "Waiting for Third Accept", "assign_rule(assign_rule)", None,
             "2026-12-08 11:00:00", "x"),
            # ③ 大小写 / 空白变体 → 归一后算
            ("TT-AUTO-3", "Waiting for FO Accept", "  Assign_Rule  ", "", "2026-12-08 12:00:00", "x"),
            # ④ 用户报的那类：手工单、已 Closed、压根没有告警（alarm_clear_time 永远 NULL）
            ("TT202603260036", "Closed", "NOC_FO_102", None, "2026-03-26 11:06:54", "test"),
            # ⑤ 手工单但还没关（同样没有告警）→ 也不该算：它与「告警是否消除」无关
            ("TT-MANUAL-2", "Waiting for BO Accept", "NOC_FO_101", None, "2026-12-01 09:00:00", "y"),
            # ⑥ 派单规则建、但告警已消 → 不算
            ("TT-AUTO-4", "Waiting for FO Process", "assign_rule", "2026-12-08 08:00:00",
             "2026-12-08 07:00:00", "x"),
            # ⑦ 其它机器人建单人（WO 侧常见）不是本卡的 Creator 白名单 → 不算
            ("TT-ROBOT-1", "Waiting for FO Process", "fe_robot", None, "2026-12-08 09:00:00", "x"),
            # ⑧ creator 为 NULL / 空 → 不算（不猜它是自动单）
            ("TT-NULL-1", "Waiting for FO Process", None, None, "2026-12-08 09:30:00", "x"),
            ("TT-EMPTY-1", "Waiting for FO Process", "", None, "2026-12-08 09:40:00", "x"),
        ],
    )
    return conn


def test_tt_predicate_has_no_percent():
    """带参数时字面 % 会被转成 %% —— Creator 过滤一旦写成 LIKE，语义静默变化。"""
    assert "%" not in portal_qc._TT_UNCLEARED, (
        "TT 谓词里出现 '%'：连接包装层带参数时会把 % 转义成 %%，"
        "LIKE 会静默改变匹配语义（见 portal_qc 模块 docstring 最后一段）"
    )
    assert "LIKE" not in portal_qc._TT_UNCLEARED.upper()


def test_tt_counts_only_assign_rule_uncleared():
    """只算「派单规则自动建 + 告警未清除」；手工单（无论开闭）一概不算。"""
    conn = _make_conn()
    rows = conn.execute(
        f"SELECT tt_no FROM eflow_tt WHERE {portal_qc._TT_UNCLEARED} ORDER BY tt_no"
    ).fetchall()
    assert [r[0] for r in rows] == ["TT-AUTO-1", "TT-AUTO-2", "TT-AUTO-3"], (
        "应只计入 creator=assign_rule 且 alarm_clear_time 为空的三行（含展示写法与大小写变体）"
    )
    conn.close()


def test_reported_manual_closed_ticket_is_excluded():
    """用户点名的 TT202603260036（手工、Closed、无告警）不得再出现在统计里。"""
    conn = _make_conn()
    hit = conn.execute(
        f"SELECT COUNT(*) FROM eflow_tt WHERE tt_no = 'TT202603260036' "
        f"AND ({portal_qc._TT_UNCLEARED})"
    ).fetchone()[0]
    assert hit == 0, "手工单没有告警，alarm_clear_time 永远为空 —— 不能只判这一列"
    conn.close()


def test_tt_summary_equals_drill_total():
    """卡片大数字与下钻明细必须同源同数 —— 用户点开弹窗数得出来。

    这是用户能直接看到的自洽性：卡片写 3、点开只有 2 行，会被当成 bug。
    `_detail_source` 的 tt 分支返回的就是本模块的同一个谓词常量。
    """
    conn = _make_conn()
    summary = conn.execute(
        f"SELECT COUNT(*) FROM eflow_tt WHERE {portal_qc._TT_UNCLEARED}"
    ).fetchone()[0]
    src, where, params = portal_qc._detail_source(conn, "tt")
    assert src == "eflow_tt"
    drill = conn.execute(f"SELECT COUNT(*) FROM {src} WHERE {where}", params).fetchone()[0]
    assert summary == drill == 3, f"大数字({summary}) 与下钻行数({drill}) 必须相等且为 3"
    conn.close()


def test_wo_caliber_untouched():
    """WO 侧本轮刻意不动：仍是纯「告警未清除」，没有 Creator 白名单。"""
    assert portal_qc._WO_UNCLEARED == portal_qc._ALARM_UNCLEARED
    assert "creator" not in portal_qc._WO_UNCLEARED.lower()
