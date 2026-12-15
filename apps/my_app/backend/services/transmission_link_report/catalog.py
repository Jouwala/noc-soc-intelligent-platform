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

⚠ 用户 2026-12-15 要求：**Excel 内所有可见文字必须为英文，不得出现中文**。
本文件中 status / match_level / note / source 等会写入工作簿的字段一律写英文；
中文只允许留在源码注释/文档字符串里（不进 xlsx）。改字段后请跑
``tests/test_transmission_link_report.py`` 的 CJK 扫描守卫。
"""
from __future__ import annotations

from typing import Any

MW = "MW"
IPRAN = "IPRAN"
DWDM = "DWDM"

SOURCE_MW = "app.mw_ume_bw_ultilazation (UME MW daily KPI)"
SOURCE_IPRAN = "ipran_ume 15-min KPI + current UME IPRAN topology"
SOURCE_DWDM = "ipran_ume.DWDM_OPTICAL_me_15mins (optical power only) + DWDM topology"


def _mw(seq: int, label: str, sites: tuple[str, str] | None, level: str, note: str) -> dict[str, Any]:
    return {
        "id": f"mw-{seq:02d}", "domain": MW, "seq": seq, "label": label,
        "kind": "mw_kpi" if sites else "mw_missing",
        "status": "Available" if sites else "Blank (no MW KPI)",
        "match_level": level, "mw_sites": list(sites) if sites else None,
        "ipran_nodes": None, "dwdm_span": None, "note": note, "source": SOURCE_MW,
    }


def _ipran(seq: int, label: str, nodes: tuple[str, str] | None, *, alias: bool = False,
           level: str = "Exact", target: str = "", note: str = "") -> dict[str, Any]:
    if nodes is None:
        kind = "ipran_missing"
        status = "Blank (no IPRAN endpoint)" if level == "No endpoint" else "Blank (no direct IPRAN edge)"
    elif alias:
        kind, status = "ipran_alias", "Available (alias pending confirmation)"
    else:
        kind, status = "ipran_kpi", "Available"
    return {
        "id": f"ipran-{seq:02d}", "domain": IPRAN, "seq": seq, "label": label,
        "kind": kind, "status": status, "match_level": level,
        "mw_sites": None, "ipran_nodes": list(nodes) if nodes else None,
        "ume_target": target or None, "dwdm_span": None, "note": note, "source": SOURCE_IPRAN,
    }


def _dwdm(seq: int, label: str, span: str | None, note: str) -> dict[str, Any]:
    return {
        "id": f"dwdm-{seq:02d}", "domain": DWDM, "seq": seq, "label": label,
        "kind": "dwdm_missing", "status": "Blank (DWDM optical power only)",
        "match_level": "Topology span only; no traffic metrics" if span else "No same-name direct span in topology",
        "mw_sites": None, "ipran_nodes": None, "dwdm_span": span, "note": note, "source": SOURCE_DWDM,
    }


LINKS: list[dict[str, Any]] = [
    # ---------------- MW ----------------
    _mw(1, "Klay-ricks", ("Klay", "Ricks"), "Exact (case-insensitive)",
        "UME sites Klay / Ricks; main direction from zte_mw_links (Ricks → Klay)."),
    _mw(2, "Ricks-Banjor", ("Ricks", "Banjor"), "Exact",
        "UME sites Ricks / Banjor; main direction from zte_mw_links (Banjor → Ricks)."),
    _mw(3, "Tubmanburg-Compound su", ("Tubmanburg", "CompoundSu"), "Normalized site name (CompoundSu)",
        "UME site CompoundSu; main direction CompoundSu → Tubmanburg."),
    _mw(4, "Gbarnga-Weinzu", ("Gbarnga2", "Weinzu"), "Normalized site name (Gbarnga2)",
        "UME sites Gbarnga2 / Weinzu; main direction from zte_mw_links (Weinzu → Gbarnga2)."),
    _mw(5, "Gbarnga-Sammy", ("Gbarnga2", "Samay"), "Site alias (Samay)",
        "UME spelling Samay; UME site Gbarnga2; main direction Gbarnga2 → Samay."),
    _mw(6, "Gbarnga-Palala", ("Gbarnga2", "Palala"), "Normalized site name (Gbarnga2)",
        "UME sites Gbarnga2 / Palala. The MW topology page reports no KPI because the IP inventory does not match the KPI row IPs; this report reads the UME MW KPI by site-name pair directly (the data rows exist)."),
    _mw(7, "Ganta-Kpein 2", None, "No KPI",
        "UME MW KPI has no Ganta–Kpein 2 site pair in its full history (the same direction only exists as an IPRAN direct edge); this link is left blank."),
    _mw(8, "Cocopa-Kpein 2", ("Cocopa", "Kpein2"), "Normalized site name (Kpein2)",
        "UME sites Cocopa / Kpein2; main direction Cocopa → Kpein2. The MW topology page reports no KPI because the IP inventory does not match; this report reads the UME MW KPI directly."),
    _mw(9, "Cocopa-Kparglay", None, "No KPI",
        "UME MW KPI has no such site pair in its full history. Existing MW KPI neighbors: Cocopa → Flumpa / Kpein2 / Saclepea; Kparglay → Belege / Payee / Zayglay / Zuoplay. This link is left blank."),
    _mw(10, "Nwrokia-Gbaken", ("Nrokwia", "Gbanken"), "Site alias (Nrokwia / Gbanken)",
        "UME spellings Nrokwia / Gbanken. This link is absent from the current MW physical inventory; read UME MW KPI directly by site pair. No topology orientation exists, so the endpoint with larger 7-day cumulative TX throughput is the main sender (Nrokwia → Gbanken)."),
    _mw(11, "Woffiken-Tartuken", ("Woffiken", "Tartuken"), "Exact",
        "UME sites Woffiken / Tartuken; main direction from zte_mw_links (Tartuken → Woffiken)."),
    _mw(12, "Buchanan 2-Palm bay", ("Buchanan2", "PalmBay"), "Normalized site names (Buchanan2 / PalmBay)",
        "UME sites Buchanan2 / PalmBay; main direction Buchanan2 → PalmBay."),
    _mw(13, "Buchanan 2-Zardun", ("Buchanan2", "Zardun"), "Normalized site name (Buchanan2)",
        "UME sites Buchanan2 / Zardun; main direction Zardun → Buchanan2. The MW topology page reports no KPI because the IP inventory does not match; this report reads the UME MW KPI directly."),
    _mw(14, "Botota-Sammy", ("Botota", "Samay"), "Site alias (Samay)",
        "UME sites Botota / Samay; main direction Botota → Samay. The MW topology page reports no KPI because the IP inventory does not match; this report reads the UME MW KPI directly."),
    _mw(15, "Banjor-Kebbah", ("Banjor", "Kebbah"), "Exact",
        "UME sites Banjor / Kebbah; main direction from zte_mw_links (Kebbah → Banjor)."),

    # ---------------- IPRAN ----------------
    _ipran(1, "HQ-Logan town", None, level="No direct edge",
           note="Current UME IPRAN topology has no direct HQ–Logan Town edge: HQ-M6K-8S_Plus_PS01/PS02 connect only to SPE01/SPE02; Logan Town connects to SPE01 / NewKruTown / Sigma / Topoe / Chocolate City, etc. If you mean SPE01–Logan Town: that edge exists but both ends are ETH ports with no parsable speed, and the latest snapshot also has no usable traffic; this link is left blank."),
    _ipran(2, "HQ-Methodist compound", None, level="No endpoint",
           note="Current UME IPRAN topology has no Methodist Compound node/device, so no direct edge can be matched (the MW side has a MethodistCompound microwave site, but that is MW domain, not IPRAN); this link is left blank."),
    _ipran(3, "Banjor-Island clinic", None, level="No direct edge",
           note="UME IPRAN nodes Banjor (6120H-S_Banjor_UPE18) and IslandClinic (6120H-S_IslandClinic_UPE17) both exist, but there is no direct edge; both are two hops apart via NewKruTown, and the two hops must not be added together as one link; this link is left blank."),
    _ipran(4, "Banjor-Duala market", None, level="No direct edge",
           note="UME IPRAN nodes Banjor and DualaMarket both exist, but there is no direct edge; both connect to NewKruTown; this link is left blank."),
    _ipran(5, "SKD3-Morris farm", None, level="No direct edge",
           note="UME has SKD3 (6120H-S_SKD3_UPE21) and MorrisFarm, but no direct edge: SKD3 connects only to 72nd Road; MorrisFarm directly connects to SKD (M6K_2s16_SKD_UPE98), Redlight and Fendell. If you actually mean SKD–MorrisFarm, please confirm; this link is left blank."),
    _ipran(6, "SKD3-Redlight", None, level="No direct edge",
           note="UME has SKD3 and Redlight, but no direct edge; SKD3 connects only to 72nd Road. Redlight directly connects to MorrisFarm and StevenTolbert; SKD (M6K core) does not directly connect to Redlight either; this link is left blank."),
    _ipran(7, "LBS-Duport road", ("6120H-S_Duport_Road_UPE11", "M6K_2s16_LBS_UPE59"),
           target="Duport Road ↔ LBS",
           note="UME devices: 6120H-S_Duport_Road_UPE11 ↔ M6K_2s16_LBS_UPE59; 10G edge."),
    _ipran(8, "LBS-ELWA", ("6120H-S_ELWA_UPE68", "M6K_2s16_LBS_UPE59"),
           target="ELWA ↔ LBS",
           note="UME devices: 6120H-S_ELWA_UPE68 ↔ M6K_2s16_LBS_UPE59; source port 100GE, sink port 50GE (different speeds)."),
    _ipran(9, "LBS-Tower hill", ("6120H-S_Tower_Hill_UPE23", "M6K_2s16_LBS_UPE59"),
           target="Tower Hill ↔ LBS",
           note="UME devices: 6120H-S_Tower_Hill_UPE23 ↔ M6K_2s16_LBS_UPE59; 10G edge."),
    _ipran(10, "R.I.A-Tower hill", ("6120H-S_Tower_Hill_UPE23", "6180H-A_RIA_UPE24"),
           target="Tower Hill ↔ RIA",
           note="UME devices: 6120H-S_Tower_Hill_UPE23 ↔ 6180H-A_RIA_UPE24; 10G edge."),
    _ipran(11, "R.I.A-Luwein", ("6120HA_Bokay Town_UPE36", "6180H-A_RIA_UPE24"),
           alias=True, level="Alias inferred (pending confirmation)",
           target="Bokay Town ↔ RIA (Luwein alias inferred)",
           note="Current UME IPRAN topology has no Luwein node; the old site table lists Luwein(Bokaytown), so this report infers UME's Bokay Town corresponds to the old name Luwein, i.e. the RIA–Bokay Town direct edge (6120HA_Bokay Town_UPE36 ↔ 6180H-A_RIA_UPE24, 10G). **This alias is inferred and needs field confirmation.** If it is confirmed not to be the same link, change this item to missing or replace the device names in catalog.py."),
    _ipran(12, "R.I.A-Kakata city", ("6180H-A_RIA_UPE24", "6180H-A_Kakata_City_UPE29"),
           target="RIA ↔ Kakata City",
           note="UME devices: 6180H-A_RIA_UPE24 ↔ 6180H-A_Kakata_City_UPE29; 10G edge."),
    _ipran(13, "Gbarnga 2-Kpein 2", ("6120HA_Kpein2_UPE50", "M6K_2s16_Gbarnga_UPE76"),
           target="Kpein2 ↔ Gbarnga", level="Number normalization",
           note="The user writes Gbarnga 2; the current UME IPRAN site is named Gbarnga (the MW side has Gbarnga2). Devices: 6120HA_Kpein2_UPE50 ↔ M6K_2s16_Gbarnga_UPE76; 10G edge."),
    _ipran(14, "Kpein 2-Suakoko", ("6120H-S_Suakoko_UPE34", "6120HA_Kpein2_UPE50"),
           target="Suakoko ↔ Kpein2",
           note="UME devices: 6120H-S_Suakoko_UPE34 ↔ 6120HA_Kpein2_UPE50; 10G edge."),
    _ipran(15, "Kpein 2-Ganta", ("6120HA_Ganta_UPE55", "6120HA_Kpein2_UPE50"),
           target="Ganta ↔ Kpein2",
           note="UME devices: 6120HA_Ganta_UPE55 ↔ 6120HA_Kpein2_UPE50. This folded edge contains 2 physical links (1GE + 10GE); each timestamp takes the group maximum (busiest port)."),

    # ---------------- DWDM ----------------
    _dwdm(1, "HQ-ODC", None,
          "Current UME DWDM topology has 10 nodes and no HQ; there is no direct HQ–ODC span. Local DWDM data has only input/output optical power (dBm), no traffic/utilization."),
    _dwdm(2, "HQ-KAKATA CITY", None,
          "No HQ node; current spans include Kakata–Orange, Kakata–Gbarnga, Kakata–RIA, etc. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(3, "HQ-R.I.A", None,
          "No HQ node; current spans include RIA–Orange, RIA–Kakata, RIA–Buchanan, etc. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(4, "R.I.A-Kakata city", "RIA–Kakata",
          "Current DWDM topology has the direct span RIA–Kakata, but local DWDM data has only input/output optical power (dBm), no traffic/utilization; this link is left blank."),
    _dwdm(5, "HQ-Gbarnga 2", None,
          "No HQ node; current Gbarnga-related spans are Gbarnga–Kakata, Gbarnga–Botota, Gbarnga–Sanniqueline. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(6, "HQ-Buchanan 2", None,
          "No HQ node; current Buchanan-related spans are Buchanan–RIA, Buchanan–Botota. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(7, "HQ-Sanniquellie 2", None,
          "No HQ node; current Sanniqueline-related spans are Sanniqueline–Gbarnga, Sanniqueline–Tokadeh, Sanniqueline–Danane. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(8, "HQ-Tokadeh", None,
          "No HQ node; current Tokadeh-related spans are Tokadeh–Botota, Tokadeh–Sanniqueline, Tokadeh–Danane. Local DWDM data has only optical power, no traffic/utilization."),
    _dwdm(9, "Botota-Gbarnga 2", "Botota–Gbarnga",
          "Current DWDM topology has the direct span Botota–Gbarnga, but local DWDM data has only input/output optical power (dBm), no traffic/utilization; this link is left blank."),
    _dwdm(10, "Botota-Tokadeh", "Botota–Tokadeh",
          "Current DWDM topology has the direct span Botota–Tokadeh, but local DWDM data has only input/output optical power (dBm), no traffic/utilization; this link is left blank."),
    _dwdm(11, "Botota-Buchanan 2", "Botota–Buchanan",
          "Current DWDM topology has the direct span Botota–Buchanan, but local DWDM data has only input/output optical power (dBm), no traffic/utilization; this link is left blank."),
]

CATALOG_BY_ID = {x["id"]: x for x in LINKS}
assert len(LINKS) == 41 and len(CATALOG_BY_ID) == 41
