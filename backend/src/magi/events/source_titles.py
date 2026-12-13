"""Display labels for source observations shown alongside their provider."""

import re

_BROWSER_PREFIX = re.compile(r"^Chrome (?:Browsing|浏览)(?:\s*[·:：]\s*|\s+)", re.I)


def compact_source_title(title: str, source: str) -> str:
    """Remove a known provider prefix only if the original has a non-empty label."""
    if source == "netease_music" and title.startswith("网易云音乐 听歌 "):
        return title.removeprefix("网易云音乐 听歌 ").removeprefix("· ").strip() or title
    if source == "chrome_history" and _BROWSER_PREFIX.match(title):
        return _BROWSER_PREFIX.sub("", title).strip() or title
    return title
