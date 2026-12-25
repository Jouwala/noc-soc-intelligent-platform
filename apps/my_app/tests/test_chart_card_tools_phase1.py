from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend" / "src"
TOPOLOGY = ROOT / "frontend" / "public" / "mw_ume_topology.html"
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "param", "source", "track", "wbr"}


class _CardToolsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.buttons = {}

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "button" and attr.get("data-chart-action"):
            card = next((item.get("id") for item in reversed(self.stack)
                         if item.get("id") in {"trend-card", "dist-card"}), None)
            in_tools = any("chart-tools" in (item.get("class") or "").split()
                           for item in self.stack)
            self.buttons.setdefault(card, []).append(
                {"action": attr.get("data-chart-action"), "attrs": attr,
                 "classes": classes, "in_tools": in_tools})
        if tag not in VOID_TAGS:
            self.stack.append(attr)

    def handle_endtag(self, tag):
        if tag not in VOID_TAGS and self.stack:
            self.stack.pop()


def test_mw_topology_bottom_cards_have_chart_tools():
    parser = _CardToolsParser()
    parser.feed(TOPOLOGY.read_text(encoding="utf-8"))
    assert set(parser.buttons) == {"trend-card", "dist-card"}
    for card_id, chart_id in (("trend-card", "trend"), ("dist-card", "dist")):
        buttons = parser.buttons[card_id]
        assert [button["action"] for button in buttons] == ["max", "copy"]
        assert all(button["in_tools"] for button in buttons)
        assert all("chart-tool-btn" in button["classes"] for button in buttons)
        assert all(button["attrs"].get("type") == "button" for button in buttons)
        assert all(button["attrs"].get("aria-label") and button["attrs"].get("title")
                   for button in buttons)
        assert buttons[0]["attrs"].get("aria-controls") == chart_id
        assert buttons[0]["attrs"].get("aria-pressed") == "false"

    text = TOPOLOGY.read_text(encoding="utf-8")
    for fragment in (
        ".chart-card.max{position:fixed",
        ".chart-card.max .chart{flex:1; height:auto !important; min-height:0}",
        "async function copyChartImage(key)",
        "new ClipboardItem({ 'image/png': blob })",
        "if(ev.key === 'Escape'){ restoreChartMax(); closeDrawer(); closeKpiModal(); }",
        "document.querySelectorAll('.chart-card [data-chart-action]')",
        "'chart.copy':'复制图表图片'",
        "'chart.copy':'Copy chart image'",
        "'chart.copyFail':'复制失败，请重试'",
        "'chart.copyFail':'Copy failed. Please try again.'",
    ):
        assert fragment in text, fragment


def test_react_chart_card_uses_native_dialog_and_clipboard_png_helper():
    card = (FRONT / "components" / "cards" / "ChartCard.tsx").read_text(encoding="utf-8")
    for fragment in (
        "createPortal(",
        "dialog.showModal()",
        "aria-pressed={maximized}",
        "role=\"status\"",
        "aria-live=\"polite\"",
        "copyChartImageToClipboard(chart, exportBackground || palette.panel)",
        "data-chart-max-dialog",
        "(getChartRef.current?.() ?? chartsRef.current[0]?.())?.resize?.()",
        "maxButtonRef.current?.focus()",
        "event.target === event.currentTarget",
    ):
        assert fragment in card, fragment
    assert "export { default as ChartCard } from './ChartCard'" in (
        FRONT / "components" / "cards" / "index.ts").read_text(encoding="utf-8")


def test_native_board_routes_all_axis_charts_through_chart_card():
    page = (FRONT / "pages" / "NativeBoard.tsx").read_text(encoding="utf-8")
    assert "import { ChartCard } from '../components/cards'" in page
    assert "import ReactECharts, { type EChartsReactCoreInstance } from '../components/ECharts'" in page
    assert "const chartRef = useRef<EChartsReactCoreInstance | null>(null)" in page
    assert "<ChartCard" in page and "chartLabel={w.title}" in page
    assert "getChart={() => chartRef.current?.getEchartsInstance() ?? null}" in page
    assert "<ReactECharts\n            ref={chartRef}" in page
    chart_start = page.index("<ChartCard")
    chart_end = page.index("</ChartCard>", chart_start)
    chart_branch = page[chart_start:chart_end]
    assert "ref={chartRef}" in chart_branch and "getChart=" in chart_branch


def test_react_helpers_theme_and_bilingual_copy_exist():
    helper = (FRONT / "utils" / "chartImage.ts").read_text(encoding="utf-8")
    for fragment in (
        "export function chartExportPixelRatio(width: number): number",
        "export function chartDataUrlToPngBlob(dataUrl: string): Blob",
        "export async function copyChartImageToClipboard(",
        "new ClipboardItem({ 'image/png': png })",
        "Math.max(2, Math.min(4, Math.ceil(1200 / safeWidth)))",
    ):
        assert fragment in helper, fragment
    theme = (FRONT / "theme.ts").read_text(encoding="utf-8")
    assert "panel: '#08122c'" in theme
    assert "panel: '#ffffff'" in theme
    explain = (FRONT / "components" / "MetricExplain.tsx").read_text(encoding="utf-8")
    assert "closest<HTMLElement>('[data-chart-max-dialog]')" in explain
    i18n = (FRONT / "i18n.tsx").read_text(encoding="utf-8")
    for literal in (
        "'chartTools.maximizeLabel': '最大化 {{title}}'",
        "'chartTools.maximizeLabel': 'Maximize {{title}}'",
        "'chartTools.copyLabel': '复制图表图片：{{title}}'",
        "'chartTools.copyLabel': 'Copy chart image: {{title}}'",
        "'chartTools.copyFail': '复制失败，请重试'",
        "'chartTools.copyFail': 'Copy failed. Please try again.'",
    ):
        assert literal in i18n, literal
