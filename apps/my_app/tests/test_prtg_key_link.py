# -*- coding: utf-8 -*-
"""Key Link 页签：地图解析、kbit/s 换算、纵轴，全程不连 PRTG。"""
import threading
import time
from datetime import datetime, timedelta

from backend.services.prtg.client import PrtgConfig
from backend.services.prtg.key_link import (
    P90_THRESHOLD_PCT,
    assemble_key_link,
    fetch_key_link,
    kbit_s_from_channel,
    parse_map_graphs,
    parse_sensor_labels,
    parse_chart_title,
    points_from_historic,
    same_slot_p90,
    series_stats,
)
from backend.services.prtg.parsing import parse_historic_csv

MAP_HTML = """
<div id="mapshow" data-mapid="2389">
<div class="map_object map_graph" id="mapelement_2389_2" objectid="2736" subid="2" style="height:115px;width:425px;top:281px;left:11px;z-index:2">
  <div class="PNGGraph livegraph" data-graphid="0"></div>
</div>
<div class="map_object map_graph" id="mapelement_2389_1" objectid="2962" subid="1" style="height:140px;width:440px;top:10px;left:20px;z-index:1">
  <div class="PNGGraph livegraph" data-graphid="0"></div>
</div>
</div>
"""

CSV = """Date Time,Date Time(RAW),Traffic Total (volume),Traffic Total (volume)(RAW),Traffic Total (speed),Traffic Total (speed)(RAW),Traffic In (volume),Traffic In (volume)(RAW),Traffic In (speed),Traffic In (speed)(RAW),Traffic Out (volume),Traffic Out (volume)(RAW),Traffic Out (speed),Traffic Out (speed)(RAW),Coverage,Coverage(RAW)
12/1/2026 1:00:00 PM,46357.5416667,1 KByte,1024,1000 kbit/s,125000,1 KByte,1024,4959554 kbit/s,619944250,1 KByte,1024,900000 kbit/s,112500000,100 %,100
12/1/2026 1:05:00 PM,46357.5451389,1 KByte,1024,1100 kbit/s,137500,1 KByte,1024,7007696 kbit/s,875962000,1 KByte,1024,861000 kbit/s,107625000,100 %,100
Averages (of 2 values),,1 KByte,1024,1050 kbit/s,131250,1 KByte,1024,1 kbit/s,1,1 KByte,1024,1 kbit/s,1,100 %,100
"""

DENIED = """<sensordata><name><![CDATA[Access Denied]]></name>
<parentgroupname><![CDATA[Access Denied]]></parentgroupname>
<parentdevicename><![CDATA[Access Denied]]></parentdevicename></sensordata>"""

NAMED = """<sensordata><name><![CDATA[GGC_CACHE E1/19]]></name>
<parentgroupname><![CDATA[Core Routing]]></parentgroupname>
<parentdevicename><![CDATA[NEXUS4]]></parentdevicename></sensordata>"""


def test_parse_map_graphs_orders_later():
    graphs = parse_map_graphs(MAP_HTML)
    assert [g["sensor_id"] for g in graphs] == [2736, 2962]
    assert graphs[0]["top"] == 281
    assert graphs[0]["graph_id"] == 0
    assert graphs[1]["left"] == 20


def test_parse_map_graphs_ignores_inner_graph_style():
    """内层 PNGGraph 的 style 只有宽高，不能把外层的 top/left 盖掉。"""
    html = """
    <div class="map_object map_graph" objectid="2952" subid="263"
         style="height:138px;width:428px;top:140px;left:8px;z-index:164">
      <div class="PNGGraph" data-graphid="1" style="width:428px;height:138px;"></div>
    </div>
    <div class="map_object map_graph" objectid="2736" subid="1"
         style="height:115px;width:425px;top:10px;left:20px;z-index:1">
      <div class="PNGGraph" data-graphid="0" style="width:425px;height:115px;"></div>
    </div>
    """
    graphs = parse_map_graphs(html)
    assert [(g["sensor_id"], g["top"], g["left"]) for g in graphs] == [
        (2952, 140, 8),
        (2736, 10, 20),
    ]


