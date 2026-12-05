# -*- coding: utf-8 -*-
"""网管布局换算的纯函数测试（**不连 UME、不连库**）。

背景：UME 的 `global-topo-layout/{lid}` 返回的是
`{scale, translateX, translateY, <节点 lid>: {x, y, ...}}`，
键是节点的 `lid`，而图数据用的是 `id`；屏幕坐标还要套
`x*scale + translateX`。这两步错一步，网管布局就会整层错位或全空。
"""
from backend.services.ipran_topo import ipran_topo_service as svc


CHILDREN = [
    {"id": "id-a", "lid": "1001", "displayName": "A"},
    {"id": "id-b", "lid": "1002", "displayName": "B"},
]


def test_project_applies_scale_and_translate():
    raw = {
        "scale": 1.5,
        "translateX": 100.0,
        "translateY": -20.0,
        "1001": {"x": 10.0, "y": 20.0, "width": 48, "height": 48},
        "1002": {"x": 200.0, "y": 40.0},
    }

    got = svc._project_nms_layout(raw, CHILDREN)

    assert got == {"id-a": [115.0, 10.0], "id-b": [400.0, 40.0]}


def test_project_ignores_unknown_lids_and_bad_points():
    raw = {
        "scale": 1,
        "translateX": 0,
        "translateY": 0,
        "9999": {"x": 1.0, "y": 2.0},      # 不在 children 里
        "1001": {"x": 1.0},                # 缺 y
        "1002": {"x": 3.0, "y": 4.0},
    }

    got = svc._project_nms_layout(raw, CHILDREN)

    assert got == {"id-b": [3.0, 4.0]}


def test_project_empty_layout_is_empty():
    assert svc._project_nms_layout({}, CHILDREN) == {}
    assert svc._project_nms_layout(None, CHILDREN) == {}
