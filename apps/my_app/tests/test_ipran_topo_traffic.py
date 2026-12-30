# -*- coding: utf-8 -*-
"""拓扑流量贴图的纯函数测试（不连库、不连 UME）。

背景：把 iPRAN KPI 的端口速率贴到 UME 拓扑边上，**唯一的难点是链路名解析**。
UME 链路名形如 `A设备-端口_B设备-端口`，而设备名自带下划线
（`M6K_2S16_Logan_Town_UPE100`）、板卡名自带减号（`P90E-4XGET-SFP+[0-0-0-1]-10GE:2`），
按分隔符切必错。本文件用的三条链路名都是 2026-11-19 从生产 `/api/ipran-topo/graph`
原样抄下来的真名，改解析逻辑时先回头看它们。
"""
from backend.services.ipran_topo import layers, topo_traffic as tt

SPEC = layers.LAYERS["ipran"]

# 真实链路名（2026-11-19 生产抓取，未改动）
LINK_KPI = ("M6K_2s16_LBS_UPE59-RPN-02CG-H-VIRTUAL[0-0-7-0]-100GE:1_"
            "M6K_2s16_Nigeria_House_UPE97-RPN-02CG-H-VIRTUAL[0-0-3-0]-100GE:2")
LINK_ETH = "9000-8EA_SPE01-[0-0-2-0]-ETH:2_ODC_SPE03-[0-0-2-0]-ETH:2"
LINK_PARALLEL = ("89MW02-H1GF48A[0-0-1-0]-GE:30_"
                 "9000-8EA_SPE02-P90E-20GET-SFPRJ[0-0-1-0]-GE:12")


def _edge(s, t, ports, **extra):
    return {"s": s, "t": t, "n": len(ports), "gb": 10, "down": 0, "crit": 0, "major": 0,
            "ports": list(ports), **extra}


def test_parse_link_ports_splits_on_known_ne_names():
    left = "M6K_2s16_LBS_UPE59"
    right = "M6K_2s16_Nigeria_House_UPE97"
    got = tt.parse_link_ports(LINK_KPI, left, right)
    assert got == (
        (left, "RPN-02CG-H-VIRTUAL[0-0-7-0]-100GE:1"),
        (right, "RPN-02CG-H-VIRTUAL[0-0-3-0]-100GE:2"),
    )


def test_parse_link_ports_is_orientation_agnostic():
    """链路名里的两端顺序由 UME 决定，跟边的 s/t 不一定同向。"""
    left = "M6K_2s16_LBS_UPE59"
    right = "M6K_2s16_Nigeria_House_UPE97"
    got = tt.parse_link_ports(LINK_KPI, right, left)
    assert got is not None
    assert got[0][0] == left and got[1][0] == right


def test_parse_link_ports_handles_empty_port_prefix():
    """ETH 口的链路名没有板卡名，端口直接从 `[0-0-2-0]` 开始，同样要能取出来。"""
    got = tt.parse_link_ports(LINK_ETH, "9000-8EA_SPE01", "ODC_SPE03")
    assert got == (("9000-8EA_SPE01", "[0-0-2-0]-ETH:2"), ("ODC_SPE03", "[0-0-2-0]-ETH:2"))


def test_parse_link_ports_rejects_unknown_names():
    assert tt.parse_link_ports(LINK_KPI, "不存在A", "不存在B") is None
    assert tt.parse_link_ports("", "A", "B") is None


def test_util_pct_units_and_missing_values():
    # 195.05 Mbps / 10G = 1.95%
    assert tt.util_pct(195.05, 10) == 1.95
    assert tt.util_pct(0, 10) == 0.0
    assert tt.util_pct(None, 10) is None
    assert tt.util_pct(100, None) is None
    assert tt.util_pct(100, 0) is None
    assert tt.util_pct("bad", 10) is None


def test_annotate_fills_both_directions_on_folded_edge():
    """折叠边：方向取组内最大；每条链路的明细都留在 utilPorts。"""
    edge = _edge("a", "b", [LINK_KPI])
    snapshot = {
        ("m6k_2s16_lbs_upe59", "rpn-02cg-h-virtual[0-0-7-0]-100ge:1"): (32.7, 195.05),
    }
    stats = tt.annotate([edge], {"a": "M6K_2s16_LBS_UPE59", "b": "M6K_2s16_Nigeria_House_UPE97"},
                        snapshot, SPEC)
    assert stats["matchedEdges"] == 1
    assert stats["matchedPorts"] == 1
    # 端口名带 100GE:1，速率按 100G 计：32.7/100000*100=0.03，195.05/100000*100=0.20
    assert edge["rxUtil"] == 0.03
    assert edge["txUtil"] == 0.2
    assert edge["utilPorts"][0]["side"] == "src"


