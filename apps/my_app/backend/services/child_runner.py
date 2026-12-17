# -*- coding: utf-8 -*-
"""在独立子进程中运行后台重任务的小工具。

丢包看板预热与 PG 镜像原先都在 API 进程内跑 CPU/IO 重活，会抢占事件循环
资源，导致同一时刻的轻量接口（包括问答助手查工单统计）被拖慢数秒。
这里只负责起子进程、传环境、捕获输出；业务仍留在各自模块里。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# backend/services/child_runner.py -> apps/my_app
APP_ROOT = Path(__file__).resolve().parents[2]
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def child_python() -> str:
    """子进程解释器：生产后端跑在 pythonw.exe 下，优先用同目录的 python.exe。

    pythonw 没有控制台，部分子进程管道/日志行为不稳定；同目录 python.exe 与
    当前解释器是同一套环境与依赖，适合带 stdout/stderr 管道的后台子进程。
    """
    exe = Path(sys.executable)
    if sys.platform == "win32" and exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)


def run_module(module: str, args: list[str] | None = None, *, timeout: float) -> subprocess.CompletedProcess:
    """`python -m <module> [args]`：捕获 UTF-8 输出，绝不继承 API 进程事件循环。"""
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        [child_python(), "-m", module, *(args or [])],
        cwd=str(APP_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )
