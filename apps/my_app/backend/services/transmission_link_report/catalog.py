# -*- coding: utf-8 -*-
"""链路日报的用户清单与已核实的 UME 映射（唯一真相源）。

清单来自用户 2026-12-15 提供的 MW / IPRAN / DWDM 三段链路文本；映射依据是
2026-12-15 当天本机生产库与 UME 拓扑：

- MW：按 ``mw_ume_bw_ultilazation`` 的 ME / Neighbor ME 站名对取数；用户拼写与 UME
  站名的别名（Samay/Sammy、Nrokwia/Nwrokia、Gbanken/Gbaken、Gbarnga2/Gbarnga）在此固定；
- IPRAN：按当前 UME IPRAN 拓扑的两端设备名找折叠边（端口从边对象现取，不在清单里抄端口）；
- DWDM：本地只采光功率，没有流量/利用率；有直连 span 的仅记入 ``dwdm_span``，数值留空。

没有数据不是 0：对应项 ``kind`` 以 ``_missing`` 结尾（或 ``ipran_alias`` 需确认），
日报中保留整行、数值列保持空白。新增/修改清单只改本文件。
"""
from __future__ import annotations

from typing import Any

MW = "MW"
IPRAN = "IPRAN"
DWDM = "DWDM"

SOURCE_MW = "app.mw_ume_bw_ultilazation（UME MW 日KPI）"
SOURCE_IPRAN = "ipran_ume 15分钟KPI + 当前UME IPRAN拓扑"
SOURCE_DWDM = "ipran_ume.DWDM_OPTICAL_me_15mins（仅光功率）+ DWDM拓扑"


def _mw(seq: int, label: str, sites: tuple[str, str] | None, level: str, note: str) -> dict[str, Any]:
    return {
        "id": f"mw-{seq:02d}", "domain": MW, "seq": seq, "label": label,
        "kind": "mw_kpi" if sites else "mw_missing",
        "status": "可输出" if sites else "空白（MW无KPI）",
        "match_level": level, "mw_sites": list(sites) if sites else None,
        "ipran_nodes": None, "dwdm_span": None, "note": note, "source": SOURCE_MW,
    }


def _ipran(seq: int, label: str, nodes: tuple[str, str] | None, *, alias: bool = False,
           level: str = "直接匹配", target: str = "", note: str = "") -> dict[str, Any]:
    if nodes is None:
        kind = "ipran_missing"
        status = "空白（IPRAN无端点）" if "无端点" in level else "空白（IPRAN无直连边）"
    elif alias:
        kind, status = "ipran_alias", "可输出（别名待确认）"
    else:
        kind, status = "ipran_kpi", "可输出"
    return {
        "id": f"ipran-{seq:02d}", "domain": IPRAN, "seq": seq, "label": label,
        "kind": kind, "status": status, "match_level": level,
        "mw_sites": None, "ipran_nodes": list(nodes) if nodes else None,
        "ume_target": target or None, "dwdm_span": None, "note": note, "source": SOURCE_IPRAN,
    }


def _dwdm(seq: int, label: str, span: str | None, note: str) -> dict[str, Any]:
    return {
        "id": f"dwdm-{seq:02d}", "domain": DWDM, "seq": seq, "label": label,
        "kind": "dwdm_missing", "status": "空白（DWDM仅光功率）",
        "match_level": "仅拓扑span，无流量指标" if span else "拓扑无同名直连span",
        "mw_sites": None, "ipran_nodes": None, "dwdm_span": span, "note": note, "source": SOURCE_DWDM,
    }


LINKS: list[dict[str, Any]] = [
    # ---------------- MW ----------------
    _mw(1, "Klay-ricks", ("Klay", "Ricks"), "直接匹配（忽略大小写）", "UME 站名 Klay / Ricks；主方向按 zte_mw_links（Ricks→Klay）。"),
    _mw(2, "Ricks-Banjor", ("Ricks", "Banjor"), "直接匹配", "UME 站名 Ricks / Banjor；主方向按 zte_mw_links（Banjor→Ricks）。"),
    _mw(3, "Tubmanburg-Compound su", ("Tubmanburg", "CompoundSu"), "站名规范化（CompoundSu）", "UME 站名 CompoundSu；主方向 CompoundSu→Tubmanburg。"),
    _mw(4, "Gbarnga-Weinzu", ("Gbarnga2", "Weinzu"), "站名规范化（Gbarnga2）", "UME 站名 Gbarnga2 / Weinzu；主方向按 zte_mw_links（Weinzu→Gbarnga2）。"),
    _mw(5, "Gbarnga-Sammy", ("Gbarnga2", "Samay"), "站名别名（Samay）", "UME 拼写 Samay；UME 站名 Gbarnga2；主方向 Gbarnga2→Samay。"),
    _mw(6, "Gbarnga-Palala", ("Gbarnga2", "Palala"), "站名规范化（Gbarnga2）", "UME 站名 Gbarnga2 / Palala；MW 拓扑页因 IP 清单未对齐显示无 KPI，本任务直接按 UME KPI 站名对取数（数据存在）。"),
    _mw(7, "Ganta-Kpein 2", None, "无 KPI", "UME MW KPI 全历史均无 Ganta–Kpein 2 站名对（同名方向仅在 IPRAN 层有直连边）；本项留空。"),
    _mw(8, "Cocopa-Kpein 2", ("Cocopa", "Kpein2"), "站名规范化（Kpein2）", "UME 站名 Cocopa / Kpein2；主方向 Cocopa→Kpein2；MW 拓扑页因 IP 清单未对齐显示无 KPI，本任务直接按 UME KPI 取数。"),
    _mw(9, "Cocopa-Kparglay", None, "无 KPI", "UME MW KPI 全历史无此站名对；Cocopa 的 MW 邻居为 Flumpa / Kpein2 / Saclepea，Kparglay 的邻居为 Belege / Payee / Zayglay / Zuoplay；本项留空。"),
    _mw(10, "Nwrokia-Gbaken", ("Nrokwia", "Gbanken"), "站名别名（Nrokwia / Gbanken）", "UME 拼写 Nrokwia / Gbanken；当前 MW 物理链路清单无此链路，直接按 UME KPI 取数；无拓扑方向，按 7 天累计发送吞吐较大端确定主方向（Nrokwia→Gbanken）。"),
    _mw(11, "Woffiken-Tartuken", ("Woffiken", "Tartuken"), "直接匹配", "UME 站名 Woffiken / Tartuken；主方向按 zte_mw_links（Tartuken→Woffiken）。"),
    _mw(12, "Buchanan 2-Palm bay", ("Buchanan2", "PalmBay"), "站名规范化（Buchanan2 / PalmBay）", "UME 站名 Buchanan2 / PalmBay；主方向 Buchanan2→PalmBay。"),
    _mw(13, "Buchanan 2-Zardun", ("Buchanan2", "Zardun"), "站名规范化（Buchanan2）", "UME 站名 Buchanan2 / Zardun；主方向 Zardun→Buchanan2；MW 拓扑页因 IP 清单未对齐显示无 KPI，本任务直接按 UME KPI 取数。"),
    _mw(14, "Botota-Sammy", ("Botota", "Samay"), "站名别名（Samay）", "UME 站名 Botota / Samay；主方向 Botota→Samay；MW 拓扑页因 IP 清单未对齐显示无 KPI，本任务直接按 UME KPI 取数。"),
    _mw(15, "Banjor-Kebbah", ("Banjor", "Kebbah"), "直接匹配", "UME 站名 Banjor / Kebbah；主方向按 zte_mw_links（Kebbah→Banjor）。"),

    # ---------------- IPRAN ----------------
    _ipran(1, "HQ-Logan town", None, level="无直连边", note="当前 UME IPRAN 拓扑没有 HQ–Logan Town 直连边：HQ-M6K-8S_Plus_PS01/PS02 只连 SPE01/SPE02；Logan Town 连 SPE01 / NewKruTown / Sigma / Topoe / Chocolate City 等。若指 SPE01–Logan Town：该边两端是 ETH 口、速率无法解析，最新快照也无可用流量；本项留空。"),
    _ipran(2, "HQ-Methodist compound", None, level="无端点", note="当前 UME IPRAN 拓扑没有 Methodist Compound 节点/设备，无法匹配直连边（MW 侧有 MethodistCompound 微波站，但那是 MW 域，不能当 IPRAN）；本项留空。"),
    _ipran(3, "Banjor-Island clinic", None, level="无直连边", note="UME IPRAN 节点 Banjor（6120H-S_Banjor_UPE18）与 IslandClinic（6120H-S_IslandClinic_UPE17）都存在，但无直连边；两者都经 NewKruTown 两跳，不能把两跳相加当一条链路；本项留空。"),
    _ipran(4, "Banjor-Duala market", None, level="无直连边", note="UME IPRAN 节点 Banjor 与 DualaMarket 都存在，但无直连边；两者都接 NewKruTown；本项留空。"),
    _ipran(5, "SKD3-Morris farm", None, level="无直连边", note="UME 有 SKD3（6120H-S_SKD3_UPE21）与 MorrisFarm，但无直连边：SKD3 只连 72nd Road；MorrisFarm 直连 SKD（M6K_2s16_SKD_UPE98）、Redlight、Fendell。若实际指 SKD–MorrisFarm 请确认；本项留空。"),
    _ipran(6, "SKD3-Redlight", None, level="无直连边", note="UME 有 SKD3 与 Redlight，但无直连边；SKD3 只连 72nd Road。Redlight 直连 MorrisFarm 与 StevenTolbert；SKD（M6K 核心）也不直连 Redlight；本项留空。"),
    _ipran(7, "LBS-Duport road", ("6120H-S_Duport_Road_UPE11", "M6K_2s16_LBS_UPE59"), target="Duport Road ↔ LBS", note="UME 设备：6120H-S_Duport_Road_UPE11 ↔ M6K_2s16_LBS_UPE59；10G 边。"),
    _ipran(8, "LBS-ELWA", ("6120H-S_ELWA_UPE68", "M6K_2s16_LBS_UPE59"), target="ELWA ↔ LBS", note="UME 设备：6120H-S_ELWA_UPE68 ↔ M6K_2s16_LBS_UPE59；源口 100GE、宿口 50GE（速率不同）。"),
    _ipran(9, "LBS-Tower hill", ("6120H-S_Tower_Hill_UPE23", "M6K_2s16_LBS_UPE59"), target="Tower Hill ↔ LBS", note="UME 设备：6120H-S_Tower_Hill_UPE23 ↔ M6K_2s16_LBS_UPE59；10G 边。"),
    _ipran(10, "R.I.A-Tower hill", ("6120H-S_Tower_Hill_UPE23", "6180H-A_RIA_UPE24"), target="Tower Hill ↔ RIA", note="UME 设备：6120H-S_Tower_Hill_UPE23 ↔ 6180H-A_RIA_UPE24；10G 边。"),
    _ipran(11, "R.I.A-Luwein", ("6120HA_Bokay Town_UPE36", "6180H-A_RIA_UPE24"), alias=True, level="别名推断（待确认）", target="Bokay Town ↔ RIA（Luwein 别名推断）", note="UME 当前 IPRAN 拓扑没有 Luwein 节点；旧站点表写作 Luwein(Bokaytown)，据此推断 UME 的 Bokay Town 对应旧称 Luwein，即 RIA–Bokay Town（6120HA_Bokay Town_UPE36 ↔ 6180H-A_RIA_UPE24，10G）。**该条为别名推断，请现场确认**；如确认不是同一条链路，可在清单中把本项改为 missing 或替换设备名。"),
    _ipran(12, "R.I.A-Kakata city", ("6180H-A_RIA_UPE24", "6180H-A_Kakata_City_UPE29"), target="RIA ↔ Kakata City", note="UME 设备：6180H-A_RIA_UPE24 ↔ 6180H-A_Kakata_City_UPE29；10G 边。"),
    _ipran(13, "Gbarnga 2-Kpein 2", ("6120HA_Kpein2_UPE50", "M6K_2s16_Gbarnga_UPE76"), target="Kpein2 ↔ Gbarnga", level="编号规范化", note="用户写 Gbarnga 2；UME 当前 IPRAN 站名为 Gbarnga（MW 侧另有 Gbarnga2）。设备：6120HA_Kpein2_UPE50 ↔ M6K_2s16_Gbarnga_UPE76；10G 边。"),
    _ipran(14, "Kpein 2-Suakoko", ("6120H-S_Suakoko_UPE34", "6120HA_Kpein2_UPE50"), target="Suakoko ↔ Kpein2", note="UME 设备：6120H-S_Suakoko_UPE34 ↔ 6120HA_Kpein2_UPE50；10G 边。"),
    _ipran(15, "Kpein 2-Ganta", ("6120HA_Ganta_UPE55", "6120HA_Kpein2_UPE50"), target="Ganta ↔ Kpein2", note="UME 设备：6120HA_Ganta_UPE55 ↔ 6120HA_Kpein2_UPE50；该折叠边含 2 条物理链路（1GE + 10GE），每时刻取组内最大（最忙端口）。"),

    # ---------------- DWDM ----------------
    _dwdm(1, "HQ-ODC", None, "当前 UME DWDM 拓扑 10 个节点无 HQ；不存在 HQ–ODC 直连 span。本地 DWDM 仅有收/发光功率(dBm)，无流量/利用率。"),
    _dwdm(2, "HQ-KAKATA CITY", None, "无 HQ 节点；当前有 Kakata–Orange、Kakata–Gbarnga、Kakata–RIA 等 span。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(3, "HQ-R.I.A", None, "无 HQ 节点；当前有 RIA–Orange、RIA–Kakata、RIA–Buchanan 等 span。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(4, "R.I.A-Kakata city", "RIA–Kakata", "当前 DWDM 拓扑有直连 span RIA–Kakata；但本地 DWDM 仅有收/发光功率(dBm)，无流量/利用率，本项留空。"),
    _dwdm(5, "HQ-Gbarnga 2", None, "无 HQ 节点；当前 Gbarnga 相关 span 为 Gbarnga–Kakata、Gbarnga–Botota、Gbarnga–Sanniqueline。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(6, "HQ-Buchanan 2", None, "无 HQ 节点；当前 Buchanan 相关 span 为 Buchanan–RIA、Buchanan–Botota。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(7, "HQ-Sanniquellie 2", None, "无 HQ 节点；当前 Sanniqueline 相关 span 为 Sanniqueline–Gbarnga、Sanniqueline–Tokadeh、Sanniqueline–Danane。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(8, "HQ-Tokadeh", None, "无 HQ 节点；当前 Tokadeh 相关 span 为 Tokadeh–Botota、Tokadeh–Sanniqueline、Tokadeh–Danane。本地 DWDM 仅有光功率，无流量/利用率。"),
    _dwdm(9, "Botota-Gbarnga 2", "Botota–Gbarnga", "当前 DWDM 拓扑有直连 span Botota–Gbarnga；但本地 DWDM 仅有收/发光功率(dBm)，无流量/利用率，本项留空。"),
    _dwdm(10, "Botota-Tokadeh", "Botota–Tokadeh", "当前 DWDM 拓扑有直连 span Botota–Tokadeh；但本地 DWDM 仅有收/发光功率(dBm)，无流量/利用率，本项留空。"),
    _dwdm(11, "Botota-Buchanan 2", "Botota–Buchanan", "当前 DWDM 拓扑有直连 span Botota–Buchanan；但本地 DWDM 仅有收/发光功率(dBm)，无流量/利用率，本项留空。"),
]

CATALOG_BY_ID = {x["id"]: x for x in LINKS}
assert len(LINKS) == 41 and len(CATALOG_BY_ID) == 41