def test_kbit_prefers_display_and_keeps_zero():
    assert kbit_s_from_channel({"value_display": "4,959,554 kbit/s", "value_num": 1}) == 4959554
    assert kbit_s_from_channel({"value_display": None, "value_num": 125000}) == 1000
    assert kbit_s_from_channel({"value_display": "0 kbit/s", "value_num": 0}) == 0
    # 不足 10 kbit/s 不能四舍五入成 0，否则低流量图会被画成一条平线
    assert kbit_s_from_channel({"value_display": "0.35 kbit/s", "value_num": 43}) == 0.35
    assert kbit_s_from_channel({"value_display": None, "value_num": None}) is None
    assert kbit_s_from_channel(None) is None


def test_points_skip_summary_row_and_scale_axis_like_live_graph():
    points = points_from_historic(parse_historic_csv(CSV))
    assert len(points) == 2
    assert points[0]["in_kbit_s"] == 4959554
    assert points[1]["out_kbit_s"] == 861000
    stats = series_stats(points)
    assert stats["in_min_kbit_s"] == 4959554
    assert stats["in_max_kbit_s"] == 7007696
    # 两条曲线都在高位，纵轴不从 0 起
    assert stats["y_min_kbit_s"] > 0
    assert stats["y_max_kbit_s"] > 7007696
    # 从 0 起的安静链路
    flat = series_stats([{"t": "t", "in_kbit_s": 10, "out_kbit_s": 0}])
    assert flat["y_min_kbit_s"] == 0
    zeros = series_stats([{"t": "t", "in_kbit_s": 0, "out_kbit_s": 0}])
    assert zeros["y_min_kbit_s"] == 0
    assert zeros["y_max_kbit_s"] > 0


def test_denied_label_is_not_a_name():
    assert parse_sensor_labels(DENIED) == {"name": None, "group_name": None, "device_name": None}
    named = parse_sensor_labels(NAMED)
    assert named["name"] == "GGC_CACHE E1/19"
    assert named["group_name"] == "Core Routing"
    assert named["device_name"] == "NEXUS4"


class _FakeClient:
    def __init__(self, xml: str):
        self.xml = xml
        self.closed = False

    def get_text(self, path, params=None):
        if path == "/controls/mapview.htm":
            return MAP_HTML
        if path == "/api/getsensordetails.xml":
            return self.xml
        raise AssertionError(path)

    def close(self):
        self.closed = True


def test_fetch_assembles_map_order_without_network():
    seen = []

    def fetcher(_config, sensor_id, _start, _end):
        seen.append(sensor_id)
        return points_from_historic(parse_historic_csv(CSV))

    payload = fetch_key_link(
        client=_FakeClient(NAMED),
        config=PrtgConfig(base_url="http://prtg.invalid", username="u", passhash="secret"),
        now=datetime(2026, 12, 1, 15, 0, 0),
        use_cache=False,
        local_labels=lambda _ids: {},
        point_fetcher=fetcher,
    )
    assert payload["map_id"] == 2389
    assert payload["unit"] == "kbit/s"
    assert payload["names_available"] is True
    assert [g["sensor_id"] for g in payload["graphs"]] == [2962, 2736]
    assert payload["graphs"][0]["name"] == "GGC_CACHE E1/19"
    assert payload["graphs"][0]["group_name"] == "Core Routing"
    assert payload["graphs"][0]["in_max_kbit_s"] == 7007696
    assert sorted(seen) == [2736, 2962]
    assert "secret" not in str(payload)


def test_fetch_marks_names_unavailable_when_prtg_denies():
    payload = fetch_key_link(
        client=_FakeClient(DENIED),
        config=PrtgConfig(base_url="http://prtg.invalid", username="u", passhash="secret"),
        now=datetime(2026, 12, 1, 15, 0, 0),
        use_cache=False,
        local_labels=lambda _ids: {},
        point_fetcher=lambda *_args: [],
    )
    assert payload["names_available"] is False
    assert payload["graphs"][0]["name"] is None
    assert "Access Denied" not in str(payload)


