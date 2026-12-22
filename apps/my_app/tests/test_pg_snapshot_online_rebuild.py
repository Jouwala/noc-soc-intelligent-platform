# -*- coding: utf-8 -*-
"""PG→SQLite 快照在线重建回归（2026-12-22 database is locked 事故）。

旧实现每张表一个长 `BEGIN IMMEDIATE` 事务（DROP+CREATE+全表 INSERT），
百万行表写入数分钟期间把 app.db 写锁占死，导致同时段凭据读取任务失败。
这里验证新实现：批次之间释放写锁、旧表在切换前保持可见、失败不损坏旧表。
"""
import sqlite3

import pytest

from backend.database import get_sqlite_connection
from backend.dialect_helpers import list_table_names
from backend.scripts import sync_pg_to_sqlite as sync


class _FakeCursor:
    def __init__(self, batches, on_fetch=None):
        self._batches = list(batches)
        self._on_fetch = on_fetch or {}
        self._fetch_count = 0

    def execute(self, *args, **kwargs):
        return self

    def fetchall(self):
        return []

    def fetchmany(self, _size):
        self._fetch_count += 1
        hook = self._on_fetch.get(self._fetch_count)
        if hook:
            hook()
        item = self._batches.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        pass


class _FakePgConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture()
def patched_columns(monkeypatch):
    monkeypatch.setattr(sync, "get_pg_columns", lambda *a: [("id", "integer"), ("name", "text")])
    monkeypatch.setattr(sync, "BATCH_SIZE", 1)


def test_other_writer_can_run_between_batches(tmp_path, patched_columns):
    db_path = tmp_path / "app.db"
    conn = get_sqlite_connection(str(db_path), timeout=1, isolation_level=None)
    conn.execute("CREATE TABLE other (v INTEGER)")
    conn.execute("CREATE TABLE battery (id INTEGER, name TEXT)")
    conn.execute("INSERT INTO battery VALUES (1, 'old')")

    writer_error = []

    def write_between_batches():
        # 第 1 批已提交；此时另一个连接必须能拿到写锁（旧实现会锁死数分钟）。
        other = sqlite3.connect(str(db_path), timeout=0.5)
        try:
            other.execute("INSERT INTO other VALUES (42)")
            other.commit()
        except Exception as exc:  # noqa: BLE001
            writer_error.append(exc)
        finally:
            other.close()

    cursor = _FakeCursor(
        [[(2, "new-a")], [(3, "new-b")], []],
        on_fetch={2: write_between_batches},
    )
    rows = sync.sync_table(_FakePgConn(cursor), conn, "app", "battery")

    assert rows == 2
    assert writer_error == [], f"批次之间仍被写锁挡住: {writer_error}"
    assert [tuple(r) for r in conn.execute(
        "SELECT id, name FROM battery ORDER BY id").fetchall()] == [
        (2, "new-a"), (3, "new-b")
    ]
    assert conn.execute("SELECT COUNT(*) FROM other").fetchone()[0] == 1
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE ?",
        (sync.SHADOW_PREFIX + "%",),
    ).fetchall() == []
    conn.close()


def test_old_table_survives_failure_and_shadow_cleaned(tmp_path, patched_columns):
    db_path = tmp_path / "app.db"
    conn = get_sqlite_connection(str(db_path), timeout=1, isolation_level=None)
    conn.execute("CREATE TABLE battery (id INTEGER, name TEXT)")
    conn.execute("INSERT INTO battery VALUES (1, 'old')")

    cursor = _FakeCursor([[(2, "new-a")], RuntimeError("upstream read interrupted")])
    with pytest.raises(RuntimeError, match="upstream read interrupted"):
        sync.sync_table(_FakePgConn(cursor), conn, "app", "battery")

    assert [tuple(r) for r in conn.execute("SELECT id, name FROM battery").fetchall()] == [(1, "old")]
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE ?",
        (sync.SHADOW_PREFIX + "%",),
    ).fetchall() == []
    conn.close()


def test_shadow_tables_are_hidden_from_table_enumeration():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE battery (id INTEGER)")
    conn.execute("CREATE TABLE __pg_sync_shadow__battery (id INTEGER)")
    assert list_table_names(conn) == ["battery"]
    conn.close()
