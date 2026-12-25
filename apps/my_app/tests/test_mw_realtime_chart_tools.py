from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "frontend" / "public" / "mw_real_time.html"
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "param", "source", "track", "wbr"}


class _CardToolsParser(HTMLParser):
    """收集两张图表卡标题行里的工具按钮，确认按钮落在正确的卡片与最右侧容器中。"""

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


def test_both_chart_cards_have_right_aligned_maximize_and_copy_buttons():
    parser = _CardToolsParser()
    parser.feed(HTML.read_text(encoding="utf-8"))
    assert set(parser.buttons) == {"trend-card", "dist-card"}
    for card_id, chart_id in (("trend-card", "trend"), ("dist-card", "dist")):
        buttons = parser.buttons[card_id]
        assert [button["action"] for button in buttons] == ["max", "copy"]
        assert all(button["in_tools"] for button in buttons)
        for button in buttons:
            attrs = button["attrs"]
            assert attrs.get("type") == "button"
            assert "chart-tool-btn" in button["classes"]
            assert attrs.get("title")
            assert attrs.get("aria-label")
        max_attrs = buttons[0]["attrs"]
        assert max_attrs.get("aria-controls") == chart_id
        assert max_attrs.get("aria-pressed") == "false"


def test_chart_tool_styles_cover_right_alignment_maximized_overlay_and_feedback():
    text = HTML.read_text(encoding="utf-8")
    assert ".chart-card .card-head{display:flex" in text
    assert ".chart-tools{" in text and "margin-left:auto" in text
    assert ".chart-card.max{position:fixed" in text
    assert ".chart-tool-btn:focus-visible" in text
    assert ".chart-tool-feedback.show" in text
    assert ".chart-card.max { inset: .5rem;" in text


def test_chart_tools_copy_png_to_clipboard_and_maximize_restore_are_wired():
    text = HTML.read_text(encoding="utf-8")
    assert "async function copyChartImage(key)" in text
    assert "chart.getDataURL({ type:'png'" in text
    assert "new ClipboardItem({ 'image/png': blob })" in text
    assert "await navigator.clipboard.write([new ClipboardItem" in text
    assert "function toggleChartMax(key)" in text
    assert "function restoreChartMax()" in text
    assert "if(ev.key === 'Escape'){ restoreChartMax();" in text
    assert "document.querySelectorAll('.chart-card [data-chart-action]')" in text
    assert "showChartFeedback(key, 'ok', t('chart.copied'))" in text
    assert "showChartFeedback(key, 'err', t('chart.copyFail'))" in text


def test_chart_tool_copy_feedback_has_both_languages():
    text = HTML.read_text(encoding="utf-8")
    for literal in ("'chart.copy':'复制图表图片'",
                    "'chart.copy':'Copy chart image'",
                    "'chart.copied':'已复制图表图片'",
                    "'chart.copied':'Chart image copied'",
                    "'chart.copyFail':'复制失败，请重试'",
                    "'chart.copyFail':'Copy failed. Please try again.'"):
        assert literal in text