def test_assemble_puts_min_max_only_on_inbound():
    graphs = [{"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0}]
    points = [{"t": "2026-12-01T13:00:00Z", "in_kbit_s": 5, "out_kbit_s": 1}]
    payload = assemble_key_link(
        graphs, {1: points}, {1: {"name": "A", "group_name": None, "device_name": None}},
        names_checked=True, generated_at=datetime(2026, 12, 1, 15, 0, 0),
    )
    assert payload["graphs"][0]["in_min_kbit_s"] == 5
    assert payload["count"] == 1
    # 没有传基线：这次调用不做 P90 判定，不能显示成「未超过 20%」
    assert payload["p90"] is None
    assert payload["graphs"][0]["p90_abnormal"] is None


def _slot_samples(day_values):
    """[(日, 时, 分, 值), ...] → same_slot_p90 的输入。"""
    return [
        (datetime(2026, 12, day, hour, minute), value)
        for day, hour, minute, value in day_values
    ]


def test_same_slot_p90_uses_previous_days_at_the_same_slot():
    target = datetime(2026, 12, 8, 10, 5)
    samples = _slot_samples([
        (1, 10, 0, 100.0),
        (2, 10, 0, 200.0),
        (3, 10, 5, 300.0),
        (4, 10, 10, 400.0),
        (5, 18, 0, 9999.0),  # 不同时刻档，不能进
        (6, 10, 30, 8888.0),  # 超出 ±5 分钟
        (8, 10, 0, 0.0),     # 今天，不能进（会把下跌稀释掉）
    ])
    got = same_slot_p90(samples, target)
    assert got is not None
    assert got["days"] == 4
    assert got["samples"] == 4
    # 100/200/300/400 的最近秩 P90 = 400
    assert got["p90"] == 400.0


def test_same_slot_p90_needs_three_days_and_a_positive_baseline():
    target = datetime(2026, 12, 8, 10, 5)
    two_days = _slot_samples([(6, 10, 0, 100.0), (7, 10, 0, 200.0)])
    assert same_slot_p90(two_days, target) is None
    idle = _slot_samples([(5, 10, 0, 0.0), (6, 10, 0, 0.0), (7, 10, 0, 0.0)])
    assert same_slot_p90(idle, target) is None
    assert same_slot_p90([], target) is None


def test_same_slot_p90_handles_midnight_band():
    target = datetime(2026, 12, 8, 0, 2)
    samples = _slot_samples([
        (5, 23, 58, 10.0),
        (6, 0, 0, 20.0),
        (7, 23, 59, 30.0),
    ])
    got = same_slot_p90(samples, target)
    assert got is not None
    assert got["days"] == 3


def _graph(sensor_id: int, top: int) -> dict:
    return {"sensor_id": sensor_id, "graph_id": 0, "top": top, "left": 0}


def _labels(count: int) -> dict:
    return {
        sensor_id: {"name": f"L{sensor_id}", "group_name": None, "device_name": None}
        for sensor_id in range(1, count + 1)
    }


def test_assemble_p90_flags_only_drops_over_20_percent():
    graphs = [_graph(1, 0), _graph(2, 10), _graph(3, 20)]
    points = {
        1: [{"t": "2026-12-08T10:00:00Z", "in_kbit_s": 70, "out_kbit_s": 0}],
        2: [{"t": "2026-12-08T10:00:00Z", "in_kbit_s": 80, "out_kbit_s": 0}],
        3: [{"t": "2026-12-08T10:00:00Z", "in_kbit_s": 90, "out_kbit_s": 0}],
    }
    baselines = {
        sensor_id: {"p90": 100.0, "samples": 18, "days": 6}
        for sensor_id in (1, 2, 3)
    }
    payload = assemble_key_link(
        graphs, points, _labels(3),
        names_checked=True, generated_at=datetime(2026, 12, 8, 10, 5),
        baselines=baselines,
    )
    assert payload["p90"]["abnormal_count"] == 1
    assert payload["p90"]["compared"] == 3
    assert payload["p90"]["no_baseline"] == 0
    assert payload["p90"]["threshold_pct"] == 20
    assert P90_THRESHOLD_PCT == 20.0
    assert payload["p90"]["baseline_days"] == 6
    assert payload["p90"]["latest_at"] == "2026-12-08T10:00:00Z"
    rows = {graph["sensor_id"]: graph for graph in payload["graphs"]}
    assert rows[1]["p90_drop_pct"] == 30.0 and rows[1]["p90_abnormal"] is True
    # 正好 20% 不算「超过」
    assert rows[2]["p90_drop_pct"] == 20.0 and rows[2]["p90_abnormal"] is False
    assert rows[3]["p90_drop_pct"] == 10.0 and rows[3]["p90_abnormal"] is False


def test_assemble_marks_links_without_baseline_as_unknown():
    graphs = [_graph(1, 0), _graph(2, 10)]
    points = {
        1: [{"t": "2026-12-08T10:00:00Z", "in_kbit_s": 70, "out_kbit_s": 0}],
        2: [{"t": "2026-12-08T10:00:00Z", "in_kbit_s": 70, "out_kbit_s": 0}],
    }
    payload = assemble_key_link(
        graphs, points, _labels(2),
        names_checked=True, generated_at=datetime(2026, 12, 8, 10, 5),
        baselines={1: {"p90": 100.0, "samples": 9, "days": 3}},
    )
    assert payload["p90"]["abnormal_count"] == 1
    assert payload["p90"]["compared"] == 1
    assert payload["p90"]["no_baseline"] == 1
    rows = {graph["sensor_id"]: graph for graph in payload["graphs"]}
    assert rows[2]["p90_drop_pct"] is None
    assert rows[2]["p90_abnormal"] is None
    assert rows[2]["p90_in_kbit_s"] is None


# ---------------- 图题取名（chart.svg） ----------------

CHART_SVG = """<?xml version='1.0' encoding='UTF-8' standalone='no'?>
<svg xmlns="http://www.w3.org/2000/svg" width="425" height="115">
<text x="5" y="10">0</text>
<text x="5" y="20">71,723,000</text>
<text x="5" y="30">3:15 PM</text>
<text x="200" y="10">Sensor: GGC_CACHE E1/19 (Live Graph, 2 hours)</text>
<text x="200" y="25">Core Routing / NEXUS4</text>
<text x="200" y="40">Max: 7,007,696 kbit/s</text>
</svg>"""


def test_parse_chart_title_reads_name_and_path():
    labels = parse_chart_title(CHART_SVG)
    assert labels["name"] == "GGC_CACHE E1/19"
    assert labels["group_name"] == "Core Routing"
    assert labels["device_name"] == "NEXUS4"
    assert labels["window_hours"] == 2
    assert labels["window_label"] == "Live Graph, 2 hours"


def test_parse_chart_title_keeps_parenthesised_name():
    svg = CHART_SVG.replace("GGC_CACHE E1/19", "(002) AML_TOKADEH_ISP Link")
    assert parse_chart_title(svg)["name"] == "(002) AML_TOKADEH_ISP Link"


def test_parse_chart_title_returns_empty_on_error_page():
    labels = parse_chart_title("Error creating chart.")
    assert labels == {
        "name": None, "group_name": None, "device_name": None,
        "window_hours": None, "window_label": None,
    }


def test_parse_chart_title_keeps_24h_window():
    svg = CHART_SVG.replace(
        "Sensor: GGC_CACHE E1/19 (Live Graph, 2 hours)",
        "Sensor: TOTAL TRAFFIC ON AAA eth12 (24 hours)",
    )
    labels = parse_chart_title(svg)
    assert labels["name"] == "TOTAL TRAFFIC ON AAA eth12"
    assert labels["window_hours"] == 24
    assert labels["window_label"] == "24 hours"


def test_parse_map_graphs_keeps_chart_params_without_credentials():
    html = (
        '<div class="map_object map_graph" objectid="2736" subid="1" '
        'style="height:115px;width:425px;top:281px;left:11px;z-index:2">'
        '<img src="/chart.png?forcepng=true&type=graph&id=2736&graphid=0&width=425'
        '&height=115&mapid=E70C614E&username=u&passhash=p">'
        "</div>"
    )
    graph = parse_map_graphs(html)[0]
    assert graph["chart_params"]["id"] == "2736"
    assert graph["chart_params"]["mapid"] == "E70C614E"
    assert "username" not in graph["chart_params"]
    assert "passhash" not in graph["chart_params"]


def test_fetch_uses_chart_title_when_object_pages_are_denied():
    html = MAP_HTML.replace(
        '<div class="PNGGraph livegraph" data-graphid="0"></div>',
        '<img src="/chart.png?type=graph&id=2962&graphid=0&mapid=E70C">',
    )

    class _Client:
        def get_text(self, path, params=None):
            if path == "/controls/mapview.htm":
                return html
            raise AssertionError(path)

        def close(self):
            pass

    def chart_fetcher(_config, items):
        assert items and all(params.get("mapid") == "E70C" for _, params in items)
        return {sid: {"name": "GGC_CACHE E1/19", "group_name": "Core Routing", "device_name": "NEXUS4"}
                for sid, _ in items}

    payload = fetch_key_link(
        client=_Client(),
        config=PrtgConfig(base_url="http://prtg.invalid", username="u", passhash="secret"),
        now=datetime(2026, 12, 1, 15, 0, 0),
        use_cache=False,
        local_labels=lambda _ids: {},
        point_fetcher=lambda *_args: [],
        chart_name_fetcher=chart_fetcher,
    )
    assert payload["names_available"] is True
    assert payload["graphs"][0]["name"] == "GGC_CACHE E1/19"
    assert payload["graphs"][0]["group_name"] == "Core Routing"


def test_fetch_key_link_single_flight(monkeypatch):
    """冷缓存并发只允许一个线程真正取数，其余复用同一份结果（2026-12-01 审核建议）。

    生产路径（不传任何测试替身）才会进 single-flight；这里把真正的取数换成
    计时桩，四个线程同时起跑，验证 build 只被调用一次、返回值是同一份。
    """
    from backend.services.prtg import key_link as K

    calls: list[int] = []
    lock = threading.Lock()

    def fake_build(**_kwargs):
        with lock:
            calls.append(1)
        time.sleep(0.2)
        return {"generated_at": "test", "graphs": [], "count": 0, "p90": None}

    monkeypatch.setattr(K, "_build_key_link", fake_build)
    monkeypatch.setattr(K, "_cache", {})

    barrier = threading.Barrier(4)
    results: list[dict] = []

    def worker() -> None:
        barrier.wait()
        results.append(K.fetch_key_link())

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1, f"冷缓存并发应只取数一次，实际 {len(calls)} 次"
    assert len(results) == 4
    assert all(item is results[0] for item in results), "并发请求应复用同一份 payload"


def test_seven_day_overlay_uses_saved_points_without_inventing_zeros():
    from datetime import datetime as dt

    from backend.services.prtg.key_link_store import bucket_time, overlay_saved, points_to_rows

    assert bucket_time(dt(2026, 12, 2, 10, 7, 30)) == dt(2026, 12, 2, 10, 5, 0)
    # 差 1 微秒满 5 分钟的行不能并进上一格
    assert bucket_time(dt(2026, 11, 30, 10, 34, 59, 999998)) == dt(2026, 11, 30, 10, 35, 0)
    rows = points_to_rows(2952, [
        {"t": "2026-12-02T10:06:00Z", "in_kbit_s": 100, "out_kbit_s": 1},
        {"t": "2026-12-02T10:07:00Z", "in_kbit_s": 0.35, "out_kbit_s": None},
    ])
    assert len(rows) == 1
    assert rows[0]["in_kbit"] == 0.35
    split = points_to_rows(2952, [
        {"t": "2026-11-30T10:30:00Z", "in_kbit_s": 1, "out_kbit_s": 1},
        {"t": "2026-11-30T10:34:59.999998Z", "in_kbit_s": 2, "out_kbit_s": 2},
    ])
    assert len(split) == 2
    structure = {
        "graphs": [{
            "sensor_id": 2952, "graph_id": 1, "top": 140, "left": 8,
            "name": "TOTAL TRAFFIC ON AAA eth12", "group_name": "Core Routing",
            "device_name": "24ONLINE AAA", "window_hours": 24, "window_label": "24 hours",
            "points": [],
        }],
        "names_available": True,
        "count": 1,
    }
    payload = overlay_saved(
        structure,
        [(2952, dt(2026, 12, 2, 10, 5), 1_700_000, 800_000)],
        filling=False,
        generated_at=dt(2026, 12, 2, 10, 10),
    )
    assert payload["window"] == "7d"
    assert payload["filling"] is False
    assert payload["graphs"][0]["points"][0]["in_kbit_s"] == 1_700_000
    assert payload["graphs"][0]["window_hours"] == 168
    assert payload["graphs"][0]["name"] == "TOTAL TRAFFIC ON AAA eth12"


def test_seven_day_coverage_uses_the_shortest_sensor():
    """覆盖度必须按每条链路算：一条写满 168h 不能掩盖另一条只写了 6h。"""
    from backend.services.prtg.key_link_store import _covered_hours

    now = datetime(2026, 12, 2, 12, 0, 0)
    rows = [
        (1, datetime(2026, 11, 25, 12, 0, 0), 1.0, 1.0),
        (1, datetime(2026, 12, 2, 11, 55, 0), 1.0, 1.0),
        (2, datetime(2026, 12, 2, 6, 0, 0), 1.0, 1.0),
        (2, datetime(2026, 12, 2, 11, 58, 0), 1.0, 1.0),
    ]
    assert _covered_hours(rows, now, [1]) == 168.0
    assert _covered_hours(rows, now, [1, 2]) == 6.0
    # 目标里混进一条没有数据的链路 → 整体视为未覆盖
    assert _covered_hours(rows, now, [1, 2, 3]) == 0.0
    assert _covered_hours([], now, [1]) == 0.0
    # 结构拿不到（没有目标）时不能算成已覆盖
    assert _covered_hours(rows, now, []) == 0.0
    # 只有旧样本（上游已停更）不算覆盖：否则页面会一直显示停更前的数据
    stale = [(1, datetime(2026, 11, 25, 12, 0, 0), 1.0, 1.0)]
    assert _covered_hours(stale, now, [1]) == 0.0


def test_seven_day_filling_only_while_a_fill_is_actually_running(monkeypatch):
    """没有结构 / 没有新起填充时不能报 filling，否则前端会无限轮询。"""
    from backend.services.prtg import key_link_store as K

    monkeypatch.setattr(K, "_hole_retried", set())
    structure = K.empty_structure()
    structure["graphs"] = [
        {"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0, "points": []},
    ]
    monkeypatch.setattr(K, "_cached_structure", lambda: structure)
    monkeypatch.setattr(K, "_read_rows", lambda _since: [])
    monkeypatch.setattr(K, "fill_running", lambda: False)
    monkeypatch.setattr(K, "schedule_refresh", lambda _ids, **_kw: False)
    assert K.load_seven_day()["filling"] is False
    # 已有填充在跑
    monkeypatch.setattr(K, "fill_running", lambda: True)
    assert K.load_seven_day()["filling"] is True
    # 本轮刚起填充、线程还没登记
    monkeypatch.setattr(K, "fill_running", lambda: False)
    monkeypatch.setattr(K, "schedule_refresh", lambda _ids, **_kw: True)
    assert K.load_seven_day()["filling"] is True
    # 结构拿不到（sensor_ids 为空）不能报 filling
    monkeypatch.setattr(K, "_cached_structure", lambda: K.empty_structure())
    assert K.load_seven_day()["filling"] is False


def test_seven_day_retries_a_mid_window_hole_only_once(monkeypatch):
    """窗口内有明显空洞时补一次全量；之后的刷新退回增量，不再每次重拉 7 天。"""
    from backend.services.prtg import key_link_store as K

    base = datetime.now().replace(microsecond=0)
    rows = [
        (1, base - timedelta(hours=168), 1.0, 1.0),
        (1, base - timedelta(minutes=1), 1.0, 1.0),
    ]
    structure = K.empty_structure()
    structure["graphs"] = [
        {"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0, "points": []},
    ]
    monkeypatch.setattr(K, "_hole_retried", set())
    monkeypatch.setattr(K, "_cached_structure", lambda: structure)
    monkeypatch.setattr(K, "_read_rows", lambda _since: rows)
    monkeypatch.setattr(K, "fill_running", lambda: False)
    calls: list[tuple[list[int], bool]] = []

    def fake_schedule(ids, *, full=False):
        calls.append((list(ids), full))
        return True

    monkeypatch.setattr(K, "schedule_refresh", fake_schedule)
    assert K.load_seven_day()["filling"] is True
    assert calls == [([1], True)]
    # 第二次：空洞已被标记补过，不再触发全量；退回「只补最近 1 小时」。
    assert K.load_seven_day()["filling"] is True
    assert calls == [([1], True), ([1], False)], "同一空洞不应每轮都拉满 7 天"


def test_holes_threshold_is_strictly_below_eighty_percent():
    """2016 桶的 80% 是 1612.8：1612 桶算空洞，1613 桶不算。"""
    from backend.services.prtg.key_link_store import _sensor_holes

    base = datetime(2026, 12, 2, 12, 0, 0)

    def rows_with(count: int):
        return [
            (1, base - timedelta(minutes=5 * index), 0.0, 0.0)
            for index in range(count)
        ]

    assert _sensor_holes(rows_with(1612), [1]) == {1}
    assert _sensor_holes(rows_with(1613), [1]) == set()


def test_holes_count_only_non_null_buckets():
    """行在但值全是 NULL 的桶不算覆盖（2026-12-28 归档空值事故）。"""
    from backend.services.prtg.key_link_store import _sensor_holes

    base = datetime(2026, 12, 2, 12, 0, 0)
    rows = []
    for index in range(2015):
        moment = base - timedelta(minutes=5 * index)
        empty = index < 448
        rows.append((1, moment, None if empty else 1.0, None if empty else 1.0))
    # 2015 行齐全，但只有 1567 个有值桶（< 1612.8）→ 必须判成空洞
    assert _sensor_holes(rows, [1]) == {1}
    # 只要 in / out 有一个非空就算有值，不把单通道缺值误判成空洞
    one_sided = [
        (1, base - timedelta(minutes=5 * index), 1.0, None)
        for index in range(2016)
    ]
    assert _sensor_holes(one_sided, [1]) == set()


def test_holes_trigger_on_high_null_ratio_even_when_usable_buckets_above_eighty_percent():
    """有值桶仍高于 80% 时，空值行占到 10% 也要触发一次全量回填。"""
    from backend.services.prtg.key_link_store import _sensor_holes

    base = datetime(2026, 12, 2, 12, 0, 0)

    def rows_with(null_rows: int):
        return [
            (
                1,
                base - timedelta(minutes=5 * index),
                None if index < null_rows else 1.0,
                None if index < null_rows else 1.0,
            )
            for index in range(2016)
        ]

    # 201 / 2016 = 9.97% 未到阈值，且 1815 个有值桶高于 80% → 不算空洞
    assert _sensor_holes(rows_with(201), [1]) == set()
    # 202 / 2016 = 10.02% 达到阈值；有值桶 1814 仍 > 1612.8，只能靠空值比例判出
    assert _sensor_holes(rows_with(202), [1]) == {1}
    # 250 / 2016 = 12.4% 同样按空值比例触发
    assert _sensor_holes(rows_with(250), [1]) == {1}


def test_seven_day_null_rows_trigger_a_full_refill_once(monkeypatch):
    """NULL 行占比高的链路：本次全量回填，同一空洞进程内只重试一次。"""
    from backend.services.prtg import key_link_store as K

    base = datetime.now().replace(microsecond=0)
    rows = []
    for index in range(2016):
        moment = base - timedelta(minutes=5 * (2015 - index))
        empty = index % 8 == 0  # 252 / 2016 = 12.5% 的 NULL 行
        rows.append((1, moment, None if empty else 1.0, None if empty else 1.0))
    structure = K.empty_structure()
    structure["graphs"] = [
        {"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0, "points": []},
    ]
    monkeypatch.setattr(K, "_hole_retried", set())
    monkeypatch.setattr(K, "_cached_structure", lambda: structure)
    monkeypatch.setattr(K, "_read_rows", lambda _since: rows)
    monkeypatch.setattr(K, "fill_running", lambda: False)
    calls: list[tuple[list[int], bool]] = []

    def fake_schedule(ids, *, full=False):
        calls.append((list(ids), full))
        return True

    monkeypatch.setattr(K, "schedule_refresh", fake_schedule)
    assert K.load_seven_day()["filling"] is True
    assert calls == [([1], True)]
    # 空值仍在（上游补不回来）时，同一进程内不再反复拉满 7 天
    assert K.load_seven_day()["filling"] is True
    assert calls == [([1], True), ([1], False)]


def test_write_rows_null_never_overwrites_existing_good_value(monkeypatch):
    """增量补数拿回空行时，不能把已归档的非空值抹成 NULL（2026-12-28 二次复查）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from backend.models.prtg_keylink import PrtgKeylinkPoint
    from backend.services.prtg import key_link_store as K

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    PrtgKeylinkPoint.__table__.create(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    monkeypatch.setattr(K, "SessionLocal", Session)
    monkeypatch.setattr(K, "DB_MODE", "sqlite")
    slot = datetime(2026, 12, 2, 10, 0, 0)
    cutoff = slot - timedelta(days=30)
    key = {"sensor_objid": 1, "sample_time": slot}

    K._write_rows([dict(key, in_kbit=100.0, out_kbit=50.0)], cutoff)
    # 同刻度的全空行不能覆盖既有好值
    K._write_rows([dict(key, in_kbit=None, out_kbit=None)], cutoff)
    with Session() as db:
        row = db.get(PrtgKeylinkPoint, (1, slot))
        assert (row.in_kbit, row.out_kbit) == (100.0, 50.0)

    # 按通道更新：有值的一侧换新值，空值一侧保留旧值
    K._write_rows([dict(key, in_kbit=120.0, out_kbit=None)], cutoff)
    with Session() as db:
        row = db.get(PrtgKeylinkPoint, (1, slot))
        assert (row.in_kbit, row.out_kbit) == (120.0, 50.0)

    # 新时刻仍允许写入空行如实记录缺值；后续拿到好值可以补上
    next_slot = slot + timedelta(minutes=5)
    next_key = {"sensor_objid": 1, "sample_time": next_slot}
    K._write_rows([dict(next_key, in_kbit=None, out_kbit=None)], cutoff)
    K._write_rows([dict(next_key, in_kbit=1.0, out_kbit=2.0)], cutoff)
    with Session() as db:
        row = db.get(PrtgKeylinkPoint, (1, next_slot))
        assert (row.in_kbit, row.out_kbit) == (1.0, 2.0)