def test_annotate_falls_back_to_dest_side_and_swaps_directions():
    """源侧没采到：用宿侧的 Receive 当源的 Send，方向必须对调而不是照抄。"""
    edge = _edge("a", "b", [LINK_KPI])
    snapshot = {
        ("m6k_2s16_nigeria_house_upe97", "rpn-02cg-h-virtual[0-0-3-0]-100ge:2"): (10.0, 500.0),
    }
    tt.annotate([edge], {"a": "M6K_2s16_LBS_UPE59", "b": "M6K_2s16_Nigeria_House_UPE97"},
                snapshot, SPEC)
    # 宿侧 receive 10 Mbps = 源侧发出的；宿侧 send 500 Mbps = 源侧收到的（100G 端口）
    assert edge["txUtil"] == 0.01
    assert edge["rxUtil"] == 0.5
    assert edge["utilPorts"][0]["side"] == "dst"


def test_annotate_skips_port_without_parseable_speed():
    """ETH 口解析不出速率：有流量也不编百分比，只计入 noBandwidthPorts。"""
    edge = _edge("a", "b", [LINK_ETH])
    snapshot = {("9000-8ea_spe01", "[0-0-2-0]-eth:2"): (100.0, 50.0)}
    stats = tt.annotate([edge], {"a": "9000-8EA_SPE01", "b": "ODC_SPE03"}, snapshot, SPEC)
    assert stats["matchedPorts"] == 1
    assert stats["noBandwidthPorts"] == 1
    assert "rxUtil" not in edge and "txUtil" not in edge


def test_annotate_marks_nothing_when_no_rows():
    """一条都没匹配到：不给 util 字段，界面才会显示 N/A 而不是 0%。"""
    edge = _edge("a", "b", [LINK_PARALLEL])
    stats = tt.annotate([edge], {"a": "89MW02", "b": "9000-8EA_SPE02"}, {}, SPEC)
    assert stats["matchedEdges"] == 0
    assert "rxUtil" not in edge
    assert "utilPorts" not in edge


def test_kpi_tables_come_from_collector_config():
    """表名真相源在采集配置里，本模块不另抄一份；非 traffic 的表必须排除。"""
    from backend.services.ipran.ipran_ume_kpi_service import IPRAN_KPI_QUERY_CONFIGS

    expected = []
    for cfg in IPRAN_KPI_QUERY_CONFIGS.values():
        cfg = cfg or {}
        if str(cfg.get("kind") or "traffic") != "traffic":
            continue
        name = cfg.get("table_name")
        if name and name not in expected:
            expected.append(name)
    assert tt.kpi_tables() == expected
    assert len(tt.kpi_tables()) >= 1
    # 光功率采集（1 天粒度、6 个光功率计数器）也落在同一份配置里，不能当端口速率表读
    for cfg in IPRAN_KPI_QUERY_CONFIGS.values():
        if (cfg or {}).get("kind") == "optical" and cfg.get("table_name"):
            assert cfg["table_name"] not in tt.kpi_tables()


# ---------------------------------------------------------------------------
# 交换机 PM 表（2026-12-08）：ifName ↔ 端口标签、UME 自带利用率
# ---------------------------------------------------------------------------
LINK_SWITCH = ("5950_BSC_SW02-SUB-5950-36TM-E[0-0-1-1]-GE:24_"
               "5950_BSC_SW01-SUB-5950-36TM-E[0-0-1-1]-GE:24")
LINK_SWITCH_ETH = ("9000-8EA_SPE01-[0-0-2-0]-ETH:2_"
                   "ODC_SPE03-[0-0-2-0]-ETH:2")


def test_port_label_key_maps_to_ifname_numbers():
    """交换机链路标签与 ifName 是同一套数字：ifName = rack/slot/subslot/port。"""
    # 2026-12-08 生产实测：5950-36TM-E[0-0-1-1]-GE:24 ↔ gei-0/1/1/24
    assert tt.port_label_key("SUB-5950-36TM-E[0-0-1-1]-GE:24") == tt.ifname_key("gei-0/1/1/24")
    # 9904S：9900LQ36E2AU18[0-0-2-0]-100GE:10 ↔ cgei-0/2/0/10
    assert tt.port_label_key("9900LQ36E2AU18[0-0-2-0]-100GE:10") == tt.ifname_key("cgei-0/2/0/10")
    # SmartGroup 标签 ↔ smartgroupN
    assert tt.port_label_key("[0-0-255]-SmartGroup:1") == tt.ifname_key("smartgroup1")
    # 对不上的不猜
    assert tt.port_label_key("不是端口") is None
    assert tt.ifname_key("Vlanif100") is None


