# -*- coding: utf-8 -*-
"""回归：CN Monthly KPI 的 Data Subscribers 必须读自动表 _UME。

2026-12-07 事故：#25 月度看板的 Data Subscribers 仍读人工导出的
``1month_DATA_SUBSCRIBERS_TEMPLATE_OSS_EMS``，该表停在 2026-10（且 10 月值
只有前几个月的 1/7，明显不完整）；自动表
``1month_DATA_SUBSCRIBERS_TEMPLATE_OSS_UME`` 已到 2026-12/2027-01。
用户 2026-12-07 确认改读自动表；月份标签用 ``Begin Time``（``End Time``
是下月 1 日，会把 12 月标成 2027-01）。
"""
from backend.services.native.native_catalog import DASHBOARDS


def test_cn_monthly_datasub_uses_auto_ume_table():
    board = next(b for b in DASHBOARDS if b["slug"] == "cn_kpi_monthly")
    widget = next(w for w in board["widgets"] if w["id"] == "datasub")
    sql = widget["sql"]
    assert "1month_DATA_SUBSCRIBERS_TEMPLATE_OSS_UME" in sql
    assert "1month_DATA_SUBSCRIBERS_TEMPLATE_OSS_EMS" not in sql
    assert 'substr("Begin Time",1,7)' in sql
