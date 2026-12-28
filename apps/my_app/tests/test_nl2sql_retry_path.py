# -*- coding: utf-8 -*-
"""ask() 执行失败重试路径的回归测试（2026-12-28）。

锁住两条契约：

1. **模型生成的 SQL** 在数据库执行失败（`SQL 执行失败：…`）时，把数据库报错
   回传模型重试一次；
2. **用户手改 / 手动输入的 SQL**（`sql` 非空）执行失败时 **不** 调用模型 ——
   那是用户的本意，必须把真实的数据库错误抛回给调用方。

修复前的条件写反（`if not msg.startswith("SQL 执行失败") or not sql: raise`）：
AI 路径（`sql` 为空）永远不重试；手写 SQL 失败却掉进 `generate_sql()`
（手动模式 question 为空 → 报「问题不能为空」，真实报错被吞掉；AI 模式
编辑后重跑失败 → 用原问题重新生成 SQL，覆盖用户改的 SQL）。
"""
import sqlite3

import pytest

from backend.database import _ClosingConnection
from backend.services import nl2sql_service as nl2sql


@pytest.fixture
def fake_db(tmp_path, monkeypatch):
    """离线 sqlite 桩：eflow_tt 一张两列空表；ask() 只走这两个桩名。"""
    db_path = tmp_path / "retry.db"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE eflow_tt (tt_no TEXT, servertime TEXT)")
    con.commit()
    con.close()

    monkeypatch.setattr(
        nl2sql, "get_raw_connection",
        lambda *a, **k: sqlite3.connect(db_path, factory=_ClosingConnection),
    )
    monkeypatch.setattr(nl2sql, "list_tables", lambda *a, **k: ["eflow_tt"])
    return db_path


class TestAiGeneratedSqlRetry:
    def test_db_failure_retries_once_with_error_hint(self, fake_db, monkeypatch):
        calls = []

        def fake_gen(question, provider, api_key, model="", base_url="",
                     history=None, error_hint="", semantic_hint=""):
            calls.append({"error_hint": error_hint, "semantic_hint": semantic_hint})
            if len(calls) == 1:
                return {"sql": "SELECT nope FROM eflow_tt",
                        "tables_referenced": ["eflow_tt"], "raw_model_output": ""}
            return {"sql": "SELECT tt_no FROM eflow_tt",
                    "tables_referenced": ["eflow_tt"], "raw_model_output": ""}

        monkeypatch.setattr(nl2sql, "generate_sql", fake_gen)

        out = nl2sql.ask(question="查一下", provider="deepseek", api_key="k")

        assert len(calls) == 2, "模型生成的 SQL 执行失败后应回传报错重试一次"
        assert "no such column: nope" in calls[1]["error_hint"]
        assert out["sql"] == "SELECT tt_no FROM eflow_tt"
        assert out["row_count"] == 0

    def test_guard_rejection_is_not_retried(self, fake_db, monkeypatch):
        """护栏拒绝（写操作/未知表）不是模型能改的，不许浪费一次重试。"""
        calls = []

        def fake_gen(*a, **k):
            calls.append(1)
            return {"sql": "DROP TABLE eflow_tt", "tables_referenced": [],
                    "raw_model_output": ""}

        monkeypatch.setattr(nl2sql, "generate_sql", fake_gen)
        with pytest.raises(nl2sql.Nl2SqlError):
            nl2sql.ask(question="删表", provider="deepseek", api_key="k")
        assert len(calls) == 1

    def test_retried_sql_gets_ms_epoch_normalization(self, monkeypatch):
        """重试得到的新 SQL 也要走毫秒时间戳改写（首轮做过，重试轮曾漏做）。"""
        seen = []

        def fake_exec(sql, limit=50000):
            seen.append(sql)
            if len(seen) == 1:
                raise nl2sql.Nl2SqlError("SQL 执行失败：boom")
            return {"sql": sql, "tables_referenced": ["history_alarm"],
                    "columns": ["c"], "rows": [], "row_count": 0, "truncated": False}

        def fake_gen(question, provider, api_key, model="", base_url="",
                     history=None, error_hint="", semantic_hint=""):
            if not seen:
                return {"sql": "SELECT * FROM history_alarm",
                        "tables_referenced": ["history_alarm"], "raw_model_output": ""}
            return {
                "sql": "SELECT COUNT(*) AS c FROM history_alarm"
                       " WHERE servertime >= NOW() - INTERVAL '7 days'",
                "tables_referenced": ["history_alarm"], "raw_model_output": "",
            }

        monkeypatch.setattr(nl2sql, "execute_readonly", fake_exec)
        monkeypatch.setattr(nl2sql, "generate_sql", fake_gen)

        out = nl2sql.ask(question="最近7天", provider="deepseek", api_key="k")

        assert len(seen) == 2
        assert "to_timestamp(servertime::bigint / 1000.0)" in seen[1]
        assert "to_timestamp(servertime::bigint / 1000.0)" in out["sql"]


class TestUserProvidedSqlIsNotRetried:
    def test_manual_sql_failure_surfaces_real_db_error(self, fake_db, monkeypatch):
        """手动模式：空 question + 空 key。失败必须报真实 SQL 错误，而不是「问题不能为空」。"""
        def boom(*a, **k):
            raise AssertionError("手写/手改 SQL 执行失败不应调用 generate_sql")

        monkeypatch.setattr(nl2sql, "generate_sql", boom)

        with pytest.raises(nl2sql.Nl2SqlError) as ei:
            nl2sql.ask(question="", provider="", api_key="", model="", base_url="",
                       run=True, sql="SELECT nope FROM eflow_tt")

        msg = str(ei.value)
        assert msg.startswith("SQL 执行失败")
        assert "no such column: nope" in msg
        assert "问题不能为空" not in msg

    def test_ai_mode_edited_sql_failure_does_not_call_llm(self, fake_db, monkeypatch):
        """AI 模式下用户改过 SQL 再重跑失败：不得用原问题重新生成 SQL 覆盖它。"""
        def boom(*a, **k):
            raise AssertionError("手改 SQL 执行失败不应调用 generate_sql")

        monkeypatch.setattr(nl2sql, "generate_sql", boom)

        with pytest.raises(nl2sql.Nl2SqlError) as ei:
            nl2sql.ask(question="原问题", provider="deepseek", api_key="k",
                       run=True, sql="SELECT nope FROM eflow_tt")
        assert "no such column: nope" in str(ei.value)
