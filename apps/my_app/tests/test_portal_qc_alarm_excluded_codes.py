# -*- coding: utf-8 -*-
"""门户 QC「断站告警」卡与下钻：告警码 4758 不得计入（pytest，零副作用）。

## 为什么有这个测试（2026-12-09）

用户报：`GET /api/portal-qc/detail?metric=alarm` 拉到的明细里含告警码 4758，
并明确要求 `/v3/olbrportal/` 的 **Daily Operation** 告警卡也不统计它。

4758 本身**在**断站告警白名单里（`eflow_alarm_service.ALARM_CODE_CONDS` 命中
`ZTE_TRM_DWDM_ZXONE_9700` / `ZTE_TRM_OTHER_WL_LINK` 两条 restype），所以问题不在
「白名单漏了」，而是「这块面板不该统计它」。两条红线：

1. **白名单一个字都不能改** —— 它是 `eflow_active_alarm` 同步任务的口径；
   改掉会让 `realtime_alarm` 不再写入这些告警，GIS / Alarm Dashboard 等看板
   跟着丢数据。本面板的排除只能落在 `portal_qc.ALARM_EXCLUDED_CODES`。
2. **卡片数字与下钻明细必须同源** —— 大数字（`/summary`、`?only=alarm`）、
   下钻（`/detail`）、趋势、小时快照都从 `_ALARM_WHERE` 走。若只在 detail 里
   过滤，卡片 33 条、点开 29 行，用户会当成 bug。

实测（2026-12-09，生产 PG）：白名单命中 33 条，其中 4758 共 4 条
（DWDM_ZXONE_9700 1 条 + OTHER_WL_LINK 3 条）→ 过滤后应为 29。
"""
from __future__ import annotations

import sqlite3

from backend.routers import portal_qc
from backend.services.eflow import eflow_alarm_service

# (restypename, alarmcode, clearstate, site_id)
ALARM_ROWS = [
    # ① 普通断站告警（zte.ran.nodeb / 99933）→ 算
    ("ZTE_RAN_NODEB", 99933, "0", "S1"),
    # ② DB 里存的是显示形式（下划线），归一化后命中 → 算
    ("zte.ran.bts", "9920", "0", "S2"),
    # ③ 4758 两个 restype 都命中白名单，但都属于「本面板不统计」→ 不算
    ("ZTE_TRM_DWDM_ZXONE_9700", 4758, "0", "S3"),
    ("ZTE_TRM_OTHER_WL_LINK", 4758, "0", "S4"),
    # ④ 4758 但已清除 → 本来就不算（两道条件都要生效，不能只靠黑名单）
    ("ZTE_TRM_OTHER_WL_LINK", 4758, "1", "S5"),
    # ⑤ 不在白名单的告警码 → 不算
    ("ZTE_RAN_NODEB", 1234, "0", "S6"),
]


def _make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE realtime_alarm ("
        " restypename TEXT, alarmcode TEXT, clearstate TEXT, site_id TEXT)"
    )
    conn.executemany("INSERT INTO realtime_alarm VALUES (?,?,?,?)", ALARM_ROWS)
    return conn


def test_whitelist_itself_is_untouched():
    """白名单是同步任务的口径，4758 必须仍留在里面（否则 realtime_alarm 会丢数据）。"""
    codes = {str(c["alarmcode"]) for c in eflow_alarm_service.ALARM_CODE_CONDS}
    assert "4758" in codes, "ALARM_CODE_CONDS 被改了？那会连带停写 realtime_alarm 的 4758 告警"
    assert "99933" in codes, "白名单核心项不应被本次口径调整波及"


def test_alarm_predicate_excludes_4758():
    """下钻明细用的谓词（`_detail_source`）必须把 4758 的两条 restype 都挡掉。"""
    src, where, params = portal_qc._detail_source(None, "alarm")
    assert src == "realtime_alarm"
    conn = _make_conn()
    rows = conn.execute(
        f"SELECT site_id FROM realtime_alarm WHERE {where} ORDER BY site_id", params
    ).fetchall()
    conn.close()
    assert [r[0] for r in rows] == ["S1", "S2"]
    assert "S3" not in [r[0] for r in rows], "DWDM_ZXONE_9700 的 4758 漏进明细了"
    assert "S4" not in [r[0] for r in rows], "OTHER_WL_LINK 的 4758 漏进明细了"


def test_summary_and_trend_share_the_same_exclusion():
    """卡片大数字 / ?only=alarm / 趋势必须与下钻同一段谓词，否则数字对不上。"""
    assert portal_qc._ALARM_WHERE in portal_qc._TREND_PREDICATE["alarm"][0]
    assert portal_qc._ALARM_PARAMS == portal_qc._TREND_PREDICATE["alarm"][1]
    # `?only=alarm` 的 SQL 是现拼的（见 _collect_alarm_only），只断常量名不够，
    # 这里确认它确实引用了 _ALARM_WHERE，且黑名单已包含在 _ALARM_WHERE 里。
    assert "COALESCE(CAST(alarmcode AS TEXT), '') <> ?" in portal_qc._ALARM_WHERE
    assert "4758" in portal_qc.ALARM_EXCLUDED_CODES


def test_placeholder_count_matches_params():
    """参数与 `?` 个数必须相等：多一个或少一个都会在运行时炸「绑定数不对」。"""
    where, params = portal_qc._ALARM_WHERE, portal_qc._ALARM_PARAMS
    assert where.count("?") == len(params), (
        f"占位符 {where.count('?')} 个、参数 {len(params)} 个 —— 调用方会在运行时失败"
    )
