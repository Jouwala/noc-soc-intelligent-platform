# -*- coding: utf-8 -*-
"""P4 每日备份的 SQLite 快照回归测试（纯离线、标准库 sqlite3）。

只验证 ops/backup/sqlite_snapshot.py 的本地行为：
- 本地权威快照只包含 credentials / task_schedule_config / email_recipients，
  不复制 app.db 里的其他镜像表；
- 行数据与表结构保真、integrity_check=ok；已有目标拒绝覆盖；
- 门户 auth 在 WAL 模式、仍有未 checkpoint 事务时，在线备份也能拿到已提交数据。
"""
from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
_SNAPSHOT_PATH = REPO_ROOT / "ops" / "backup" / "sqlite_snapshot.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("p4_sqlite_snapshot", _SNAPSHOT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_app_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.executescript(
            """
            CREATE TABLE credentials (key TEXT PRIMARY KEY, username TEXT, secret TEXT, updated_at TEXT);
            CREATE TABLE task_schedule_config (
                task_id TEXT PRIMARY KEY, cron TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                manually_stopped INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
            CREATE TABLE email_recipients (key TEXT PRIMARY KEY, to_text TEXT, cc_text TEXT, updated_at TEXT);
            CREATE TABLE mirror_only (id INTEGER PRIMARY KEY, note TEXT);
            CREATE INDEX ix_credentials_updated_at ON credentials(updated_at);
            """
        )
        con.executemany(
            "INSERT INTO credentials(key, username, secret, updated_at) VALUES (?,?,?,?)",
            [("k1", "u1", "not-a-real-secret", "2026-12-31"), ("k2", "u2", None, "2026-12-31")],
        )
        con.executemany(
            "INSERT INTO task_schedule_config(task_id, cron, enabled, manually_stopped, updated_at) "
            "VALUES (?,?,?,?,?)",
            [("a", "0 1 * * *", 1, 0, "t1"), ("b", "0 2 * * *", 0, 1, "t2")],
        )
        con.execute(
            "INSERT INTO email_recipients(key, to_text, cc_text, updated_at) VALUES (?,?,?,?)",
            ("group", "a@example.invalid;b@example.invalid", None, "2026-12-31"),
        )
        con.execute("INSERT INTO mirror_only(id, note) VALUES (1, 'should-not-be-copied')")
        con.commit()
    finally:
        con.close()


def test_local_authority_snapshot_copies_only_three_tables(tmp_path):
    mod = _load_module()
    source = tmp_path / "app.db"
    dest = tmp_path / "local-authority.db"
    _make_app_db(source)

    counts = mod.snapshot_local_authority(source, dest)
    assert counts == {"credentials": 2, "task_schedule_config": 2, "email_recipients": 1}

    con = sqlite3.connect(str(dest))
    try:
        tables = {
            r[0]
            for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert tables == set(mod.AUTHORITY_TABLES)
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("SELECT COUNT(*) FROM credentials").fetchone()[0] == 2
        assert con.execute(
            "SELECT username FROM credentials WHERE key='k2'"
        ).fetchone()[0] == "u2"
        assert con.execute(
            "SELECT enabled, manually_stopped FROM task_schedule_config WHERE task_id='b'"
        ).fetchone() == (0, 1)
        # 非权威表与其中的数据不应进入快照
        with pytest.raises(sqlite3.OperationalError):
            con.execute("SELECT * FROM mirror_only").fetchall()
        # 显式索引一并保留，方便按更新时间排查
        indexes = {
            r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert "ix_credentials_updated_at" in indexes
    finally:
        con.close()


def test_local_authority_refuses_to_overwrite(tmp_path):
    mod = _load_module()
    source = tmp_path / "app.db"
    dest = tmp_path / "local-authority.db"
    _make_app_db(source)
    dest.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        mod.snapshot_local_authority(source, dest)
    assert dest.read_bytes() == b"existing"


def test_portal_auth_snapshot_includes_committed_wal_transaction(tmp_path):
    mod = _load_module()
    source = tmp_path / "portal-auth.db"
    dest = tmp_path / "portal-auth-snapshot.db"
    src = sqlite3.connect(str(source))
    try:
        src.execute("PRAGMA journal_mode=WAL")
        src.execute("PRAGMA wal_autocheckpoint=0")
        src.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
        src.execute("INSERT INTO users(name) VALUES ('before-wal')")
        src.commit()
        src.execute("INSERT INTO users(name) VALUES ('in-wal')")
        src.commit()
        # 保持写连接不关闭，验证快照是从已提交的 WAL 状态读取
        meta = mod.snapshot_portal_auth(source, dest)
    finally:
        src.close()
    assert meta["integrity_check"] == "ok"
    assert meta["table_count"] == 1
    con = sqlite3.connect(str(dest))
    try:
        names = [r[0] for r in con.execute("SELECT name FROM users ORDER BY id")]
        assert names == ["before-wal", "in-wal"]
    finally:
        con.close()