def test_annotate_uses_ifname_rows_and_ume_utilization():
    """交换机表按 ifName 存行、利用率由 UME 直接给：优先用 UME 的值。"""
    edge = _edge("a", "b", [LINK_SWITCH])
    snapshot = {
        # 60 Gbps 收 / 12 Gbps 发，UME 利用率 24% / 4.8%（0.24 / 0.048 的小数）
        ("5950_bsc_sw02", "gei-0/1/1/24"): (60000.0, 12000.0, 24.0, 4.8, "ifname"),
    }
    stats = tt.annotate(
        [edge], {"a": "5950_BSC_SW02", "b": "5950_BSC_SW01"}, snapshot, layers.LAYERS["ipcore"])
    assert stats["matchedEdges"] == 1
    assert stats["matchedPorts"] == 1
    assert edge["rxUtil"] == 24.0
    assert edge["txUtil"] == 4.8
    assert edge["utilPorts"][0]["gb"] == 1  # GE:24 → 1G（标签里是 GE:，不是 10GE:）
    assert edge["utilPorts"][0]["me"] == "5950_BSC_SW02"


def test_annotate_eth_port_with_ume_utilization_is_not_na():
    """ETH 端口解析不出速率，但有 UME 利用率：要出数，不能记成 noBandwidth。"""
    edge = _edge("a", "b", [LINK_SWITCH_ETH])
    snapshot = {
        ("9000-8ea_spe01", "gei-0/2/0/2"): (100.0, 50.0, 1.5, 0.75, "ifname"),
    }
    stats = tt.annotate(
        [edge], {"a": "9000-8EA_SPE01", "b": "ODC_SPE03"}, snapshot, layers.LAYERS["ipcore"])
    assert stats["noBandwidthPorts"] == 0
    assert edge["rxUtil"] == 1.5
    assert edge["txUtil"] == 0.75


def test_annotate_dst_side_swaps_ifname_utilization():
    """源端没采到：用宿端行时，收发利用率要一起对调（宿端收 = 源端发）。"""
    edge = _edge("a", "b", [LINK_SWITCH])
    snapshot = {
        ("5950_bsc_sw01", "gei-0/1/1/24"): (60000.0, 12000.0, 24.0, 4.8, "ifname"),
    }
    tt.annotate(
        [edge], {"a": "5950_BSC_SW02", "b": "5950_BSC_SW01"}, snapshot, layers.LAYERS["ipcore"])
    assert edge["txUtil"] == 24.0
    assert edge["rxUtil"] == 4.8
    assert edge["utilPorts"][0]["side"] == "dst"


def test_annotate_label_rows_still_work_with_util_columns():
    """同一套行格式也认端口标签行（老表补了利用率列时不必改调用方）。"""
    edge = _edge("a", "b", [LINK_KPI])
    snapshot = {
        ("m6k_2s16_lbs_upe59", "rpn-02cg-h-virtual[0-0-7-0]-100ge:1"):
            (32.7, 195.05, 0.03, 0.2, "label"),
    }
    tt.annotate([edge], {"a": "M6K_2s16_LBS_UPE59", "b": "M6K_2s16_Nigeria_House_UPE97"},
                snapshot, SPEC)
    assert edge["rxUtil"] == 0.03
    assert edge["txUtil"] == 0.2


def test_annotate_skips_ambiguous_ifname_keys():
    """同一数字键对上两个 ifName（前缀不同）时不挑边，宁可 N/A。"""
    edge = _edge("a", "b", [LINK_SWITCH])
    snapshot = {
        ("5950_bsc_sw02", "gei-0/1/1/24"): (1000.0, 1000.0, 1.0, 1.0, "ifname"),
        ("5950_bsc_sw02", "xxvgei-0/1/1/24"): (2000.0, 2000.0, 2.0, 2.0, "ifname"),
    }
    stats = tt.annotate(
        [edge], {"a": "5950_BSC_SW02", "b": "5950_BSC_SW01"}, snapshot, layers.LAYERS["ipcore"])
    assert stats["matchedEdges"] == 0
    assert "rxUtil" not in edge


