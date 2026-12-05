# -*- coding: utf-8 -*-
"""链路告警 200 条上限的分片逻辑测试（**不连 UME、不连库**）。

背景：UME 的 `fm-active/v1/north/statistic/links` 一次最多收 200 条链路，
超过直接 499；IP Core 实测 220 条、DWDM 同样超限，导致整层取数失败、页面空图。
`_link_alarms` 负责分片并拼回单次调用形状，本文件只测这段纯逻辑。

分片正确性的口径（2026-12-05 已在生产 UME 上实测）：
IP RAN 170 条链路，「单次请求」与「73 条/批分片」返回的行数、唯一 id、
逐行内容完全一致；IP Core 220 条按 200+20 分片后得到 220 行 / 220 个唯一 id。
"""
from backend.services.ipran_topo import ipran_topo_service as svc


def _fake_call(recorder):
    """替身：按请求里的 links 原样回一行，便于核对分批边界与合并结果。"""
    def fake(client, method, path, payload=None, timeout=60):
        ids = list(payload["links"])
        recorder.append(ids)
        return [{"link": i, "criticalcount": 1} for i in ids]
    return fake


def test_within_cap_keeps_single_request(monkeypatch):
    """≤200 条必须仍是一次请求 —— IP RAN 层（170 条）的请求与改造前不变。"""
    calls = []
    monkeypatch.setattr(svc, "_call", _fake_call(calls))
    ids = [f"L{i}" for i in range(200)]

    rows = svc._link_alarms(None, ids)

    assert calls == [ids]
    assert len(rows) == 200


def test_over_cap_splits_by_200(monkeypatch):
    """220 条 → 200 + 20，合并后不丢不重。"""
    calls = []
    monkeypatch.setattr(svc, "_call", _fake_call(calls))
    ids = [f"L{i}" for i in range(220)]

    rows = svc._link_alarms(None, ids)

    assert [len(c) for c in calls] == [200, 20]
    assert calls[0] == ids[:200] and calls[1] == ids[200:]
    assert len(rows) == 220
    assert {r["link"] for r in rows} == set(ids)


def test_large_layer_batches_cover_every_link_once(monkeypatch):
    """450 条 → 200/200/50；每批顺序与原列表一致，合并后每个 id 恰好出现一次。"""
    calls = []
    monkeypatch.setattr(svc, "_call", _fake_call(calls))
    ids = [f"L{i}" for i in range(450)]

    rows = svc._link_alarms(None, ids)

    assert [len(c) for c in calls] == [200, 200, 50]
    assert [i for c in calls for i in c] == ids
    assert len(rows) == 450
    assert len({r["link"] for r in rows}) == 450
