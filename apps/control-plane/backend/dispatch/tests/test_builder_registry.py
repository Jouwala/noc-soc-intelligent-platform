"""分派白名单：注册表解析 + 真实文件回归。

`docs/workspace/agent-registry.md` 是白名单的唯一真相源；本测试同时验证
解析规则（Worker / 未退役）与真实文件（Muse 1、3、4、5 在；Muse 2 专职审核不在；
已退役的 Grok Bot 不在）。注册表改格式时这里会先红，避免分派静默变成“谁都不派”。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dispatch.builder_registry import (
    BuilderRegistryError,
    label_for,
    load_builders,
    parse_builders,
)

SAMPLE = """\
| Agent | 角色 | 运行环境 | GitHub 身份 | 状态 | 过渡方案 |
| --- | --- | --- | --- | --- | --- |
| Muse 1 | Coding Worker（可写代码）兼 Orchestrator | 独立 VM | x | 已注册 | — |
| Muse 2 | 独立审核者（Reviewer）：不写代码 | 独立 VM | x | 已注册 | reviewer-muse-2 |
| Muse 9 | 只读审查者（Reviewer） | 待确认 | x | 已注册（2026-11-16） | — |
| lead | 本机 Coding Agent：角色不含 `Worker`，不进自动分派白名单 | 本机 | x | 已注册 | — |
| Grok Bot | QA Worker | — | x | **已退役（2026-11-14）** | — |
"""


def test_parse_skips_reviewer_and_retired() -> None:
    assert parse_builders(SAMPLE) == ("agent:muse-1",)


def test_label_for_normalizes_names() -> None:
    assert label_for("Muse 4") == "agent:muse-4"
    assert label_for("  Grok Bot ") == "agent:grok-bot"


def test_live_registry_contains_all_active_workers() -> None:
    builders = load_builders()
    assert "agent:muse-1" in builders  # 2026-12-28：Muse 1 可写代码，进入白名单
    assert "agent:muse-3" in builders
    assert "agent:muse-4" in builders
    assert "agent:muse-5" in builders
    assert "agent:muse-2" not in builders  # Muse 2 专职独立审核，不再写代码
    assert "agent:lead" not in builders  # lead 角色说明里的反引号示例 Worker 不算 Worker
    assert "agent:grok-bot" not in builders  # 已退役


def test_registry_without_workers_fails_loudly(monkeypatch) -> None:
    """表格里没有任何 Worker（格式漂移）时必须显式失败，不能静默返回空名单。"""
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None: (
            "| Agent | 角色 | 运行环境 | GitHub 身份 | 状态 | 过渡方案 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| Muse 1 | 总指挥 | VM | x | 已注册 | — |\n"
        ),
    )
    with pytest.raises(BuilderRegistryError):
        load_builders(Path("agent-registry.md"))


def test_missing_registry_fails_loudly(monkeypatch) -> None:
    def _raise(self, encoding=None):
        raise FileNotFoundError("agent-registry.md")

    monkeypatch.setattr(Path, "read_text", _raise)
    with pytest.raises(BuilderRegistryError):
        load_builders(Path("agent-registry.md"))
