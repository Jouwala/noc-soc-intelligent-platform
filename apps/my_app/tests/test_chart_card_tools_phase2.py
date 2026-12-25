from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"
PUBLIC = ROOT / "frontend" / "public"

LEGACY_PAGES = (
    "alarm-management.html",
    "cxo_dashboard.html",
    "soc_trend_dashboard.html",
    "vmax_cxo_dashboard.html",
    "vmax_cxo_dashboard_90days.html",
    "vmax_cxo_dashboard_daily.html",
    "warehouse-dashboard.html",
    "ip-trace.html",
)


def test_every_react_chart_file_routes_through_chart_card():
    files = []
    for path in sorted(SRC.rglob("*.tsx")):
        text = path.read_text(encoding="utf-8")
        if "<ReactECharts" not in text:
            continue
        if path.as_posix().endswith("components/cards/ChartCard.tsx"):
            continue  # 文件头用法示例，不是真实挂载
        files.append((path, text))
    assert len(files) >= 46, len(files)
    missing = [str(path.relative_to(SRC)) for path, text in files if "<ChartCard" not in text]
    assert missing == [], missing
    for path, text in files:
        if path.name in {"MsSlaDashboard.tsx", "NurDashboard.tsx"}:
            # 这两个页面的图表由内部子组件返回，调用处再包 ChartCard；文件内必须有 ChartCard。
            assert "<ChartCard" in text


def test_chart_card_context_auto_registers_echarts_instances():
    ctx = (SRC / "components" / "cards" / "chartCardContext.ts").read_text(encoding="utf-8")
    for fragment in ("export const ChartCardContext = createContext<RegisterChart | null>(null)",
                     "export type ChartGetter", "export type RegisterChart"):
        assert fragment in ctx, fragment
    card = (SRC / "components" / "cards" / "ChartCard.tsx").read_text(encoding="utf-8")
    for fragment in (
        "import { ChartCardContext, type ChartGetter, type RegisterChart } from './chartCardContext'",
        "getChart?: ChartGetter",
        "styles?: { body?: CSSProperties }",
        "const chartsRef = useRef<ChartGetter[]>([])",
        "const registerChart = useCallback<RegisterChart>((getter) => {",
        "<ChartCardContext.Provider value={registerChart}>",
        "getChartRef.current?.() ?? chartsRef.current[0]?.() ?? null",
        "const mergedBodyStyle = bodyStyle ?? styles?.body",
    ):
        assert fragment in card, fragment
    echarts = (SRC / "components" / "ECharts.tsx").read_text(encoding="utf-8")
    for fragment in (
        "import { ChartCardContext } from './cards/chartCardContext'",
        "const registerChart = useContext(ChartCardContext)",
        "registerChart(() => coreRef.current?.getEchartsInstance() ?? null)",
        "className={['wh-chart-echarts', className].filter(Boolean).join(' ')}",
    ):
        assert fragment in echarts, fragment
    css = (SRC / "index.css").read_text(encoding="utf-8")
    for fragment in (
        ".wh-chart-card--maximized .ant-card-body :is(div, section):has(.wh-chart-echarts)",
        ".wh-chart-card--maximized .ant-card-body .wh-chart-echarts",
        "margin: auto;",
    ):
        assert fragment in css, fragment


def test_site_availability_keeps_main_table_plain_and_wraps_expand_chart():
    text = (SRC / "pages" / "SiteAvailability.tsx").read_text(encoding="utf-8")
    assert '<Card size="small" styles={{ body: { padding: 0 } }}>' in text
    assert '<ChartCard title={t(\'siteAvail.availSeries\', { v: s.site_name })}>' in text
    assert "<ChartCard size=\"small\" styles={{ body: { padding: 0 } }}>" not in text


def test_all_legacy_chart_pages_load_shared_toolkit_and_wire_their_chart_type():
    for name in LEGACY_PAGES:
        text = (PUBLIC / name).read_text(encoding="utf-8")
        assert '<link rel="stylesheet" href="./legacy-chart-tools.css">' in text, name
        helper_at = text.index('<script src="./legacy-chart-tools.js"></script>')
        assert helper_at < text.rindex("</body>"), name
        assert ("LegacyChartTools.observeECharts" in text or "LegacyChartTools.attach" in text
                or "LCT.attach" in text), name
    for name in ("alarm-management.html", "cxo_dashboard.html", "soc_trend_dashboard.html",
                 "vmax_cxo_dashboard.html", "vmax_cxo_dashboard_90days.html",
                 "vmax_cxo_dashboard_daily.html"):
        assert "LegacyChartTools.observeECharts" in (PUBLIC / name).read_text(encoding="utf-8"), name
    warehouse = (PUBLIC / "warehouse-dashboard.html").read_text(encoding="utf-8")
    assert "getCanvas: function(){ return canvas; }" in warehouse
    assert "Chart.js" in warehouse
    iptrace = (PUBLIC / "ip-trace.html").read_text(encoding="utf-8")
    assert "captureDomToPng" in iptrace and "window.chart.updateLatencyChart = function" in iptrace


def test_legacy_toolkit_has_native_dialog_like_behavior_and_opaque_png():
    js = (PUBLIC / "legacy-chart-tools.js").read_text(encoding="utf-8")
    for fragment in (
        "function attach(opts)",
        "function enhanceECharts(root, opts)",
        "observeECharts: function (opts)",
        "function captureDomToPng(root, opts)",
        "function neutralizeContainingBlock",
        "function isOpaqueColor(color)",
        "new global.ClipboardItem({ 'image/png': dataUrlToBlob(dataUrl) })",
        "new global.MutationObserver(schedule).observe(root, { childList: true, subtree: true })",
        "ev.key === 'Escape' && activeHandle",
        "old.header.contains(old.tools)",
        "lct-tools--overlay",
    ):
        assert fragment in js, fragment
    css = (PUBLIC / "legacy-chart-tools.css").read_text(encoding="utf-8")
    for fragment in (
        ".lct-max {",
        "position: fixed !important;",
        ".lct-max .lct-flex-wrap",
        ".lct-max .lct-chart-target",
        ".lct-chart-shell",
        ".lct-tools--overlay",
        "@media (max-width: 768px)",
        "prefers-reduced-motion",
    ):
        assert fragment in css, fragment
