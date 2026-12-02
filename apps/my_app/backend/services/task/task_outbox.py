# -*- coding: utf-8 -*-
"""本地待补队列（outbox）—— 主库写失败时的兜底通道。

背景（2026-12-02 ran_kpi_15mins_sync 近 3 小时空窗事故）
-----------------------------------------------------
生产以 ``MY_APP_DB_MODE=pg`` 运行，``task_queue`` / ``task_execution_log`` 都在
远端 PG（192.168.100.20:5432）。PG 短时连接超时会造成两个写同时失败：

  - worker ``_finish()`` 回写 ``task_queue`` 的 running→done 失败（只打 warning）；
  - ``task_runner._save_task_result()`` 写 ``task_execution_log`` 同样失败。

后果：任务实际**已成功**、数据也落了远端 SQLite，但队列行永久停在 ``running``。
单飞保护据此把后续每一轮调度全部挡掉（事故中 17:51~20:21 连续 12 轮），
auto_retry 既扫不到（它只认 failed）也补不了漏跑（队列有 running 占位），
空窗一直持续到 worker 重启触发回收。

做法
----
写失败时把「待写记录」落到**本地** SQLite（``db/app.db``，与 credentials /
email_recipients 等本地权威表同库，不受 DB_MODE 路由影响），由 worker 主循环
周期调用 :func:`flush` 重放：

  - 重放成功即删除本地记录；
  - 主库仍不可用则保留，下一轮再试；
  - 超过 TTL（默认 3 天）或重试上限后丢弃并告警，避免无限增长。

设计约束
--------
- 只依赖 ``backend.database``，**不反向依赖** task_runner / worker，避免循环导入。
- :func:`enqueue` / :func:`flush` 内部吞掉所有异常：兜底通道本身不能拖垮任务完成路径。
- 幂等：``queue_finish`` 用 ``WHERE status='running' AND worker_pid=?`` 守卫；
  ``task_log`` 按 (task_id, started_at, trigger_type) 查重，重复重放不会写两行。
- 默认开启；``MY_APP_TASK_OUTBOX_ENABLED=0`` 可整体关闭。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from backend.database import DB_PATH, get_raw_connection, get_sqlite_connection

logger = logging.getLogger("task_outbox")

_ENABLED = os.environ.get("MY_APP_TASK_OUTBOX_ENABLED", "1").strip() != "0"
_TTL_DAYS = 3
_MAX_RETRY = 20

# 本地权威库：与 credential_store 一致，固定 apps/my_app/db/app.db，不走 DB_MODE 路由。
# MY_APP_OUTBOX_DB 仅供隔离测试/特殊部署覆盖。
_LOCAL_DB_PATH = Path(
    os.environ.get("MY_APP_OUTBOX_DB", "").strip()
    or (Path(__file__).resolve().parents[3] / "db" / "app.db")
)


def _ensure_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS task_outbox (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            kind        TEXT NOT NULL,
            payload     TEXT NOT NULL,
            dedup_key   TEXT NOT NULL,
            created_at  TEXT NOT NULL,
            retry_count INTEGER NOT NULL DEFAULT 0,
            last_error  TEXT
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_task_outbox_dedup ON task_outbox(dedup_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_task_outbox_created ON task_outbox(created_at)"
    )


def enqueue(kind: str, payload: dict, dedup_key: str | None = None) -> bool:
    """把一条待写记录暂存到本地。返回是否成功入队（失败不抛异常）。"""
    if not _ENABLED:
        return False
    try:
        if not dedup_key:
            digest = hashlib.sha1(
                json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
            ).hexdigest()[:16]
            dedup_key = f"{kind}:{digest}"
        body = json.dumps(payload, ensure_ascii=False, default=str)
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=10) as conn:
            _ensure_table(conn)
            conn.execute(
                "INSERT OR IGNORE INTO task_outbox (kind, payload, dedup_key, created_at) "
                "VALUES (?, ?, ?, ?)",
                (kind, body, dedup_key, datetime.now().isoformat()),
            )
        return True
    except Exception as e:  # noqa: BLE001 - 兜底通道不能拖垮调用方
        logger.warning(f"outbox 入队失败 (kind={kind}): {e}")
        return False


def _apply(conn, kind: str, payload: dict) -> None:
    """把一条记录重放到主库（PG/SQLite 双模连接）。失败由调用方回滚并重试。"""
    if kind == "queue_finish":
        conn.execute(
            "UPDATE task_queue SET status = ?, finished_at = ?, result_json = ?, error = ? "
            "WHERE id = ? AND status = 'running' AND worker_pid = ?",
            (
                payload.get("status"),
                payload.get("finished_at"),
                payload.get("result_json"),
                payload.get("error"),
                payload.get("queue_id"),
                payload.get("worker_pid"),
            ),
        )
        return

    if kind == "task_log":
        exists = conn.execute(
            "SELECT 1 FROM task_execution_log "
            "WHERE task_id = ? AND started_at = ? AND trigger_type = ? LIMIT 1",
            (payload.get("task_id"), payload.get("started_at"), payload.get("trigger")),
        ).fetchone()
        if exists:
            return
        conn.execute(
            "INSERT INTO task_execution_log "
            "(task_id, task_name, category, trigger_type, success, started_at, completed_at, "
            " elapsed_seconds, result_json, error, error_trace) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                payload.get("task_id"),
                payload.get("task_name"),
                payload.get("category"),
                payload.get("trigger"),
                1 if payload.get("success") else 0,
                payload.get("started_at"),
                payload.get("completed_at"),
                payload.get("elapsed_seconds"),
                payload.get("result_json"),
                payload.get("error"),
                payload.get("error_trace"),
            ),
        )
        return

    raise ValueError(f"未知 outbox kind: {kind}")


def flush(max_rows: int = 20) -> dict:
    """尝试把本地待补记录重放到主库。返回 {"ok": n, "failed": m}。"""
    if not _ENABLED:
        return {"ok": 0, "failed": 0}

    ok = 0
    failed = 0
    try:
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=10) as conn:
            _ensure_table(conn)
            rows = conn.execute(
                "SELECT id, kind, payload FROM task_outbox ORDER BY id LIMIT ?",
                (max_rows,),
            ).fetchall()
            if not rows:
                return {"ok": 0, "failed": 0}

            done_ids: list[int] = []
            bump_rows: list[tuple[int, str]] = []
            try:
                # 主库一次连接批量重放；整体不可用时本轮全部顺延。
                with get_raw_connection(DB_PATH, timeout=15) as main:
                    for row in rows:
                        rid, kind, payload_text = row[0], row[1], row[2]
                        try:
                            _apply(main, kind, json.loads(payload_text))
                            main.commit()
                            done_ids.append(rid)
                            ok += 1
                        except Exception as e:  # noqa: BLE001 - 单条失败不阻塞其它记录
                            try:
                                main.rollback()
                            except Exception:
                                pass
                            bump_rows.append((rid, str(e)[:300]))
                            failed += 1
            except Exception as e:  # noqa: BLE001 - 主库整体不可用
                logger.warning(f"outbox 重放跳过（主库不可用）: {e}")
                return {"ok": 0, "failed": len(rows)}

            if done_ids:
                conn.executemany(
                    "DELETE FROM task_outbox WHERE id = ?", [(i,) for i in done_ids]
                )
            if bump_rows:
                conn.executemany(
                    "UPDATE task_outbox SET retry_count = retry_count + 1, last_error = ? "
                    "WHERE id = ?",
                    [(err, rid) for rid, err in bump_rows],
                )
            # 清理超期/超限记录（避免 PG 长期不可用时本地表无限增长）
            cutoff = (datetime.now() - timedelta(days=_TTL_DAYS)).isoformat()
            dropped = conn.execute(
                "DELETE FROM task_outbox WHERE created_at < ?", (cutoff,)
            ).rowcount
            over = conn.execute(
                "DELETE FROM task_outbox WHERE retry_count > ?", (_MAX_RETRY,)
            ).rowcount
            if dropped or over:
                logger.warning(
                    f"outbox 清理过期记录 {dropped} 条、超重试上限 {over} 条"
                )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"outbox flush 失败: {e}")
    return {"ok": ok, "failed": failed}


def pending_count() -> int:
    """当前积压条数（供健康检查/诊断使用）。"""
    try:
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=10) as conn:
            _ensure_table(conn)
            row = conn.execute("SELECT COUNT(*) FROM task_outbox").fetchone()
            return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001
        return -1
