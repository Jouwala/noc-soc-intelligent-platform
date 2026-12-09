# -*- coding: utf-8 -*-
"""门户「关键服务监控 · IP Core」卡的摘要纯函数测试（不连库、不连 UME）。

口径：双向利用率取大；没有数据的边不计入覆盖；阈值 70 / 85 与 Weathermap 色阶
橙档 / 红档起点一致（`frontend/src/pages/ipranTopo/trafficScale.ts`）。
"""
from backend.services.ipran_topo import ipran_topo_service as svc

NAMES = {"a": "A", "b": "B", "c": "C"}


def _edge(s, t, rx, tx, gb=10):
    e = {"s": s, "t": t, "gb": gb}
    if rx is not None:
        e["rxUtil"] = rx
    if tx is not None:
        e["txUtil"] = tx
    return e


def test_summary_counts_coverage_and_thresholds():
    edges = [
        _edge("a", "b", 12.5, 80.0),      # 双向取大 80 → 高负载（>=70），未到 85
        _edge("b", "c", 90.0, None),      # 90 → 高负载 + 危急
        _edge("a", "c", 5.0, 1.0),        # 低负载
        _edge("c", "a", None, None),      # 没有数据：不减低覆盖数
    ]
    got = svc.summarize_edges(edges, NAMES)
    assert got["totalEdges"] == 4
    assert got["matchedEdges"] == 3
    assert got["highEdges"] == 2
    assert got["criticalEdges"] == 1
    assert got["maxUtil"] == 90.0
    assert got["busiest"]["s"] == "B" and got["busiest"]["t"] == "C"
    assert got["busiest"]["util"] == 90.0


def test_summary_uses_larger_direction_not_average():
    """一条链路两个方向一忙一闲：报忙的方向，不能平均成中间值。"""
    got = svc.summarize_edges([_edge("a", "b", 95.0, 2.0)], NAMES)
    assert got["maxUtil"] == 95.0
    assert got["highEdges"] == 1


def test_summary_without_traffic_returns_none_not_zero():
    """一条都没有数据：maxUtil / busiest 是 None，覆盖数是 0 —— 卡片显示「—」。"""
    got = svc.summarize_edges([_edge("a", "b", None, None)], NAMES)
    assert got["matchedEdges"] == 0
    assert got["maxUtil"] is None
    assert got["busiest"] is None


def test_summary_threshold_is_inclusive_and_configurable():
    edges = [_edge("a", "b", 70.0, None)]
    assert svc.summarize_edges(edges, NAMES)["highEdges"] == 1
    assert svc.summarize_edges(edges, NAMES, threshold=80)["highEdges"] == 0
