# -*- coding: utf-8 -*-
"""Key Link 页签：地图解析、kbit/s 换算、纵轴，全程不连 PRTG。"""
import threading
import time
from datetime import datetime, timedelta

from backend.services.prtg.client import PrtgConfig
from backend.services.prtg.key_link import (
    HISTORIC_AVG_SECONDS,
    SWING_SUSTAINED_STEPS,
    assemble_key_link,
    fetch_key_link,
    inbound_swing_flags,
    kbit_s_from_channel,
    parse_map_graphs,
    parse_sensor_labels,
    parse_chart_title,
    points_from_historic,
    series_stats,
    swing_summary,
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
    # 只有一个点，没有「上一个粒度」可比
    assert payload["swing"]["sustained_count"] == 0
    assert payload["swing"]["uncompared"] == 1
    assert payload["swing"]["threshold_pct"] == 20


def _minute_points(values):
    """从 13:00 起每 60 秒一个 Traffic In。"""
    points = []
    for index, value in enumerate(values):
        minute = index
        points.append({
            "t": f"2026-12-01T13:{minute:02d}:00Z",
            "in_kbit_s": value,
            "out_kbit_s": 1,
        })
    return points


def test_swing_needs_three_consecutive_steps_over_20_percent():
    # 100 → 130 → 170 → 230：三步都超过 20%，算持续
    hot = inbound_swing_flags(_minute_points([100, 130, 170, 230]))
    assert hot["sustained"] is True
    assert hot["latest"] is True
    # 正好 20%（100 → 120）不算「超过」；121 才算
    exact = inbound_swing_flags(_minute_points([100, 120]))
    assert exact["comparable"] is True
    assert exact["latest"] is False
    assert inbound_swing_flags(_minute_points([100, 121]))["latest"] is True
    # 只有最后一步超过 20%：最新一跳计入，持续不计入
    spike = inbound_swing_flags(_minute_points([100, 100, 100, 130]))
    assert spike["latest"] is True
    assert spike["sustained"] is False
    # 上一点为 0：这一步不是比值，连续被打断
    zero = inbound_swing_flags(_minute_points([0, 100, 140, 200]))
    assert zero["comparable"] is True
    assert zero["sustained"] is False
    assert SWING_SUSTAINED_STEPS == 3
    assert HISTORIC_AVG_SECONDS == 60


def test_swing_breaks_when_the_previous_bucket_is_missing():
    points = _minute_points([100, 140, 200, 280])
    # 最后一格跳到 13:05，距上一格 3 分钟，不能当成「上一个 1 分钟」
    points[-1]["t"] = "2026-12-01T13:05:00Z"
    flags = inbound_swing_flags(points)
    assert flags["comparable"] is False
    assert flags["latest"] is False
    assert flags["sustained"] is False


def _five_minute_points(values):
    """从 13:00 起每 300 秒一个 Traffic In（24 小时图 / 2 天归档的粒度）。"""
    points = []
    for index, value in enumerate(values):
        points.append({
            "t": f"2026-12-01T13:{index * 5:02d}:00Z",
            "in_kbit_s": value,
            "out_kbit_s": 1,
        })
    return points


def test_swing_uses_the_graph_own_grain_for_long_windows():
    # 24 小时图是 5 分钟平均：不能拿 60 秒的 1.5 倍阈值去判，否则全部不可比较
    long_labels = {
        1: {"name": "AAA eth12", "group_name": None, "device_name": None, "window_hours": 24},
    }
    payload = assemble_key_link(
        [{"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0}],
        {1: _five_minute_points([100, 130, 170, 230])},
        long_labels,
        names_checked=True,
        generated_at=datetime(2026, 12, 1, 15, 0, 0),
    )
    assert payload["graphs"][0]["window_hours"] == 24
    assert payload["swing"]["grain_seconds"] == 300
    assert payload["swing"]["sustained_count"] == 1
    assert payload["swing"]["uncompared"] == 0


def test_swing_summary_marks_mixed_grain_as_none():
    hourly = inbound_swing_flags(_minute_points([100, 130, 170, 230]))
    long_window = inbound_swing_flags(
        _five_minute_points([100, 130, 170, 230]), grain_seconds=300,
    )
    assert hourly["grain_seconds"] == 60
    assert long_window["grain_seconds"] == 300
    assert swing_summary([hourly, long_window])["grain_seconds"] is None
    assert swing_summary([long_window])["grain_seconds"] == 300


def test_assemble_counts_links_and_sustained_swings():
    graphs = [
        {"sensor_id": 1, "graph_id": 0, "top": 0, "left": 0},
        {"sensor_id": 2, "graph_id": 0, "top": 10, "left": 0},
    ]
    calm = _minute_points([100, 101, 102, 103])
    hot = _minute_points([100, 130, 170, 230])
    payload = assemble_key_link(
        graphs,
        {1: calm, 2: hot},
        {
            1: {"name": "A", "group_name": None, "device_name": None},
            2: {"name": "B", "group_name": None, "device_name": None},
        },
        names_checked=True,
        generated_at=datetime(2026, 12, 1, 15, 0, 0),
    )
    assert payload["count"] == 2
    assert payload["swing"]["sustained_count"] == 1
    assert payload["swing"]["latest_count"] == 1
    assert payload["swing"]["uncompared"] == 0
    assert payload["swing"]["latest_at"] == "2026-12-01T13:03:00Z"
    assert payload["swing"]["series"] == "in"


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

    def fake_build():
        with lock:
            calls.append(1)
        time.sleep(0.2)
        return {"generated_at": "test", "graphs": [], "count": 0, "swing": {}}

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


def test_two_day_overlay_uses_saved_points_without_inventing_zeros():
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
    assert payload["window"] == "2d"
    assert payload["filling"] is False
    assert payload["graphs"][0]["points"][0]["in_kbit_s"] == 1_700_000
    assert payload["graphs"][0]["window_hours"] == 48
    assert payload["graphs"][0]["name"] == "TOTAL TRAFFIC ON AAA eth12"


def test_two_day_coverage_uses_the_shortest_sensor():
    """覆盖度必须按每条链路算：一条写满 48h 不能掩盖另一条只写了 6h。"""
    from backend.services.prtg.key_link_store import _covered_hours

    now = datetime(2026, 12, 2, 12, 0, 0)
    rows = [
        (1, datetime(2026, 11, 30, 12, 0, 0), 1.0, 1.0),
        (1, datetime(2026, 12, 2, 11, 55, 0), 1.0, 1.0),
        (2, datetime(2026, 12, 2, 6, 0, 0), 1.0, 1.0),
        (2, datetime(2026, 12, 2, 11, 58, 0), 1.0, 1.0),
    ]
    assert _covered_hours(rows, now, [1]) == 48.0
    assert _covered_hours(rows, now, [1, 2]) == 6.0
    # 目标里混进一条没有数据的链路 → 整体视为未覆盖
    assert _covered_hours(rows, now, [1, 2, 3]) == 0.0
    assert _covered_hours([], now, [1]) == 0.0
    # 结构拿不到（没有目标）时不能算成已覆盖
    assert _covered_hours(rows, now, []) == 0.0
    # 只有旧样本（上游已停更）不算覆盖：否则页面会一直显示停更前的数据
    stale = [(1, datetime(2026, 11, 30, 12, 0, 0), 1.0, 1.0)]
    assert _covered_hours(stale, now, [1]) == 0.0


def test_two_day_filling_only_while_a_fill_is_actually_running(monkeypatch):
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
    monkeypatch.setattr(K, "schedule_refresh", lambda _ids: False)
    assert K.load_two_day()["filling"] is False
    # 已有填充在跑
    monkeypatch.setattr(K, "fill_running", lambda: True)
    assert K.load_two_day()["filling"] is True
    # 本轮刚起填充、线程还没登记
    monkeypatch.setattr(K, "fill_running", lambda: False)
    monkeypatch.setattr(K, "schedule_refresh", lambda _ids: True)
    assert K.load_two_day()["filling"] is True
    # 结构拿不到（sensor_ids 为空）不能报 filling
    monkeypatch.setattr(K, "_cached_structure", lambda: K.empty_structure())
    assert K.load_two_day()["filling"] is False


def test_two_day_retries_a_mid_window_hole_only_once(monkeypatch):
    """窗口内有明显空洞时补一次；同一空洞不再每轮都打 PRTG。"""
    from backend.services.prtg import key_link_store as K

    base = datetime.now().replace(microsecond=0)
    rows = [
        (1, base - timedelta(hours=48), 1.0, 1.0),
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
    calls: list[list[int]] = []

    def fake_schedule(ids):
        calls.append(list(ids))
        return True

    monkeypatch.setattr(K, "schedule_refresh", fake_schedule)
    assert K.load_two_day()["filling"] is True
    assert calls == [[1]]
    # 第二次：空洞已被标记补过，不再触发填充，也不该继续报 filling
    assert K.load_two_day()["filling"] is False
    assert calls == [[1]], "同一空洞不应每轮都打 PRTG"


def test_holes_threshold_is_strictly_below_eighty_percent():
    """576 桶的 80% 是 460.8：460 桶算空洞，461 桶不算。"""
    from backend.services.prtg.key_link_store import _sensor_holes

    base = datetime(2026, 12, 2, 12, 0, 0)

    def rows_with(count: int):
        return [
            (1, base - timedelta(minutes=5 * index), 0.0, 0.0)
            for index in range(count)
        ]

    assert _sensor_holes(rows_with(460), [1]) == {1}
    assert _sensor_holes(rows_with(461), [1]) == set()
