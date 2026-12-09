# -*- coding: utf-8 -*-
"""TT → UME 的位置候选匹配（2026-12-09 新增）。

回归两件事：
1. `_ume_lookup_light` 失败必须返回 None —— 之前返回 `ok=false` 的 dict 会让
   调用方 `if ume:` 判真，把失败当成"有主建议"，按码建议/同码历史兜底永不触发；
2. 位置候选顺序 站点名 → 站点ID → 网元名，站点 ID 还要求作为独立数字出现。
"""
from backend.routers.eflow_qa import _id_token_in, _ume_lookup_light
from backend.services.ran_ume import ran_ume_alarm_service as ume

RAISED = 1796834443000


class _FakeSvc:
    """只实现 _ume_lookup_light 用到的两个方法，记录调用顺序。"""

    def __init__(self, hits=None, positions=None):
        self.hits = set(hits or [])
        self.positions = positions or {}
        self.calls = []

    def lookup_alarm(self, aid, **kw):
        self.calls.append(("aid", str(aid)))
        return {"ok": False, "error": "miss"}

    def find_alarm_by_event(self, pos, raised_ms, **kw):
        self.calls.append(("pos", str(pos), kw.get("pick")))
        if str(pos) in self.hits:
            return {"ok": True, "site_cell": {"position": self.positions.get(str(pos), "")}}
        return {"ok": False, "error": "miss"}


def test_site_id_candidate_succeeds_after_site_name_miss():
    svc = _FakeSvc(
        hits={"4792"},
        positions={"4792": "ENBCUCPFunction=618-07_4792"},
    )
    res = _ume_lookup_light(svc, "1796834544567", "Chase Town 2", RAISED,
                            site_id="4792", ne_name="618-07")
    assert res is not None and res["ok"] is True
    assert res["strategy"] == "site_time"
    assert res["matched_by"] == "4792"
    # 顺序：先 AID，再站点名，最后站点 ID
    assert [c[:2] for c in svc.calls] == [
        ("aid", "1796834544567"),
        ("pos", "Chase Town 2"),
        ("pos", "4792"),
    ]
    assert all(c[2] == "closest" for c in svc.calls if c[0] == "pos")


def test_all_candidates_miss_returns_none():
    svc = _FakeSvc()
    assert _ume_lookup_light(svc, "1", "Chase Town 2", RAISED,
                             site_id="4792", ne_name="NE") is None


def test_site_id_substring_is_rejected():
    """4792 命中 14792 这种子串匹配必须弃用，否则会拿别的站点的告警当建议。"""
    svc = _FakeSvc(
        hits={"4792"},
        positions={"4792": "ENBCUCPFunction=618-07_14792"},
    )
    assert _ume_lookup_light(svc, "", "Chase Town 2", RAISED, site_id="4792") is None


def test_id_token_in():
    assert _id_token_in("ENBCUCPFunction=618-07_4792", "4792")
    assert _id_token_in("... ,SctpAssociation=4792", "4792")
    assert not _id_token_in("ENBCUCPFunction=618-07_14792", "4792")
    assert not _id_token_in("ENBCUCPFunction=618-07_47921", "4792")
    assert not _id_token_in("", "4792")


def test_find_alarm_by_event_closest(monkeypatch):
    """pick=closest 取离告警时刻最近的一条，而不是窗口内最早的一条。"""
    rows = [
        {"alarmraisedtime": RAISED - 60000, "alarmcode": "1", "codename": "early"},
        {"alarmraisedtime": RAISED + 5000, "alarmcode": "2", "codename": "near"},
    ]
    monkeypatch.setattr(ume, "_hist_raw_by_site_time", lambda *a, **k: (rows, None))
    monkeypatch.setattr(ume, "fetch_suggestions", lambda *a, **k: (None, None))
    res = ume.find_alarm_by_event("4792", RAISED, pick="closest")
    assert res["ok"] is True
    assert res["alarm"]["alarmcode"] == "2"