def test_ifname_key_strips_ume_description_suffix():
    """UME 接口表的 Measure Object 常带描述后缀，仍要认出开头的 ifName。"""
    assert tt.ifname_key("gei-0/1/1/1 [to][5950_gul02][gei-0/1/1/1]") == ("n", "0", "1", "1", "1")
    assert tt.ifname_key("xgei-0/1/1/49 [to][5950-60sm-e02][xgei-0/1/1/49]") == ("n", "0", "1", "1", "49")
    assert tt.ifname_key("smartgroup1 to_computer-01-01_smartgroup1") == ("sg", "1")
    assert tt.ifname_key("cgei-0/1/1/52") == ("n", "0", "1", "1", "52")


LINK_GUL = ("5950_GUL02-SUB-5950-36TM-E[0-0-1-1]-GE:1_"
            "5950_GUL01-SUB-5950-36TM-E[0-0-1-1]-GE:1")


def test_annotate_matches_ifname_rows_with_description_suffix():
    edge = _edge("a", "b", [LINK_GUL])
    snapshot = {
        ("5950_gul02", "gei-0/1/1/1 [to][5950_gul01][gei-0/1/1/1]"):
            (51.6146, 0.000426, 5.16, 0.0, "ifname"),
        ("5950_gul01", "gei-0/1/1/1 [to][5950_gul02][gei-0/1/1/1]"):
            (0.000424, 51.6146, 0.0, 5.16, "ifname"),
    }
    stats = tt.annotate(
        [edge], {"a": "5950_GUL02", "b": "5950_GUL01"}, snapshot, layers.LAYERS["ipcore"])
    assert stats["matchedEdges"] == 1
    assert edge["rxUtil"] == 5.16
    assert edge["txUtil"] == 0.0


LINK_LEAF = ("HQ_MSC2-5960QU-SR-Leaf-043-SUB-5960X-56QU-HF[0-0-1-1]-100GE:52_"
             "HQ_MSC2-5960QU-SR-Leaf-04-SUB-5960X-56QU-HF[0-0-1-1]-100GE:52")


def test_parse_link_ports_recovers_leaf_043_glitch():
    got = tt.parse_link_ports(
        LINK_LEAF, "HQ_MSC2-5960QU-SR-Leaf-03", "HQ_MSC2-5960QU-SR-Leaf-04")
    assert got == (
        ("HQ_MSC2-5960QU-SR-Leaf-03", "SUB-5960X-56QU-HF[0-0-1-1]-100GE:52"),
        ("HQ_MSC2-5960QU-SR-Leaf-04", "SUB-5960X-56QU-HF[0-0-1-1]-100GE:52"),
    )


# ---------------------------------------------------------------------------
# IPCORE_ROUTERS（2026-12-29）：用 UME 性能模板补 M6000-8S-Plus 路由器端口流量
# ---------------------------------------------------------------------------
def test_ipcore_routers_uses_template_payload():
    from backend.services.ipran.ipran_ume_kpi_service import (
        IPRAN_KPI_QUERY_CONFIGS, build_ipran_kpi_payload,
    )

    cfg = IPRAN_KPI_QUERY_CONFIGS["IPCORE_ROUTERS"]
    payload = build_ipran_kpi_payload(cfg)
    assert payload["templateid"] == "1728025183899"
    assert payload["templatename"] == "IPCORE-Routers_KPI_NEW"
    assert "id" not in payload
    assert payload["motid"] == "BNCTN.PMP"
    assert payload["nfctid"] == "bn.me.ZXR10.15K-M6000-8S-Plus"
    assert payload["grouplayer"] == "me,bnctp"
    assert payload["gr"] == "900"
    assert {u["id"] for u in payload["uilocations"]} == {
        "a89538d7-63ed-4d03-ad20-eefbf9bae62f",
        "f72f2173-766a-4ae2-9215-c33fd7fe2b07",
        "4ae0d686-5a63-447f-a73c-0e631c7e4302",
        "f6be7645-ab04-4d58-8a2b-0b0d8b0eb8fd",
    }
    # 模板自带 6 个计数器，这里只收回 topo_traffic 实际消费的 2 个收发速率
    assert payload["items"] == ["C019901990", "C019911991"]
    assert payload["itemsposition"] == [0, 0]
    assert payload["itemsposition1"] == [0, 0]


def test_favorite_query_payload_keeps_id():
    from backend.services.ipran.ipran_ume_kpi_service import (
        IPRAN_KPI_QUERY_CONFIGS, build_ipran_kpi_payload,
    )

    cfg = IPRAN_KPI_QUERY_CONFIGS["IPCORE_HQ_ODC"]
    payload = build_ipran_kpi_payload(cfg)
    assert payload["id"] == cfg["favorite_id"]
    assert "templateid" not in payload
