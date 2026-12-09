# -*- coding: utf-8 -*-
"""UME 拓扑图 API（四层共用，拓扑图数据一次返回，前端只画不算）。

端点
----
- `GET /api/ipran-topo/layers`                     页签清单（key / 中英名 / 是否有 UME 人工布局）
- `GET /api/ipran-topo/graph?layer=ipran&refresh=0` 完整图数据（网元 + 折叠后的边 + 元信息）
- `GET /api/ipran-topo/dwdm-attenuation`            DWDM 光衰设计值校验摘要（门户 DWDM 卡用）
- `GET /api/ipran-topo/link-utilization?layer=ipcore` 链路利用率摘要（门户 IP Core 卡用）
- `GET /api/ipran-topo/link-trend?s=&t=&ports=&hours=24` 一条边的收发利用率时间序列（下钻面积图）

`layer` 走 `layers.LAYERS` 白名单，非法值直接 400，**不接受前端传任意 lid**。
不带 layer 时默认 `ipran`（IP RAN 光纤层），现有页面与旧调用方式行为不变。

`refresh=1` 绕过该层图缓存并重载站点坐标缓存（页面「刷新」按钮用），对应 UME
侧 8 次调用，约 1.5~3.0s；只清当前层，不会把另外三层缓存一起打掉。

`traffic=1` 额外把 KPI 端口收发速率贴到边上（`rxUtil` / `txUtil` / `utilPorts`
+ `meta.traffic`），多读全部端口 KPI 表（当前 8 张，实测 ~1.9s）。它**单独占一个缓存槽**：
不传 traffic 的老调用方取到的响应与加这个参数之前逐字段一致。口径见
`backend/services/ipran_topo/topo_traffic.py` 模块 docstring。

`optical=1` 额外把导入的端口光功率贴到边上（`rxDbm` / `lossDb` / `opticalPorts`
+ `meta.optical`），读 `ipran_optical_power` 表最新一天（实测 ~0.1s），同样单独占槽；
与 `traffic` 互不依赖。口径与数据来源见 `backend/services/ipran_topo/topo_optical.py`。
`nodes[].nms` 是网管人工布局坐标（`meta.nms` 给可用性与覆盖数，缺失时为 null），
前端「网管」布局直接用它；层外设备没有布局条目，由服务层按邻居质心兜底。
取数口径、折叠规则、坐标来源与告警饱和度的说明见
`backend/services/ipran_topo/ipran_topo_service.py` 模块 docstring；层清单与
每层口径见同目录 `layers.py`。
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.security import is_privileged, require_protected
from backend.services.ipran_topo import layers
from backend.services.ipran_topo import dwdm_design
from backend.services.ipran_topo import ipran_topo_service as svc
from backend.services.ipran_topo import topo_layout_store as layout_store
from backend.services.ipran_topo import topo_trend
from backend.services.ipran_topo.layers import DEFAULT_LAYER

logger = logging.getLogger("ipran_topo_api")
router = APIRouter(prefix="/api/ipran-topo", tags=["ipran-topo"])


@router.get("/layers")
def list_layers():
    """前端页签清单。刻意不返回 lid，层映射只在后端白名单里。"""
    return {"layers": layers.public_list()}


@router.get("/graph")
def graph(
    layer: str = Query(DEFAULT_LAYER, description="拓扑层 key，见 /layers"),
    refresh: int = Query(0, ge=0, le=1, description="1 = 绕过缓存重新取数"),
    traffic: int = Query(0, ge=0, le=1, description="1 = 附带端口流量利用率（多读 KPI 库）"),
    optical: int = Query(0, ge=0, le=1, description="1 = 附带端口光功率（读 ipran_optical_power）"),
):
    if layers.resolve_layer(layer) is None:
        raise HTTPException(status_code=400, detail=f"未知拓扑层: {layer}")
    try:
        if refresh:
            svc.clear_cache(layer)
            svc.refresh_site_index()
        return svc.build_graph(layer=layer, force=bool(refresh),
                               with_traffic=bool(traffic), with_optical=bool(optical))
    except Exception as exc:
        logger.exception("[ipran-topo/graph] layer=%s failed: %s", layer, exc)
        return {
            "nodes": [],
            "edges": [],
            "meta": {
                "layer": layer,
                "ne": 0, "ext": 0, "rawLinks": 0, "foldedLinks": 0,
                "tierCounts": {}, "geo": {}, "geoMissSites": [], "geoFuzzyPairs": [],
                "critNe": 0, "cached": False,
                "warnings": [f"load_failed: {exc}"],
            },
        }


@router.get("/dwdm-attenuation")
def dwdm_attenuation(
    refresh: int = Query(0, ge=0, le=1, description="1 = 绕过 15 分钟摘要缓存，重新取拓扑"),
):
    """DWDM 光衰设计值校验摘要：多少条跨站链路、多少条超设计/无数据。

    与拓扑页 `?layer=dwdm&optical=1` 的 `meta.optical.design` **同一份计算**
    （`dwdm_design.assess`），门户「关键服务监控 · DWDM」卡只读这一个端点，
    不重新定义口径。摘要缓存 15 分钟（光功率本身就是 15 分钟节拍），避免门户
    5 分钟轮询反复拉 UME 拓扑。

    失败时返回 200 + `error`（卡面显示「—」与原因），不抛 5xx —— 门户一行
    卡片取不到数不该把整行打红。
    """
    try:
        return dwdm_design.attenuation(force=bool(refresh))
    except Exception as exc:  # noqa: BLE001 - 卡片取数失败只影响这一张卡
        logger.exception("[ipran-topo/dwdm-attenuation] failed: %s", exc)
        data = dwdm_design.empty_summary(str(exc))
        data["sampledAt"] = None
        return data


@router.get("/link-utilization")
def link_utilization(
    layer: str = Query("ipcore", description="拓扑层 key，默认 ipcore（门户 IP Core 卡）"),
    threshold: float = Query(70, ge=1, le=200, description="高负载阈值（%），与 Weathermap 橙档起点一致"),
    refresh: int = Query(0, ge=0, le=1, description="1 = 绕过 5 分钟摘要缓存，重新取拓扑"),
):
    """某一层链路利用率摘要：覆盖多少条、多少条高负载、最忙的一条多忙。

    与 `?layer=...&traffic=1` 的 `rxUtil/txUtil` **同一份计算**（`topo_traffic`），
    门户「关键服务监控 · IP Core」卡只读这一个端点，不重新定义口径。摘要缓存
    5 分钟，避免门户轮询反复拉 UME 拓扑。

    失败时返回 200 + `error`（卡面显示「—」与原因），不抛 5xx —— 一行卡片取不到
    数不该把整行打红，与 `dwdm-attenuation` 同一条纪律。
    """
    if layers.resolve_layer(layer) is None:
        raise HTTPException(status_code=400, detail=f"未知拓扑层: {layer}")
    try:
        return svc.utilization_summary(layer=layer, threshold=threshold, force=bool(refresh))
    except Exception as exc:  # noqa: BLE001 - 卡片取数失败只影响这一张卡
        logger.exception("[ipran-topo/link-utilization] layer=%s failed: %s", layer, exc)
        return {
            "layer": layer, "threshold": threshold, "error": str(exc),
            "totalEdges": None, "matchedEdges": None, "highEdges": None,
            "criticalEdges": None, "maxUtil": None, "busiest": None,
            "sampledAt": None, "warnings": [],
        }


# --------------------------- Weathermap 手工布局 ---------------------------
# 存的是「哪个节点摆在哪」的坐标（760×540 逻辑画布），整层一份；读任何人都可以，
# 写只允许本机 / 持 X-API-Token（与侧栏菜单布局同一套 require_protected 策略）。
def _layer_or_400(layer: str):
    spec = layers.resolve_layer(layer)
    if spec is None:
        raise HTTPException(status_code=400, detail=f"未知拓扑层: {layer}")
    return spec


@router.get("/link-trend")
def link_trend(
    s: str = Query(..., description="源端网元名（UME displayName，与图里 edges 的端点同名）"),
    t: str = Query(..., description="宿端网元名"),
    ports: list[str] | None = Query(None, description="该边的物理链路名，可重复；取自图数据的 edges[].ports"),
    layer: str = Query(DEFAULT_LAYER, description="拓扑层 key，见 /layers"),
    hours: int = Query(24, ge=1, le=168, description="回看小时数，上限 168（7 天）"),
):
    """一条边近 N 小时的收发利用率序列（下钻抽屉里的面积图）。

    只读 KPI 表，口径与 `?traffic=1` 完全一致（同一套 `parse_link_ports` /
    `speed_gb` / 「折叠边取组内最大」）。没有采样时返回空 `points` + `warnings`
    说明原因，**不返回一串 0** —— 界面据此显示「无数据」而不是「一直闲」。

    端口清单由前端从已取到的图数据里带过来（`edges[].ports`），后端不再为这个
    面板重新跑一次 UME 拓扑取数。
    """
    spec = _layer_or_400(layer)
    try:
        return topo_trend.build_trend(ports or [], s, t, spec, hours)
    except Exception as exc:  # 趋势画不出来不能连累页面
        logger.exception("[ipran-topo/link-trend] layer=%s s=%s t=%s failed: %s",
                         spec.key, s, t, exc)
        return {
            "hours": hours, "points": [], "ports": [], "tables": [],
            "warnings": [f"trend_failed: {exc}"],
        }


@router.get("/layout")
def get_layout(request: Request, layer: str = Query(DEFAULT_LAYER)):
    """读取该层保存的手工布局；没有保存过时 nodes 为空对象（前端回落自动布局）。"""
    spec = _layer_or_400(layer)
    nodes, updated_at = layout_store.read_layer(spec.key)
    return {
        "layer": spec.key,
        "nodes": nodes,
        "updated_at": updated_at,
        "editable": is_privileged(request),
    }


@router.put("/layout", dependencies=[Depends(require_protected)])
def put_layout(payload: dict, layer: str = Query(DEFAULT_LAYER)):
    """整层覆盖保存 `{nodes: {id: [x, y]}}`。"""
    spec = _layer_or_400(layer)
    try:
        nodes, updated_at = layout_store.save_layer(spec.key, (payload or {}).get("nodes"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    logger.info("[ipran-topo/layout] layer=%s 保存 %d 个节点坐标", spec.key, len(nodes))
    return {"layer": spec.key, "nodes": nodes, "updated_at": updated_at, "editable": True}


@router.delete("/layout", dependencies=[Depends(require_protected)])
def delete_layout(layer: str = Query(DEFAULT_LAYER)):
    """删除该层手工布局，回到自动布局。"""
    spec = _layer_or_400(layer)
    layout_store.reset_layer(spec.key)
    logger.info("[ipran-topo/layout] layer=%s 已重置为自动布局", spec.key)
    return {"layer": spec.key, "nodes": {}, "updated_at": None, "editable": True}
