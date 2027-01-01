# -*- coding: utf-8 -*-
"""International Traffic by Trunk 的 by KPI 视图守卫。

页面保留 by MO，并新增 by KPI；邮件改为 by KPI（每个 MO Location 一张图、
每条线一个指标）。这里锁住页面结构和邮件出图口径，全程不联网、不发信。
"""
from pathlib import Path

import pandas as pd

from backend.services import international_traffic_chart_service as svc
from backend.services.international_traffic_service import METRICS

ROOT = Path(__file__).resolve().parent.parent


def _df() -> pd.DataFrame:
    rows = []
    for ti, ts in enumerate(pd.date_range("2026-12-30 00:00", periods=2, freq="h")):
        for mo, base in (("102(GTI_SBC_SIP)", 100), ("155(OCI_KM4)", 200)):
            row = {"Start Time": ts, "MO Location": mo}
            row.update({m: base + i * 10 + ti for i, m in enumerate(METRICS)})
            rows.append(row)
    return pd.DataFrame(rows)[["Start Time", "MO Location", *METRICS]]


def _payload(df: pd.DataFrame) -> dict:
    rows = []
    for _, r in df.iterrows():
        rows.append([
            r["Start Time"].strftime("%Y-%m-%d %H:%M:%S"),
            r["MO Location"],
            *[float(r[m]) for m in METRICS],
        ])
    return {
        "rows": rows,
        "meta": {
            "start": "2026-12-30",
            "end": "2026-12-30",
            "row_count": len(rows),
            "mo_count": df["MO Location"].nunique(),
        },
    }


def test_page_keeps_by_mo_and_adds_by_kpi_tab():
    src = (ROOT / "frontend/src/pages/InternationalTrafficByTrunk.tsx").read_text(
        encoding="utf-8", errors="replace")
    assert "intlTraffic.tab.byMo" in src and "intlTraffic.tab.byKpi" in src
    assert "function buildOption(" in src, "by MO 的按指标出图不能被删掉"
    assert "function buildKpiOption(" in src, "by KPI 的按 MO 出图缺失"
    assert "function MoCard(" in src


def test_views_use_shared_continuous_hourly_axis():
    """两套视图都必须用连续小时轴；整小时全网无数据也不能压缩缺失小时。"""
    src = (ROOT / "frontend/src/pages/InternationalTrafficByTrunk.tsx").read_text(
        encoding="utf-8", errors="replace")
    assert "function buildHourlyCats(" in src
    assert "t += 3600_000" in src
    for fn in ("buildOption", "buildKpiOption"):
        block = src[src.index(f"function {fn}("):]
        block = block[:block.index("\n}", 0) + 2] if "\n}" in block else block
        assert "buildHourlyCats(resp)" in block


def test_page_does_not_connect_across_missing_hours():
    """缺失小时必须留下断口，不能 connectNulls 强行把两段线连起来。"""
    src = (ROOT / "frontend/src/pages/InternationalTrafficByTrunk.tsx").read_text(
        encoding="utf-8", errors="replace")
    assert src.count("connectNulls: false") >= 2, "by MO 与 by KPI 都不得跨缺口连线"
    assert "connectNulls: true" not in src


def test_page_has_mo_and_metric_filters():
    """日期筛选右侧必须有 MO 与指标两个多选过滤器，并真正传给两套出图逻辑。"""
    src = (ROOT / "frontend/src/pages/InternationalTrafficByTrunk.tsx").read_text(
        encoding="utf-8", errors="replace")
    assert src.count('mode="multiple"') >= 2
    assert "intlTraffic.filter.moAll" in src and "intlTraffic.filter.metricAll" in src
    assert "setSelectedMos" in src and "setSelectedMetrics" in src
    assert "const names = allNames.filter(mo => !selectedMos || selectedMos.has(mo))" in src
    assert ".filter(({ metric }) => !selectedMetrics || selectedMetrics.has(metric))" in src


def test_email_keeps_gaps_blank():
    """邮件按 MO 出图时必须以全量时刻重建索引，缺失小时不连线也不填充。"""
    src = (ROOT / "backend/services/international_traffic_chart_service.py").read_text(
        encoding="utf-8", errors="replace")
    assert "reindex(all_times)" in src
    assert "where=mask" in src
    assert 'pd.date_range(df["Start Time"].min(), df["Start Time"].max(), freq="h")' in src


def test_plot_mo_writes_area_chart(tmp_path):
    df = _df()
    p = svc._plot_mo(df, "102(GTI_SBC_SIP)", tmp_path / "mo.png")
    assert p is not None and Path(p).is_file()
    assert Path(p).stat().st_size > 1000


def test_email_builds_one_chart_per_mo_without_sending(monkeypatch, tmp_path):
    df = _df()
    sent = {}
    monkeypatch.setattr(svc, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(svc, "fetch_traffic", lambda days=7: _payload(df))
    monkeypatch.setattr(svc, "cleanup_old_run_dirs", lambda *a, **k: None)

    from backend.services.email import email_recipient_store as store
    monkeypatch.setattr(store, "get_email_recipients",
                        lambda key, to=None, cc=None: ("a@example.com;b@example.com",
                                                       "c@example.com"))

    def fake_send(to, cc, subject, body, images, data_dir):
        sent.update(to=to, cc=cc, subject=subject, body=body, images=images)
        return {"success": True}

    monkeypatch.setattr(svc, "_send_email", fake_send)

    out = svc.run_international_traffic_email()
    assert out["success"] is True
    assert out["charts_generated"] == 2, "每个 MO Location 只应生成一张图"
    assert len(sent["images"]) == 2
    assert all(Path(p).is_file() for p in sent["images"])
    assert "by KPI" in sent["body"]
    assert "one chart per MO Location" in sent["body"]
    assert "<th>Metric</th>" in sent["body"]
