"""Compact labels for passive review surfaces. Never rewrite the original."""

from __future__ import annotations

import re

from .passive import WEB_SOURCES, sensitive_label
from .presentation_text import display_text, readable_label

_WEB = WEB_SOURCES
# Replace complete contact/link tokens before truncation, including URL query strings.
_CONTACT = re.compile(r"[\w.+%'-]+@[\w.-]+", re.I)
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>，。！？、]+", re.I)
_BARE_ADDRESS = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?:[/?#]\S*)?", re.I)
# A bare profile heading with a handle does not identify a specific post.
_PROFILE = re.compile(r"[^\n]{0,90}[（(]@[\w.-]+[）)](?:\s*[/|｜·–—-]\s*[\w. ]+)?")
# Only exact browser UI labels, optionally followed by a service name, qualify.
# A document discussing one of these terms remains eligible.
_NAVIGATION = re.compile(
    r"^(?:[（(]\d+\+?[）)]\s*)?"
    r"(?:home(?:page)?|new tab|dashboard|sign[ -]?in|log[ -]?in|redirect(?:ing)?|"
    r"loading|just a moment|verify (?:you are|you're) human|security check|"
    r"inbox|mailbox|bookmarks|downloads|history|settings|"
    r"首页|主页|新标签页|工作台|登录|登入|正在跳转|跳转中|加载中|请稍候|"
    r"安全验证|人机验证|身份验证|收件箱|书签|下载内容|历史记录|设置)"
    r"(?:\s*[（(]\d+\+?[）)])?[.。…!！]*"
    r"(?:\s*[/|｜·–—-]\s*[^\n]+)?$",
    re.I,
)


def preview_text(value: str, limit: int = 120) -> str:
    """Keep readable context while omitting contact addresses and link destinations."""
    text = _CONTACT.sub("…", _LINK.sub("…", " ".join(value.split())))
    if not any(c.isalnum() for c in text) or _BARE_ADDRESS.fullmatch(text):
        return ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def moment_title(title: str, source: str, summary: str = "") -> str:
    """Prefer authored notes and suppress generic browser destinations in recommendations."""
    if (source in _WEB or source.endswith("_history")) and sensitive_label(title + " " + summary):
        return ""
    if source == "manual_entry":
        return preview_text(summary or title)
    label = readable_label(display_text(title, source))
    if not label:
        label = readable_label(display_text(summary, source))
    # A mailbox subject is private even after the account address is removed.
    if source in _WEB and (_CONTACT.search(label) or _PROFILE.fullmatch(label)):
        return ""
    label = preview_text(label)
    if source in _WEB and _NAVIGATION.fullmatch(label):
        return ""
    return label
