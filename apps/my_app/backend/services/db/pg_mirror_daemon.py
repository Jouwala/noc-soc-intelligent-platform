# -*- coding: utf-8 -*-
"""本机 PG 镜像的后台守护线程（从 `pg_mirror.py` 拆出，控制单文件体积）。

为什么不做成 `TASK_SPECS` 任务：镜像要每 5 分钟跑，且不能被 worker 分组里的
长任务（`pg_to_sqlite_sync` 9~20 分钟、`eflow_sync` 数分钟）堵住；单独为它
开一个 worker 组要同步改五处（watchdog / start_hidden.ps1 / restart_workers.py /
start.bat / 前端帮助），代价与收益不成比例。看板镜像已有 daemon 先例
（`native_board_mirror_sync.start_mirror_daemon`）。
"""
from __future__ import annotations

import ast
import logging
import os
import threading
import time

from backend.services.child_runner import run_module

logger = logging.getLogger("pg_mirror")

#: 单轮镜像的子进程超时。正常一轮 10~25 秒；卡死时到点杀掉，下一轮再来，
#: 不再把 API 进程的线程/GIL 拖住。
_CHILD_TIMEOUT_SEC = 240.0


def _summary_from_child(stdout: str) -> dict:
    """解析并校验 CLI 摘要；只解析最后一行，不执行任何代码。"""
    lines = [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
    if not lines:
        return {}
    try:
        value = ast.literal_eval(lines[-1])
    except (ValueError, SyntaxError):
        return {}
    if not isinstance(value, dict):
        return {}
    # CLI 协议的最小字段集：缺摘要时不能被守护线程误记成 0 表成功。
    if not isinstance(value.get("ok"), bool):
        return {}
    if not isinstance(value.get("tables"), int) or not isinstance(value.get("rows"), int):
        return {}
    if "failures" in value and not isinstance(value["failures"], list):
        return {}
    return value


def _run_mirror_child() -> dict:
    """在独立 Python 子进程里跑一整轮镜像，父进程只等待并解析摘要。"""
    try:
        cp = run_module("backend.services.db.pg_mirror", timeout=_CHILD_TIMEOUT_SEC)
    except Exception as e:  # noqa: BLE001 - 超时/起不来都只影响本轮
        logger.error("[PG-MIRROR] 独立子进程本轮失败（下一轮重试）：%s", e)
        return {"ok": False, "error": str(e)}
    out = _summary_from_child(cp.stdout)
    if not out:
        tail = (cp.stderr or "").strip()[-500:]
        reason = f"returncode={cp.returncode}" if cp.returncode else "摘要协议无效"
        logger.error("[PG-MIRROR] 独立子进程失败（下一轮重试）：%s %s", reason, tail)
        return {"ok": False, "error": reason}
    return out


# ----------------------------------------------------------------------
# 后台常驻守护（与 native_board_mirror_sync.start_mirror_daemon 同款）
# ----------------------------------------------------------------------
# 为什么不登记成 TASK_SPECS 任务：镜像要每 5 分钟跑、且不能被 worker 分组的
# 长任务（pg_to_sqlite_sync 9~20 分钟、eflow_sync 数分钟）堵住；单独为它开一个
# worker 组要同步改五处（watchdog / start_hidden.ps1 / restart_workers.py /
# start.bat / 前端帮助），代价与收益不成比例。看板镜像已有 daemon 先例。
_daemon_lock = threading.Lock()
_daemon_started = False


def start_mirror_daemon(initial_delay: float = 30.0,
                        interval: float = 300.0) -> bool:
    """启动后台镜像线程；返回是否真的启动了（重复调用 / 隔离副本 / 关闭时 False）。"""
    global _daemon_started
    # 2026-12-26 本地权威收口后默认关闭：远程写默认关，镜像再拉旧远端会覆盖本机。
    if os.environ.get("PG_MIRROR_DAEMON", "0").strip().lower() in ("0", "false", "no", "off"):
        return False
    if os.environ.get("PG_MIRROR_ENABLED", "0").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        from backend.database import DB_MODE

        if DB_MODE != "pg":
            return False
    except Exception:  # noqa: BLE001 — 数据层不可用时不启动
        return False
    try:
        from backend.services.env_role import is_isolated_copy

        if is_isolated_copy():
            logger.info("[PG-MIRROR] 隔离副本不启动镜像守护（避免打生产远端）")
            return False
    except Exception:  # noqa: BLE001
        pass

    with _daemon_lock:
        if _daemon_started:
            return False
        _daemon_started = True

    def _loop() -> None:
        time.sleep(max(0.0, initial_delay))
        while True:
            t0 = time.time()
            try:
                # 隔离到独立子进程：SQLite 读取、Python 组装行与 PG 写入都不再占用
                # API 进程的 GIL/事件循环（2026-12-16 问答助手延迟事件）。
                out = _run_mirror_child()
                if out.get("failures"):
                    logger.warning("[PG-MIRROR] %d 张表失败：%s",
                                   len(out["failures"]), out["failures"][:3])
                elif out.get("ok") is False:
                    logger.warning("[PG-MIRROR] 本轮未完成（下一轮重试）：%s",
                                   str(out.get("error") or "")[:300])
                else:
                    logger.info("[PG-MIRROR] 完成（独立子进程）：%d 表 / %d 行 / %.1fs",
                                out.get("tables", 0), out.get("rows", 0),
                                time.time() - t0)
            except Exception as e:  # noqa: BLE001 — 守护线程绝不退出
                logger.error("[PG-MIRROR] 本轮异常（下一轮重试）：%s", e)
            time.sleep(max(30.0, interval))

    threading.Thread(target=_loop, name="pg-mirror", daemon=True).start()
    logger.info("[PG-MIRROR] 后台镜像已启动：每 %.0fs 一轮", interval)
    return True
