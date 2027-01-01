# -*- coding: utf-8 -*-
"""图表统一格式守卫：折线图必须保持与参照实现一致的面积图样式。

2026-12-31 事故：International Traffic by Trunk 的页面与邮件最初做成了普通折线，
而用户明确要求参照 MTN MOU Daily Traffic；参照实现
``backend/services/mou_chart_common.py::plot_series`` 是折线下方 fill_between 的面积图。
本守卫锁住：
  1. 参照实现本身必须是面积图（fill_between + alpha=0.12 + 线宽 1.6）；
  2. International Traffic 邮件图表必须走 fill_between；
  3. International Traffic 页面每条 ECharts line 必须带 areaStyle。

零第三方依赖、纯文本读取，可跨平台运行：
    cd apps/my_app && python tests/test_chart_style_guard.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


def test_reference_plot_series_is_area_chart():
    src = _read("backend/services/mou_chart_common.py")
    assert "fill_between" in src, "参照实现 mou_chart_common.plot_series 丢失了面积填充"
    assert "alpha=0.12" in src, "参照实现面积填充的 alpha 不是 0.12"
    assert "linewidth=1.6" in src, "参照实现折线宽度不是 1.6"


def test_international_traffic_email_is_area_chart():
    src = _read("backend/services/international_traffic_chart_service.py")
    assert "fill_between" in src, "国际中继流量邮件图表缺少面积填充（fill_between）"
    assert "alpha=0.12" in src, "国际中继流量邮件图表面积填充 alpha 不是 0.12"
    assert "linewidth=1.6" in src, "国际中继流量邮件图表折线宽度不是 1.6"


def test_international_traffic_page_is_area_chart():
    src = _read("frontend/src/pages/InternationalTrafficByTrunk.tsx")
    assert "type: 'line'" in src, "页面不再声明 ECharts line series（守卫需同步更新）"
    assert src.count("areaStyle") >= 2, "by MO 与 by KPI 两套折线都必须带 areaStyle（面积图）"


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"[PASS] {name}")
                passed += 1
            except AssertionError as exc:
                print(f"[FAIL] {name}: {exc}")
                failed += 1
    print(f"\nPASS={passed} FAIL={failed}")
    sys.exit(1 if failed else 0)
