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
- 跨进程单飞：:func:`flush` 先取本地文件锁，同机 10 个 worker 不会同时重放同一批
  记录（:func:`_apply` 的查重是「先查后插」，两个进程并发会各插一行）。
- 回收协同：:func:`has_pending` 供僵尸 running 回收判断「终态是否还在路上」，
  避免回收抢先判 failed 把成功的任务变成失败并被 auto_retry 重跑。
- 默认开启；``MY_APP_TASK_OUTBOX_ENABLED=0`` 可整体关闭。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import contextmanager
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

#: flush 单飞锁文件（与本地库同目录，同样不进仓库）。
_LOCK_PATH = _LOCAL_DB_PATH.with_name(_LOCAL_DB_PATH.name + ".outbox.lock")


@contextmanager
def _flush_lock():
    """跨进程单飞：同一时刻只允许一个 worker 重放本地待补队列。

    为什么必须加（2026-12-02 独立审核发现）：同机跑 10 个分组 worker，每个主
    循环都每 30s 调一次 :func:`flush`。flush 是「读一批 → 逐条写主库 → 删除」，
    没有认领或加锁；PG 恢复瞬间两个进程完全可能读到同一批 ``task_log`` 记录，
    而 ``_apply`` 的 ``SELECT 1 ... LIMIT 1`` + ``INSERT`` 是两步（``task_execution_log``
    没有唯一索引），查重双双落空 → 各插一行 → 执行日志重复，失败横幅多算。

    拿不到锁直接跳过本轮（返回 ``skipped``），下一拍再试，不影响正确性。
    跨平台：Windows 用 ``msvcrt.locking``，其余用 ``fcntl.flock``，都是非阻塞。
    """
    handle = None
    acquired = False
    try:
        handle = open(_LOCK_PATH, "a+b")
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        acquired = True
    except Exception:  # noqa: BLE001 - 拿不到锁/锁文件不可用都按「本轮跳过」处理
        acquired = False
    try:
        yield acquired
    finally:
        if handle is not None:
            if acquired:
                try:
                    if os.name == "nt":
                        import msvcrt

                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except Exception:  # noqa: BLE001
                    pass
            try:
                handle.close()
            except Exception:  # noqa: BLE001
                pass


def has_pending(dedup_key: str) -> bool:
    """本地是否有这条待补记录（供僵尸 running 回收判断「终态是否还在路上」）。

    2026-12-02 独立审核发现的抢跑：事故场景里 ``_finish`` 失败后终态落在本地
    outbox，而回收线程看到「pid 活着但心跳已空闲」会立刻把该行判 failed 并补写
    失败日志。随后 outbox 重放的成功终态因 ``WHERE status='running'`` 命中 0 行而
    被当成功删除，成功日志又被失败日志查重挡住 → 一个**已经成功**的同步任务在
    队列里变成 failed，auto_retry 据此重跑（历史上最忌讳的重复执行）。
    回收方在判失败前先问一句「这条终态是不是还在 outbox 里等重放」，有就先不动。
    """
    if not _ENABLED:
        return False
    try:
        # 只读查询，**不建表**：这个函数在僵尸回收的循环里逐行调用，建表语句会拿
        # 本地库的写锁（与正在重放的 flush 抢），而「表不存在」本身就等于没积压。
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=5) as conn:
            row = conn.execute(
                "SELECT 1 FROM task_outbox WHERE dedup_key = ? LIMIT 1", (dedup_key,)
            ).fetchone()
            return row is not None
    except Exception:  # noqa: BLE001 - 查询失败（含表未建）按「没有」处理，保持原回收行为
        return False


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


