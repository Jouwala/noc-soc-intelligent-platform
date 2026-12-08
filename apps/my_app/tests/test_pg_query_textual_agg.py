# -*- coding: utf-8 -*-
"""PG 方言改写：不带引号的文本聚合列不能被 safe_num 当数值。

2026-12-07 #35 spare 看板事故：SQL 写的是
``WHERE update_date=(SELECT MAX(update_date) ...)``（FineBI 原样，未加引号）。
旧 ``_AggIdent`` 无条件把 ``MAX(update_date)`` 改写成
``MAX(safe_num("update_date"))``，PG 直接报 ``text = numeric``，看板只能回退到
本机 SQLite 快照（比 PG 慢 2~3 天）。这里锁住「文本列保持原样、数值列仍走
safe_num」两条规则。
"""
from backend.services.db.pg_query import to_pg_sql


def test_unquoted_text_max_stays_text():
    out = to_pg_sql("SELECT MAX(update_date) FROM inventory_details")
    assert "safe_num" not in out, out
    assert 'MAX("update_date")' in out, out


def test_unquoted_numeric_max_still_uses_safe_num():
    out = to_pg_sql("SELECT MAX(stock_qty) FROM inventory_details")
    assert 'MAX(safe_num("stock_qty"))' in out, out
