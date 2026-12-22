# -*- coding: utf-8 -*-
"""WhatsApp 作业文件的原子写入（多进程共享信箱）。

为什么需要重试（2026-12-22）：Windows 上 `os.replace` 目标文件只要被杀软扫描、
备份软件或消费端 `open()` 短暂占用，就会抛 `PermissionError: [WinError 5]`
（EPERM）。当天 `eflow_5g_assign` 已成功派单，却因写
`notify_job.json.<pid>.tmp -> notify_job.json` 这一次 rename 失败而整轮标失败。

这里用「唯一临时文件名 + 有限退避重试 + 失败清理」消除这类瞬时共享冲突：
  - 临时文件名带 pid 与 uuid，避免同进程多线程/多进程写同一临时文件；
  - 只对可重试的 Windows 共享冲突（WinError 5/32/33 或 PermissionError）退避；
  - 重试仍失败时删除临时文件，不把垃圾留在信箱目录。

注意：这不是数据库事务。多个生产者同时写同一信箱仍遵循「最后一次覆盖」的
原有约定（告警通道只关心最新一单），本模块只保证单次写入的原子性与健壮性。
"""
from __future__ import annotations

import errno
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger("job_file_io")

# 约 2.5 秒总窗口：足够跨过杀软扫描/一次读取的短暂占用，又不把 worker 卡死。
DEFAULT_RETRIES = 6
DEFAULT_BASE_DELAY = 0.05
DEFAULT_MAX_DELAY = 0.8

_RETRYABLE_WINERRORS = {5, 32, 33}  # ERROR_ACCESS_DENIED / SHARING_VIOLATION / LOCK_VIOLATION


def _is_retryable_replace_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if not isinstance(exc, OSError):
        return False
    return (
        getattr(exc, "winerror", None) in _RETRYABLE_WINERRORS
        or exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY)
    )


def write_job_file_atomic(
    path: Path,
    data: Any,
    *,
    retries: int = DEFAULT_RETRIES,
    base_delay: float = DEFAULT_BASE_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
) -> None:
    """把 JSON 作业写入 `path`：写唯一临时文件 → `os.replace`，瞬时冲突有限重试。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                # 某些网络盘/受限文件系统不支持 fsync；写入本身已完成，不因此失败。
                pass

        attempts = max(1, int(retries))
        for attempt in range(attempts):
            try:
                os.replace(str(tmp), str(path))
                return
            except OSError as exc:
                if attempt >= attempts - 1 or not _is_retryable_replace_error(exc):
                    raise
                delay = min(max_delay, base_delay * (2 ** attempt))
                logger.warning(
                    "[JobFile] 替换 %s 遇瞬时占用（第 %d/%d 次）：%s；%.2fs 后重试",
                    path.name, attempt + 1, attempts, exc, delay,
                )
                time.sleep(delay)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            logger.warning("[JobFile] 清理临时文件失败: %s", tmp, exc_info=True)
