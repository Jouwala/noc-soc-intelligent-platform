# -*- coding: utf-8 -*-
"""outbox / 心跳回收的场景脚本（由 test_task_outbox_recovery.py 在子进程里跑）。

为什么单独一个文件、并且必须跑在子进程里：``backend.database`` 在 **import 时**
就按环境变量定下 ``DB_PATH`` / ``DB_MODE``，同进程内无法为每个用例换库；子进程
才能拿到干净的隔离环境（临时 main.db + 临时 outbox.db），也不会污染线上 app.db。

覆盖 2026-12-02 独立审核发现的三个问题：
  A. 心跳早于认领 / 行龄不足时不得判僵尸（否则误杀刚启动的任务）
  B. outbox 有该行待补终态时不得抢先判 failed（否则成功的任务被记成失败并被
     auto_retry 重跑）
  C. 多个 worker 并发 flush 必须单飞（否则 task_execution_log 重复写入）

用法（一般由 pytest 调用）：
    MY_APP_DB_MODE=sqlite MY_APP_DB_PATH=<tmp>/main.db \
    MY_APP_OUTBOX_DB=<tmp>/outbox.db MY_APP_TASK_OUTBOX_ENABLED=1 \
    python tests/_outbox_recovery_scenarios.py <tmp_dir>
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

td = Path(sys.argv[1])
sys.path.insert(0, os.getcwd())
main_db = td / "main.db"

c = sqlite3.connect(main_db)
c.execute(
    "CREATE TABLE task_queue (id INTEGER PRIMARY KEY, task_id TEXT, trigger_type TEXT, "
    "status TEXT, created_at TEXT, started_at TEXT, finished_at TEXT, result_json TEXT, "
    "error TEXT, worker_pid INTEGER)"
)
c.execute(
    "CREATE TABLE task_execution_log (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, "
    "task_name TEXT, category TEXT, trigger_type TEXT, success INTEGER, started_at TEXT, "
    "completed_at TEXT, elapsed_seconds REAL, result_json TEXT, error TEXT, error_trace TEXT)"
)
c.commit()
c.close()

import backend.services.task.task_outbox as ob  # noqa: E402
import backend.worker as w  # noqa: E402

state_p = td / "worker_state_999.json"
w._state_file_for = lambda pid: state_p
assert w._ORPHAN_MIN_AGE >= 30, w._ORPHAN_MIN_AGE

now = datetime.now()
started_old = (now - timedelta(seconds=120)).isoformat()


def write_state(hb_dt, qid):
    state_p.write_text(
        json.dumps({"pid": 999, "queue_id": qid, "heartbeat_at": hb_dt.isoformat()}),
        encoding="utf-8",
    )


def reset_row(qid=9001, status="running", started=None):
    conn = sqlite3.connect(main_db)
    conn.execute("DELETE FROM task_queue WHERE id = ?", (qid,))
    conn.execute(
        "INSERT INTO task_queue (id, task_id, status, started_at, worker_pid) VALUES (?,?,?,?,?)",
        (qid, "ran_kpi_15mins_sync", status, started or started_old, 12345),
    )
    conn.commit()
    conn.close()


def clear_outbox():
    conn = sqlite3.connect(td / "outbox.db")
    try:
        conn.execute("DELETE FROM task_outbox")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    conn.close()


# ---------- A. 心跳时序 ----------
clear_outbox()
reset_row()

# A1 心跳早于认领（认领前的空闲心跳）→ 不能判僵尸
write_state(now - timedelta(seconds=180), None)
assert w._state_indicates_not_running(999, 9001, started_old) is False
assert w._looks_like_orphan(999, 9001, started_old) is False

# A2 心跳新鲜但行龄不足（刚认领）→ 不能判僵尸
young = datetime.now().isoformat()
write_state(datetime.now() + timedelta(seconds=1), None)
assert w._state_indicates_not_running(999, 9001, young) is True
assert w._looks_like_orphan(999, 9001, young) is False

# A3 心跳晚于认领 + 行龄足够 + 无 outbox → 判僵尸
assert w._looks_like_orphan(999, 9001, started_old) is True

# A4 心跳显示正在跑本行 → 不判
write_state(datetime.now() + timedelta(seconds=1), 9001)
assert w._looks_like_orphan(999, 9001, started_old) is False

# A5 无 started_at 的旧记录 → 不判（保守）
assert w._looks_like_orphan(999, 9001, None) is False

# ---------- B. outbox 待补时不抢跑 ----------
write_state(datetime.now() + timedelta(seconds=1), None)
assert ob.enqueue(
    "queue_finish",
    {
        "queue_id": 9001,
        "status": "done",
        "finished_at": now.isoformat(),
        "result_json": '{"total_rows": 858}',
        "error": None,
        "worker_pid": 12345,
    },
    dedup_key="queue_finish:9001",
) is True
assert ob.pending_count() == 1
assert w._looks_like_orphan(999, 9001, started_old) is False  # 终态还在路上，别动

# 重放后行变 done
res = ob.flush()
assert res == {"ok": 1, "failed": 0, "skipped": False}, res
conn = sqlite3.connect(main_db)
assert conn.execute("SELECT status FROM task_queue WHERE id=9001").fetchone()[0] == "done"
conn.close()
assert ob.pending_count() == 0

# ---------- C. 终态守卫：已 done 的行再重放不覆盖 ----------
assert ob.enqueue(
    "queue_finish",
    {"queue_id": 9001, "status": "failed", "finished_at": now.isoformat(),
     "result_json": None, "error": "late", "worker_pid": 12345},
    dedup_key="queue_finish:9001",
) is True
res = ob.flush()
assert res["ok"] == 1 and res["failed"] == 0, res
conn = sqlite3.connect(main_db)
assert conn.execute("SELECT status FROM task_queue WHERE id=9001").fetchone()[0] == "done", "成功态被覆盖"
conn.close()

# ---------- D. task_log 重放幂等 ----------
clear_outbox()
log_payload = {
    "task_id": "ran_kpi_15mins_sync", "task_name": "RAN", "category": "ran_ume",
    "trigger": "scheduled", "success": True, "started_at": "2026-12-02T22:00:00",
    "completed_at": "2026-12-02T22:00:17", "elapsed_seconds": 17.0,
    "result_json": '{"total_rows": 858}', "error": None, "error_trace": None,
}
key = "task_log:ran_kpi_15mins_sync:2026-12-02T22:00:00:scheduled"
assert ob.enqueue("task_log", log_payload, dedup_key=key) is True
assert ob.flush()["ok"] == 1
assert ob.enqueue("task_log", log_payload, dedup_key=key) is True
assert ob.flush()["ok"] == 1
conn = sqlite3.connect(main_db)
n = conn.execute("SELECT COUNT(*) FROM task_execution_log").fetchone()[0]
conn.close()
assert n == 1, f"重复重放写了 {n} 行"

# ---------- E. 跨进程单飞 ----------
clear_outbox()
holder = subprocess.Popen(
    [sys.executable, "-c",
     "import sys, time\n"
     "sys.path.insert(0, '.')\n"
     "import backend.services.task.task_outbox as ob\n"
     "with ob._flush_lock() as ok:\n"
     "    print('HELD' if ok else 'FAILED', flush=True)\n"
     "    time.sleep(6)\n"],
    cwd=os.getcwd(), env=os.environ.copy(), stdout=subprocess.PIPE, text=True,
)
line = holder.stdout.readline().strip()
assert line == "HELD", f"锁持有失败: {line}"
assert ob.enqueue("task_log", {**log_payload, "started_at": "2026-12-02T22:15:00"}, dedup_key="k-lock") is True
res = ob.flush()
assert res.get("skipped") is True, f"未单飞: {res}"
holder.wait(timeout=30)
# 锁释放后正常重放
res = ob.flush()
assert res["ok"] == 1 and res["skipped"] is False, res

# ---------- F. 走完整个 _recover_stale_running() ----------
# 前面几组只测判定函数；这一组真的调用回收函数，确认三条分支（pid 存活/已死/
# started_at 为空）都不会抢在 outbox 前面动终态。
import backend.services.task.task_runner as tr  # noqa: E402

w.DB_PATH = main_db
tr.DB_PATH = main_db
window_alive = {555: True, 666: False}
w._pid_alive = lambda pid: window_alive.get(int(pid), False)
tr._is_known_worker_pid = lambda pid: int(pid) in window_alive
w._is_stopping_flagged = lambda: False

clear_outbox()
conn = sqlite3.connect(main_db)
conn.execute("DELETE FROM task_queue")
conn.execute("DELETE FROM task_execution_log")
conn.commit()
conn.close()


def add_row(qid, started, pid):
    conn = sqlite3.connect(main_db)
    conn.execute(
        "INSERT INTO task_queue (id, task_id, status, started_at, worker_pid) VALUES (?,?,?,?,?)",
        (qid, f"other_task_{qid}", "running", started, pid),
    )
    conn.commit()
    conn.close()


def status_of(qid):
    conn = sqlite3.connect(main_db)
    s = conn.execute("SELECT status FROM task_queue WHERE id=?", (qid,)).fetchone()
    conn.close()
    return s[0] if s else None


old = (datetime.now() - timedelta(seconds=600)).isoformat()

# F1 pid 存活 + 心跳空闲 + 终态在 outbox → 回收必须让位
add_row(9101, old, 555)
write_state(datetime.now() + timedelta(seconds=1), None)
assert ob.enqueue(
    "queue_finish",
    {"queue_id": 9101, "status": "done", "finished_at": old, "result_json": None,
     "error": None, "worker_pid": 555},
    dedup_key="queue_finish:9101",
) is True
w._recover_stale_running()
assert status_of(9101) == "running", "终态在 outbox 时回收抢先改了状态"
# 重放后应落 done
ob.flush()
assert status_of(9101) == "done", status_of(9101)

# F2 pid 已死 + 终态在 outbox → 回收同样必须让位（旧实现只挡住了存活的）
add_row(9102, old, 666)
assert ob.enqueue(
    "queue_finish",
    {"queue_id": 9102, "status": "done", "finished_at": old, "result_json": None,
     "error": None, "worker_pid": 666},
    dedup_key="queue_finish:9102",
) is True
w._recover_stale_running()
assert status_of(9102) == "running", "pid 已死分支抢在 outbox 前面判了失败"
ob.flush()
assert status_of(9102) == "done", status_of(9102)

# F3 started_at 为空 + 心跳空闲 → 仍要能回收（旧口径兜底，不能被永久卡住）
add_row(9103, None, 555)
write_state(datetime.now() + timedelta(seconds=1), None)
w._recover_stale_running()
assert status_of(9103) == "failed", f"started_at 为空的僵尸没被回收：{status_of(9103)}"

# F4 outbox 里没有待补时，存活+空闲的僵尸照常回收
add_row(9104, old, 555)
write_state(datetime.now() + timedelta(seconds=1), None)
clear_outbox()
w._recover_stale_running()
assert status_of(9104) == "failed", status_of(9104)

# ---------- G. _finish 生成的 dedup_key 与 has_pending 口径一致 ----------
def _boom(*a, **kw):
    raise RuntimeError("模拟主库不可用")


_real_raw = w.get_raw_connection
w.get_raw_connection = _boom
try:
    w._finish(9201, True, {"total_rows": 1}, None)
finally:
    w.get_raw_connection = _real_raw
assert ob.has_pending("queue_finish:9201") is True, "生产者与回收方的 dedup_key 口径不一致"

# ---------- H. 终态冲突必须保留，不能当成功删掉 ----------
clear_outbox()
add_row(9301, old, 555)
conn = sqlite3.connect(main_db)
conn.execute("UPDATE task_queue SET status='failed' WHERE id=9301")
conn.commit()
conn.close()
assert ob.enqueue(
    "queue_finish",
    {"queue_id": 9301, "status": "done", "finished_at": old, "result_json": '{"ok":1}',
     "error": None, "worker_pid": 555},
    dedup_key="queue_finish:9301",
) is True
res = ob.flush()
assert res["ok"] == 0 and res["failed"] == 1, f"冲突被当成成功: {res}"
assert ob.pending_count() == 1, "冲突记录被删掉了，成功结果永久丢失"
conn = sqlite3.connect(td / "outbox.db")
err = conn.execute("SELECT last_error FROM task_outbox WHERE dedup_key='queue_finish:9301'").fetchone()[0]
conn.close()
assert err and "已判 failed" in err, err

print("OUTBOX_ORPHAN_TEST_OK")