def _apply(conn, kind: str, payload: dict) -> int:
    """把一条记录重放到主库（PG/SQLite 双模连接）。

    返回「影响行数」语义：``queue_finish`` 为 UPDATE 命中的行数（0 = 守卫未命中，
    该行已被别的路径处置），``task_log`` 为 1（新插入）/0（查重命中，已存在）。
    调用方据此区分「写成功」与「无事可做」，避免把 no-op 当成功静默吞掉。
    """
    if kind == "queue_finish":
        cur = conn.execute(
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
        return int(getattr(cur, "rowcount", -1))

    if kind == "task_log":
        exists = conn.execute(
            "SELECT 1 FROM task_execution_log "
            "WHERE task_id = ? AND started_at = ? AND trigger_type = ? LIMIT 1",
            (payload.get("task_id"), payload.get("started_at"), payload.get("trigger")),
        ).fetchone()
        if exists:
            return 0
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
        return 1

    raise ValueError(f"未知 outbox kind: {kind}")


def flush(max_rows: int = 20) -> dict:
    """尝试把本地待补记录重放到主库（跨进程单飞）。

    返回 ``{"ok": n, "failed": m, "skipped": bool}``；``skipped=True`` 表示别的
    worker 正持有重放锁，本轮让路（下一次 flush 再来，不影响正确性）。
    """
    if not _ENABLED:
        return {"ok": 0, "failed": 0, "skipped": False}
    with _flush_lock() as acquired:
        if not acquired:
            return {"ok": 0, "failed": 0, "skipped": True}
        return _flush_locked(max_rows)


def _flush_locked(max_rows: int = 20) -> dict:
    """实际的批量重放（调用方必须已持有 :func:`_flush_lock`）。"""
    ok = 0
    failed = 0
    try:
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=10) as conn:
            _ensure_table(conn)
            rows = conn.execute(
                "SELECT id, kind, payload, last_error FROM task_outbox ORDER BY id LIMIT ?",
                (max_rows,),
            ).fetchall()
            if not rows:
                return {"ok": 0, "failed": 0, "skipped": False}

            done_ids: list[int] = []
            bump_rows: list[tuple[int, str]] = []
            conflict_rows: list[tuple[int, str]] = []
            try:
                # 主库一次连接批量重放；整体不可用时本轮全部顺延。
                with get_raw_connection(DB_PATH, timeout=15) as main:
                    for row in rows:
                        rid, kind, payload_text, prev_err = row[0], row[1], row[2], row[3]
                        try:
                            payload = json.loads(payload_text)
                            matched = _apply(main, kind, payload)
                            conflict = None
                            if kind == "queue_finish" and matched == 0:
                                _st = main.execute(
                                    "SELECT status FROM task_queue WHERE id = ?",
                                    (payload.get("queue_id"),),
                                ).fetchone()
                                _cur = _st[0] if _st else "missing"
                                if payload.get("status") == "done" and _cur == "failed":
                                    conflict = (
                                        f"queue_id={payload.get('queue_id')} 实际成功但队列已判 "
                                        f"failed，成功结果未落库，需人工核对 task_execution_log"
                                    )
                            main.commit()
                            if conflict:
                                # 冲突记录**不删**（删了就等于把成功结果永久丢掉），
                                # 也不累加 retry_count（重试不会自愈），由 TTL 兜底清理。
                                # 同一错误只在首次出现时打 error，避免每 30s 刷屏。
                                conflict_rows.append((rid, conflict[:300]))
                                failed += 1
                                if prev_err != conflict[:300]:
                                    logger.error(f"outbox 终态冲突：{conflict}")
                            else:
                                done_ids.append(rid)
                                ok += 1
                                if kind == "queue_finish" and matched == 0:
                                    _st = main.execute(
                                        "SELECT status FROM task_queue WHERE id = ?",
                                        (payload.get("queue_id"),),
                                    ).fetchone()
                                    logger.info(
                                        f"outbox 终态无需重放：queue_id={payload.get('queue_id')} "
                                        f"当前 status={_st[0] if _st else 'missing'}"
                                        f"（守卫未命中，按已完成处理）"
                                    )
                        except Exception as e:  # noqa: BLE001 - 单条失败不阻塞其它记录
                            try:
                                main.rollback()
                            except Exception:
                                pass
                            bump_rows.append((rid, str(e)[:300]))
                            failed += 1
            except Exception as e:  # noqa: BLE001 - 主库整体不可用
                logger.warning(f"outbox 重放跳过（主库不可用）: {e}")
                return {"ok": 0, "failed": len(rows), "skipped": False}

            if conflict_rows:
                conn.executemany(
                    "UPDATE task_outbox SET last_error = ? WHERE id = ?",
                    [(msg, rid) for rid, msg in conflict_rows],
                )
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
    return {"ok": ok, "failed": failed, "skipped": False}


def pending_count() -> int:
    """当前积压条数（供健康检查/诊断使用）。"""
    try:
        with get_sqlite_connection(str(_LOCAL_DB_PATH), timeout=10) as conn:
            _ensure_table(conn)
            row = conn.execute("SELECT COUNT(*) FROM task_outbox").fetchone()
            return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001
        return -1
