#!/usr/bin/env python
"""把 my_app 本地权威表与门户 auth 库做成一致性 SQLite 快照。

为什么不能直接复制 .db 文件
----------------------------
1. 门户 auth 库使用 WAL；运行中直接拷贝主文件会漏掉尚未 checkpoint 的事务。
2. my_app 的 `db/app.db` 约 16 GB，绝大多数表来自 PG 镜像；真正不可再从 PG
   重建的是三张本地权威表（credentials / task_schedule_config / email_recipients）。
   每晚复制整库既慢又没有额外价值，因此只按同一读事务导出这三张表。

本脚本只做快照和本地校验，不连接上游、不打印任何行内容：
- `local-authority.db`：三张本地权威表的 schema + 数据 + 索引/触发器；
- `portal-auth.db`：用 sqlite3 在线 backup API 做整库一致快照（包含 WAL 中已提交事务）；
- `sqlite-meta.json`：表数量/行数/完整性检查结果，不含账号、口令或会话值。

快照写入调用方给的 staging 目录；调用方（daily_backup.ps1）在所有组件成功后才
把整个 staging 发布成正式备份集。失败时由调用方清理 staging，不删除旧备份。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

AUTHORITY_TABLES = ("credentials", "task_schedule_config", "email_recipients")

# 计划任务里的 Python 输出会被重定向到管道；Windows 上默认 stdout 是 cp1252/cp936，
# 打印中文会 UnicodeEncodeError。与 local_authority_tools.py 一样显式用 UTF-8。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"找不到 SQLite 数据库：{path}")
    uri = "file:%s?mode=ro" % path.as_posix()
    con = sqlite3.connect(uri, uri=True, timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    return con


def _integrity(con: sqlite3.Connection) -> str:
    row = con.execute("PRAGMA integrity_check").fetchone()
    return str(row[0]) if row else "no-result"


def snapshot_local_authority(source: Path, dest: Path) -> dict:
    """按一个读事务导出三张本地权威表；返回各表行数。"""
    if dest.exists():
        raise FileExistsError(f"目标已存在，拒绝覆盖：{dest}")
    src = _read_only(source)
    try:
        src.isolation_level = None
        src.execute("BEGIN")
        tables: list[tuple[str, str, list[str], list[tuple], list[str]]] = []
        try:
            for table in AUTHORITY_TABLES:
                row = src.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if not row or not row[0]:
                    raise RuntimeError(f"源库缺少本地权威表：{table}")
                cols = [r[1] for r in src.execute(f"PRAGMA table_info({_quote(table)})")]
                if not cols:
                    raise RuntimeError(f"无法读取表列：{table}")
                select_cols = ",".join(_quote(c) for c in cols)
                rows = src.execute(f"SELECT {select_cols} FROM {_quote(table)}").fetchall()
                extras = [
                    r[0]
                    for r in src.execute(
                        "SELECT sql FROM sqlite_master "
                        "WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL "
                        "ORDER BY type DESC, name",
                        (table,),
                    )
                ]
                tables.append((table, str(row[0]), cols, rows, extras))
        finally:
            src.execute("ROLLBACK")
    finally:
        src.close()

    dest_con = sqlite3.connect(str(dest))
    try:
        for _table, ddl, _cols, _rows, _extras in tables:
            dest_con.execute(ddl)
        counts: dict[str, int] = {}
        for table, _ddl, cols, rows, _extras in tables:
            placeholders = ",".join("?" for _ in cols)
            dest_con.executemany(
                f"INSERT INTO {_quote(table)} ({','.join(_quote(c) for c in cols)}) "
                f"VALUES ({placeholders})",
                rows,
            )
            counts[table] = len(rows)
        for _table, _ddl, _cols, _rows, extras in tables:
            for ddl in extras:
                dest_con.execute(ddl)
        dest_con.commit()
        if _integrity(dest_con) != "ok":
            raise RuntimeError("本地权威快照 integrity_check 不是 ok")
        for table, expected in counts.items():
            actual = dest_con.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()[0]
            if int(actual) != expected:
                raise RuntimeError(f"本地权威快照行数不一致：{table} {actual} != {expected}")
        return counts
    finally:
        dest_con.close()


def snapshot_portal_auth(source: Path, dest: Path) -> dict:
    """用在线 backup API 做整库一致快照（自动包含 WAL 中已提交的事务）。"""
    if dest.exists():
        raise FileExistsError(f"目标已存在，拒绝覆盖：{dest}")
    src = _read_only(source)
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        dst.commit()
        if _integrity(dst) != "ok":
            raise RuntimeError("门户 auth 快照 integrity_check 不是 ok")
        table_count = int(
            dst.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
        )
        return {"table_count": table_count, "integrity_check": "ok"}
    finally:
        dst.close()
        src.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite 一致性快照")
    parser.add_argument("--app-db", required=True, help="my_app db/app.db")
    parser.add_argument("--portal-db", required=True, help="门户 portal-auth.db")
    parser.add_argument("--out-dir", required=True, help="已创建的空 staging 目录")
    parser.add_argument("--meta-out", required=True, help="sqlite-meta.json 输出路径")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    if not out_dir.is_dir():
        raise FileNotFoundError(f"staging 目录不存在：{out_dir}")
    app_db = Path(args.app_db)
    portal_db = Path(args.portal_db)

    local_missing_before = [p.name for p in (app_db, portal_db) if not p.is_file()]
    if local_missing_before:
        raise FileNotFoundError("缺少本地数据库：" + "、".join(local_missing_before))

    authority_counts = snapshot_local_authority(app_db, out_dir / "local-authority.db")
    portal_meta = snapshot_portal_auth(portal_db, out_dir / "portal-auth.db")
    meta = {
        "schema_version": 1,
        "created_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "local_authority": {
            "file": "local-authority.db",
            "source": app_db.name,
            "tables": authority_counts,
            "integrity_check": "ok",
        },
        "portal_auth": {
            "file": "portal-auth.db",
            "source": portal_db.name,
            **portal_meta,
        },
    }
    meta_path = Path(args.meta_out)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        "SQLite 快照完成：local-authority=%d 表，portal-auth=%d 表（均 integrity_check=ok）"
        % (len(authority_counts), portal_meta["table_count"])
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - 命令行入口给出非零退出码
        print(f"[FAIL] SQLite 快照失败：{exc}")
        raise SystemExit(1)
