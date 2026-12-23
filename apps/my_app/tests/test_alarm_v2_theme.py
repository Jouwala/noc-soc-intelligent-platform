"""告警 V2 主题适配的静态守卫：页面样式只能消费全站 --wh-* 令牌。

背景：首版 realtimeAlertsV2.css 自建了一套写死的暗色终端色板，切到浅色主题
仍显示黑底黑字系；这里拦住院内再往该页写死十六进制/rgb 色值，也锁定
color-scheme 必须跟随项目 data-theme，而不是系统偏好。
"""
from __future__ import annotations

import re
from pathlib import Path

MY_APP = Path(__file__).resolve().parents[1]
FRONTEND = MY_APP / "frontend"
CSS = FRONTEND / "src" / "pages" / "realtimeAlertsV2.css"
INDEX_CSS = FRONTEND / "src" / "index.css"
INDEX_HTML = FRONTEND / "index.html"


def _css_without_comments() -> str:
    text = CSS.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def test_alarm_v2_css_has_no_hardcoded_colors() -> None:
    css = _css_without_comments()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css), "告警 V2 样式不得写死十六进制颜色"
    assert not re.search(r"\brgba?\s*\(", css), "告警 V2 样式不得写死 rgb/rgba 颜色"
    assert not re.search(r"\bhsla?\s*\(", css), "告警 V2 样式不得写死 hsl/hsla 颜色"


def test_alarm_v2_css_consumes_project_theme_tokens() -> None:
    css = _css_without_comments()
    required = [
        "--wh-glass-card",
        "--wh-glass-panel",
        "--wh-glass-control",
        "--wh-glass-overlay",
        "--wh-glass-control-solid",
        "--wh-glass-overlay-solid",
        "--wh-card-shadow",
        "--wh-card-border",
        "--wh-scrim-solid",
        "--wh-text",
        "--wh-text-muted",
        "--wh-text-dim",
        "--wh-teal",
        "--wh-on-accent",
        "--wh-sev-critical",
        "--wh-sev-major",
        "--wh-sev-warning",
        "--wh-sev-info",
        "--wh-danger",
        "--wh-success-text",
    ]
    missing = [token for token in required if f"var({token})" not in css]
    assert not missing, f"告警 V2 样式缺少主题令牌：{missing}"


def test_alarm_v2_supports_explicit_light_and_dark_schemes() -> None:
    css = _css_without_comments()
    assert "color-scheme: light;" in css
    assert ":root[data-theme='dark'] .alerts-v2" in css
    assert "color-scheme: dark;" in css
    assert "var(--wh-card-accent-line)" in css, "浅色档描边应对齐项目卡片皮肤令牌"


def test_root_color_scheme_tracks_data_theme() -> None:
    index_css = re.sub(r"/\*.*?\*/", "", INDEX_CSS.read_text(encoding="utf-8"), flags=re.S)
    root = re.search(r":root\s*\{(?P<body>[^}]*)\}", index_css, flags=re.S)
    light = re.search(r":root\[data-theme='light'\]\s*\{(?P<body>[^}]*)\}", index_css, flags=re.S)
    assert root and re.search(r"color-scheme:\s*dark\s*;", root.group("body"))
    assert light and re.search(r"color-scheme:\s*light\s*;", light.group("body"))
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '<meta name="color-scheme" content="light dark" />' in html
