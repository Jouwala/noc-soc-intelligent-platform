# -*- coding: utf-8 -*-
"""DWDM 设计值校验的测试（不连库、不连 UME）。

覆盖四件容易静默失效的事：

1. 仓库里那份 `dwdm_design_values.json` 仍然是 14 条链路、每条两个方向、
   判定容差 0 —— 报表重生成后结构被改坏要在这里拦下；
2. `assess()` 的三种状态：超设计 / 正常 / 无数据（没有实测不是 0 dB）；
3. 反向方向「板卡对匹配不上 → 站点对兜底」只在站点对唯一时生效；
   并行链路（同一对站点两条链）绝不按站点合并；
4. `build_config()` 把同一 Link Name 的两行合并，设计值冲突时直接报错。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.services.ipran_topo import dwdm_design as dd  # noqa: E402


def _port(board: str, direction: str = "OUT") -> str:
    """板卡串 → 端口名（读端板卡正则只认 `板卡[sh-sl-slot]-` 前缀）。"""
    return f"{board.split('-', 1)[1]}-OTS_TTP_{direction}:1"


def _edge(rows, s="a", t="b"):
    return {"s": s, "t": t, "n": len(rows), "ports": [], "opticalPorts": rows}


def _row(src_board: str, dst_board: str, loss: float | None, inferred=False):
    src_site, src_rest = src_board.split("-", 1)
    dst_site, dst_rest = dst_board.split("-", 1)
    return {
        "me": src_site, "port": _port(src_board, "So"),
        "peerMe": dst_site, "peerPort": _port(dst_board, "Si"),
        "lossDb": loss, "inferred": inferred,
    }


def _cfg(links):
    rows = []
    for link in links:
        for src, dst in link["directions"]:
            rows.append({
                "link": link["link"], "src": src, "dst": dst,
                "design": link["designDb"], "measured": None, "remark": None,
            })
    return dd.build_config(rows, source="unit-test.xlsx", report_date="2026-10-28")


def test_repo_config_is_fourteen_links_with_two_directions_each():
    cfg = dd.load_config()
    assert cfg["toleranceDb"] == 0.0
    assert len(cfg["links"]) == 14
    for link in cfg["links"]:
        assert link["designDb"] > 0
        assert link["a"] and link["b"]
        assert len(link["directions"]) == 2, link["link"]
        for d in link["directions"]:
            assert dd.site_of(d["src"]) in (link["a"], link["b"])
            assert dd.site_of(d["dst"]) in (link["a"], link["b"])


def test_assess_marks_over_design_normal_and_no_data():
    cfg = _cfg([{
        "link": "A-EA[0-1-1]-So_B-EB[0-1-1]-Si",
        "designDb": 10.0,
        "directions": [("A-EA[0-1-1]", "B-EB[0-1-1]"),
                       ("B-EA[0-1-2]", "A-EB[0-1-2]")],
    }])
    link = "A-EA[0-1-1]-So_B-EB[0-1-1]-Si"

    # 15 > 10 → 超设计
    got = dd.assess([_edge([_row("A-EA[0-1-1]", "B-EB[0-1-1]", 15.0)])], cfg)
    assert got["total"] == 1 and got["high"] == 1 and got["abnormal"] == 1
    assert got["links"][0]["link"] == link
    assert got["links"][0]["status"] == "high"
    assert got["links"][0]["deltaDb"] == 5.0

    # 8 ≤ 10 → 正常
    got = dd.assess([_edge([_row("A-EA[0-1-1]", "B-EB[0-1-1]", 8.0)])], cfg)
    assert got["normal"] == 1 and got["high"] == 0 and got["abnormal"] == 0
    assert got["links"][0]["lossDb"] == 8.0

    # 没有任何实测 → noData（不是 0 dB、不算正常）
    got = dd.assess([_edge([_row("A-EA[0-1-1]", "B-EB[0-1-1]", None)])], cfg)
    assert got["noData"] == 1 and got["abnormal"] == 1
    assert got["links"][0]["status"] == "noData"
    assert got["links"][0]["lossDb"] is None


def test_assess_takes_worst_direction_and_span_fallback_only_when_unique():
    """反向方向板卡对与报表对不上时，站点对唯一才允许兜底（标 match=span）。"""
    cfg = _cfg([{
        "link": "A-EA[0-1-1]-So_B-EB[0-1-1]-Si",
        "designDb": 10.0,
        "directions": [("A-EA[0-1-1]", "B-EB[0-1-1]"),
                       ("B-EA[0-1-2]", "A-EB[0-1-2]")],
    }])
    rows = [
        _row("A-EA[0-1-1]", "B-EB[0-1-1]", 9.0),
        # 板卡对不在报表里，但站点对是 A↔B 且只有这一条链路 → 兜底收进来
        _row("B-EA[9-9-9]", "A-EB[9-9-9]", 14.0, inferred=True),
    ]
    got = dd.assess([_edge(rows)], cfg)
    link = got["links"][0]
    assert link["status"] == "high"
    assert link["lossDb"] == 14.0  # 取最差方向
    matches = {d["src"]: d["match"] for d in link["directions"]}
    assert matches["B-EA[9-9-9]"] == "span"
    assert matches["A-EA[0-1-1]"] == "exact"


def test_assess_does_not_merge_parallel_links_by_site_pair():
    """同一对站点两条链（不同板卡）时，站点对兜底必须关闭，否则会把两条的基准混在一起。"""
    cfg = _cfg([
        {"link": "A-EA[0-1-1]-So_B-EB[0-1-1]-Si", "designDb": 40.0,
         "directions": [("A-EA[0-1-1]", "B-EB[0-1-1]")]},
        {"link": "A-EA[0-2-2]-So_B-EB[0-2-2]-Si", "designDb": 32.0,
         "directions": [("A-EA[0-2-2]", "B-EB[0-2-2]")]},
    ])
    rows = [_row("A-EA[0-1-1]", "B-EB[0-1-1]", 17.0)]
    got = dd.assess([_edge(rows)], cfg)
    by_link = {x["link"]: x for x in got["links"]}
    assert by_link["A-EA[0-1-1]-So_B-EB[0-1-1]-Si"]["status"] == "normal"
    # 第二条链没有精确匹配，且站点对不唯一 → 不能拿 17 dB 去判它
    assert by_link["A-EA[0-2-2]-So_B-EB[0-2-2]-Si"]["status"] == "noData"


def test_build_config_merges_directions_and_rejects_conflicting_designs():
    rows = [
        {"link": "L1", "src": "A-EA[0-1-1]", "dst": "B-EB[0-1-1]", "design": 42.2},
        {"link": "L1", "src": "B-EA[0-1-2]", "dst": "A-EB[0-1-2]", "design": 42.2},
    ]
    cfg = dd.build_config(rows, source="r.xlsx", report_date="2026-10-28")
    assert len(cfg["links"]) == 1
    assert len(cfg["links"][0]["directions"]) == 2
    assert cfg["links"][0]["a"] == "A" and cfg["links"][0]["b"] == "B"

    bad = rows + [{"link": "L1", "src": "A-EA[0-1-1]", "dst": "B-EB[0-1-1]", "design": 40.0}]
    try:
        dd.build_config(bad, source="r.xlsx")
    except ValueError as exc:
        assert "不一致" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("设计值冲突没有报错")


def test_attach_design_to_rows_matches_by_link_name_not_site_pair():
    """折叠边里的并行链路设计值不同：逐行按 linkName 取自己的基准，没有设计值的行不写字段。"""
    link1 = "A-EA[0-1-1]-So_B-EB[0-1-1]-Si"
    link2 = "A-EA[0-2-2]-So_B-EB[0-2-2]-Si"
    cfg = _cfg([
        {"link": link1, "designDb": 40.0,
         "directions": [("A-EA[0-1-1]", "B-EB[0-1-1]")]},
        {"link": link2, "designDb": 32.0,
         "directions": [("A-EA[0-2-2]", "B-EB[0-2-2]")]},
    ])
    summary = dd.assess([], cfg)
    rows = [
        {**_row("A-EA[0-1-1]", "B-EB[0-1-1]", 17.0), "linkName": link1},
        {**_row("A-EA[0-2-2]", "B-EB[0-2-2]", 12.0), "linkName": link2},
        # 同一链路没有实测（loss=None）的行也显示设计值（两个方向/两端的行共用）
        {**_row("B-EB[0-1-1]", "A-EA[0-1-1]", None, inferred=True), "linkName": link1},
        # 大小写/多余空白不影响匹配
        {**_row("A-EA[0-1-1]", "B-EB[0-1-1]", None), "linkName": "  " + link1.upper()},
        # 站内 self-loop 等没有设计值的链路：不写字段（界面显示 N/A，不是 0）
        {**_row("A-EA[9-9-9]", "B-EB[9-9-9]", 5.0), "linkName": "A-EA[9-9-9]-So_B-EB[9-9-9]-Si"},
    ]
    edge = _edge(rows)
    assert dd.attach_design_to_rows([edge], summary) == 4
    assert [r.get("designDb") for r in edge["opticalPorts"]] == [40.0, 32.0, 40.0, 40.0, None]

    # 设计值摘要为空（配置缺失/错误）时不贴任何值，不冒充 0 dB
    empty_edge = _edge([{**_row("A-EA[0-1-1]", "B-EB[0-1-1]", 17.0), "linkName": link1}])
    assert dd.attach_design_to_rows([empty_edge], dd.empty_summary("config missing")) == 0
    assert "designDb" not in empty_edge["opticalPorts"][0]


def test_dwdm_annotate_edges_attaches_design_to_every_row_of_the_link(monkeypatch):
    """端到端：拓扑光功率行带 linkName；推断的反向行也取原链路的设计值。"""
    from backend.services.ipran_topo import layers, topo_optical as opt

    link = "A-EA[0-1-1]-OTS_TTP_So:1(OUT)_B-EB[0-1-1]-OTS_TTP_Si:1(IN)"
    cfg = _cfg([{
        "link": link, "designDb": 10.0,
        "directions": [("A-EA[0-1-1]", "B-EB[0-1-1]"),
                       ("B-EA[0-1-2]", "A-EB[0-1-2]")],
    }])
    snap_rows = {
        ("a", "ea[0-1-1]-ots_ttp_so:1(out)"):
            {"out": 11.0, "in": None, "inMin": None, "port": "EA[0-1-1]-OTS_TTP_So:1(OUT)"},
        ("b", "eb[0-1-1]-ots_ttp_si:1(in)"):
            {"out": None, "in": -1.0, "inMin": None, "port": "EB[0-1-1]-OTS_TTP_Si:1(IN)"},
        # 同 ME 同 shelf 的伙伴板卡：推断的反向方向
        ("b", "ea[0-1-2]-ots_ttp_so:1(out)"):
            {"out": 12.0, "in": None, "inMin": None, "port": "EA[0-1-2]-OTS_TTP_So:1(OUT)"},
        ("a", "eb[0-1-2]-ots_ttp_si:1(in)"):
            {"out": None, "in": -2.0, "inMin": None, "port": "EB[0-1-2]-OTS_TTP_Si:1(IN)"},
    }
    snap = {"source": "ume", "table": "T", "sampledAt": "2026-12-08 11:19:00",
            "rowCount": 4, "meCount": 2, "error": None, "rows": snap_rows}
    monkeypatch.setattr(opt, "read_snapshot", lambda layer="ipran": snap)
    monkeypatch.setattr(dd, "load_config", lambda: cfg)

    # 同样的一条边再加一条没有设计值的站内链路（有光功率值）：行不应拿到设计值
    no_design = "A-EA[9-9-9]-OTS_TTP_So:1(OUT)_B-EB[9-9-9]-OTS_TTP_Si:1(IN)"
    snap_rows[("a", "ea[9-9-9]-ots_ttp_so:1(out)")] = {
        "out": 3.0, "in": None, "inMin": None, "port": "EA[9-9-9]-OTS_TTP_So:1(OUT)"}
    snap_rows[("b", "eb[9-9-9]-ots_ttp_si:1(in)")] = {
        "out": None, "in": -4.0, "inMin": None, "port": "EB[9-9-9]-OTS_TTP_Si:1(IN)"}
    edge = {"s": "a", "t": "b", "ports": [link, no_design]}
    nodes = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    meta = opt.annotate_edges([edge], nodes, layers.LAYERS["dwdm"])

    assert meta["design"]["total"] == 1
    rows = edge["opticalPorts"]
    assert len([r for r in rows if r.get("linkName") == link]) == 4
    assert len([r for r in rows if r.get("inferred") and r.get("linkName") == link]) == 2
    assert all(r.get("designDb") == 10.0 for r in rows if r.get("linkName") == link)
    other = [r for r in rows if r.get("linkName") == no_design]
    assert other and all("designDb" not in r for r in other)
