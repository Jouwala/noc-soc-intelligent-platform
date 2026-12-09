# -*- coding: utf-8 -*-
"""tt-ume-suggestion 的告警域归属判定（2026-12-09 新增）。

只测纯函数 `_ume_owner`：它决定「这条告警该去哪台网管」，判错会让页面拿
IPRAN 告警去 RAN UME 空转，并给出误导性的「站点名不一致」结论。
真实样本取自 TT202612090054（Fiber Break，iPRAN 域）。
"""
from backend.routers.eflow_qa import _ume_owner


def test_ran_alarmkey():
    assert _ume_owner("zte-ume-ran---1728048566247@1639656429564") == "ran"


def test_ipran_alarmkey_from_tt_202612090054():
    key = "zte-r22-iprand6e6196e-4b9b-4cc2-961a-b7f0ecbd2c9f,7925,4758"
    assert _ume_owner(key) == "ipran"


def test_mw_alarmkey():
    assert _ume_owner("zte-r22-mw-0001") == "mw"


def test_unknown_and_empty():
    # eFlow 自有的 zte.ran.nodeb 告警键不属于任何 UME 前缀，保持旧行为（按 RAN 试）
    assert _ume_owner("") == ""
    assert _ume_owner("zte.ran.nodeb@9990@3666") == ""
