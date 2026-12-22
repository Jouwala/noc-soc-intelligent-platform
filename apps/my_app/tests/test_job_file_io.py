# -*- coding: utf-8 -*-
"""WhatsApp 作业文件原子写的瞬时占用重试回归（2026-12-22 EPERM 事故）。"""
import json

import pytest

from backend.services.whatsapp import job_file_io as jio


def test_replace_permission_error_retries_then_succeeds(tmp_path, monkeypatch):
    target = tmp_path / "notify_job.json"
    calls = []
    real_replace = jio.os.replace

    def flaky_replace(src, dst):
        calls.append((src, dst))
        if len(calls) <= 2:
            raise PermissionError(13, "Access is denied", src, dst)
        return real_replace(src, dst)

    sleeps = []
    monkeypatch.setattr(jio.os, "replace", flaky_replace)
    monkeypatch.setattr(jio.time, "sleep", sleeps.append)

    jio.write_job_file_atomic(target, {"job_id": "J1", "status": "pending"})

    assert len(calls) == 3
    assert sleeps == [0.05, 0.1]
    assert json.loads(target.read_text(encoding="utf-8"))["job_id"] == "J1"
    assert [p.name for p in tmp_path.iterdir()] == ["notify_job.json"]


def test_persistent_permission_error_cleans_tmp_file(tmp_path, monkeypatch):
    target = tmp_path / "notify_job.json"
    monkeypatch.setattr(jio.os, "replace",
                        lambda src, dst: (_ for _ in ()).throw(PermissionError("denied")))
    monkeypatch.setattr(jio.time, "sleep", lambda _: None)

    with pytest.raises(PermissionError):
        jio.write_job_file_atomic(target, {"job_id": "J1"}, retries=3)

    assert not target.exists()
    assert list(tmp_path.iterdir()) == []  # 不把 .tmp 垃圾留在信箱目录


def test_non_retryable_error_does_not_loop(tmp_path, monkeypatch):
    target = tmp_path / "notify_job.json"
    calls = []

    def no_space(src, dst):
        calls.append(1)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jio.os, "replace", no_space)
    monkeypatch.setattr(jio.time, "sleep", lambda _: (_ for _ in ()).throw(AssertionError("不应重试")))

    with pytest.raises(OSError):
        jio.write_job_file_atomic(target, {"job_id": "J1"}, retries=5)
    assert len(calls) == 1
    assert list(tmp_path.iterdir()) == []


def test_tmp_name_is_unique_across_writes(tmp_path, monkeypatch):
    target = tmp_path / "notify_job.json"
    seen = []
    monkeypatch.setattr(jio.os, "replace", lambda src, dst: seen.append(src))

    jio.write_job_file_atomic(target, {"n": 1})
    jio.write_job_file_atomic(target, {"n": 2})

    assert len(seen) == 2 and seen[0] != seen[1]
    assert all(name.endswith(".tmp") for name in seen)
