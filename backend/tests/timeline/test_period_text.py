"""Passive reading labels must preserve meaningful records without displaying addresses."""

import pytest

from magi.timeline.period_text import moment_title, preview_text


@pytest.mark.parametrize(
    "label",
    [
        "主页 / X",
        "River Walks (@river_walks) / X",
        "旅の記録（@day.by.day）",
        "Private travel arrangements - work@example.org - Webmail",
        "收件箱 (42) - private@example.com",
        "Inbox (12) - user@example.org - Mail",
        "请稍候…",
        "Just a moment...",
        "安全验证 - Portal",
        "https://example.org/go?x=a",
        "www.example.org/go",
        "example.org/path",
        "chrome 浏览 · 新标签页",
        "Settings | Browser",
    ],
)
def test_omit_navigation_only_web_titles(label):
    assert not moment_title(label, "chrome_history", "Unrelated page content")


def test_keep_authored_content_and_strip_inline_contacts_before_clipping():
    assert moment_title("你写下的", "manual_entry", "  晚上\n去了鸭川。") == "晚上 去了鸭川。"
    assert (
        moment_title("A post by (@river): Kyoto walk", "chrome_history")
        == "A post by (@river): Kyoto walk"
    )
    assert moment_title("Home", "netease_music") == "Home"
    assert moment_title("Home recording techniques", "edge_history") == "Home recording techniques"
    assert moment_title("Homepage design", "firefox_history") == "Homepage design"
    assert (
        preview_text("Ask first.last+work@example.net about https://example.org/a?k=b")
        == "Ask … about …"
    )
    assert "private" not in preview_text("An idea https://example.org/" + "private" * 100)
    assert preview_text("Keep this text", 8) == "Keep th…"
