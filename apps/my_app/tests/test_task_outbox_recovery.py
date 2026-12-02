# -*- coding: utf-8 -*-
"""本地 outbox / 心跳回收的回归测试（2026-12-02 ran_kpi 3 小时空窗事故的修复）。

真正的场景在 ``_outbox_recovery_scenarios.py`` 里，**必须在子进程执行**：
``backend.database`` 在 import 时就按环境变量定死 ``DB_PATH`` / ``DB_MODE``，
同进程内换库会让其它用例互相污染，也只有子进程能保证不碰线上 app.db。

覆盖：
  1. 心跳早于认领、或行龄不足时，不得把 running 判成僵尸（误杀刚启动的任务）；
  2. 本地 outbox 里还有该行的待补终态时，回收不得抢先判 failed
     （否则已成功的任务被记成失败，auto_retry 会重复执行同步任务）——
     这一条**走完整个 `_recover_stale_running()`**，pid 存活 / pid 已死 /
     started_at 为空三条分支各验一遍；
  3. task_log 重复重放不产生重复行；已 done 的行不会被旧终态覆盖；
  4. 多个 worker 并发 flush 时后到者让路（跨进程单飞）；
  5. 成功终态撞上已 failed 的行时，记录保留待人工核对，不当成功删掉；
  6. `_finish` 生成的 dedup_key 与回收方 `has_pending` 的查询口径一致。

运行：``cd apps/my_app && python -m pytest tests/test_task_outbox_recovery.py -q``
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCENARIO = Path(__file__).with_name("_outbox_recovery_scenarios.py")


def test_outbox_and_orphan_gates(tmp_path):
    env = os.environ.copy()
    env.update({
        "MY_APP_DB_MODE": "sqlite",
        "MY_APP_DB_PATH": str(tmp_path / "main.db"),
        "MY_APP_OUTBOX_DB": str(tmp_path / "outbox.db"),
        "MY_APP_TASK_OUTBOX_ENABLED": "1",
        "MY_APP_WORKER_STATE_ENABLED": "1",
    })
    proc = subprocess.run(
        [sys.executable, str(SCENARIO), str(tmp_path)],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, (
        f"场景脚本失败（rc={proc.returncode}）\n--- stdout ---\n{proc.stdout}\n"
        f"--- stderr ---\n{proc.stderr}"
    )
    assert "OUTBOX_ORPHAN_TEST_OK" in proc.stdout
