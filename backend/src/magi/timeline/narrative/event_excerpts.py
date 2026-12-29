"""Pack L1 event content into concise excerpts for the diary LLM prompt.

The diary LLM previously only saw episode-level metadata (label, topic keys,
entity ids). That made it write generic prose because it had no idea what the
user *actually* did inside each episode. This module produces a small list of
specific content snippets per episode — page titles browsed, messages sent,
window titles — that the prompt builder injects under each episode block.

Design:
  - Pure functions, no I/O. Caller (orchestrator) does the L1 fetch.
  - Pick by content length (longer == usually more informative than "Chrome
    (browsing)" boilerplate), then dedupe by a 40-char prefix to kill the
    "same tab visited 9 times" noise.
  - Final list is re-sorted chronologically so the LLM reads events in the
    order they happened — easier to write coherent narrative.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


DEFAULT_MAX_EXCERPTS = 5
DEFAULT_MAX_CHARS = 80
DEDUP_PREFIX_LEN = 40


@dataclass(frozen=True, slots=True)
class Excerpt:
    event_id: str
    timestamp: float
    text: str


def select_excerpts(
    l1_events: Iterable[dict[str, Any]],
    *,
    max_excerpts: int = DEFAULT_MAX_EXCERPTS,
    max_chars_per_excerpt: int = DEFAULT_MAX_CHARS,
) -> list[Excerpt]:
    """Keep the source identity of each representative snippet through ranking and deduplication.

    Args:
        l1_events: Eligible members of one episode, in stable chronological order.
        max_excerpts: Upper bound on returned excerpts. Default 5.
        max_chars_per_excerpt: Truncate any single excerpt longer than this.
            A trailing ``…`` is appended on truncation. Default 80 chars.

    Returns:
        List of cleaned excerpts, chronologically ordered (oldest
        first). Empty list when there are no events with usable content.
    """
    # Step 1: keep events with non-empty content, normalize. Manual-entry
    # events get a "用户原话：" prefix so the LLM treats them as the
    # highest-signal evidence in the bundle — they ARE the user's words.
    candidates: list[tuple[float, str, bool, str]] = []
    for event in l1_events:
        raw = event.get("content")
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text:
            continue
        try:
            ts = float(event.get("timestamp") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        is_manual = str(event.get("source") or "") == "manual_entry"
        candidates.append((ts, text, is_manual, event["event_id"]))

    if not candidates:
        return []

    # Step 2: sort. Manual entries first (regardless of length), then by
    # length desc within each group so the most-informative survives dedup.
    candidates.sort(key=lambda item: (not item[2], -len(item[1])))

    # Step 3: dedupe by lowercased 40-char prefix.
    seen_prefixes: set[str] = set()
    kept: list[Excerpt] = []
    for ts, text, is_manual, event_id in candidates:
        prefix = text[:DEDUP_PREFIX_LEN].lower().strip()
        if prefix in seen_prefixes:
            continue
        seen_prefixes.add(prefix)
        body = _truncate(text, max_chars_per_excerpt)
        kept.append(Excerpt(event_id, ts, f"用户原话：{body}" if is_manual else body))
        if len(kept) >= max_excerpts:
            break

    # Step 4: re-sort chronologically; LLM reads events in user-experienced order.
    return sorted(kept, key=lambda item: item.timestamp)


def _truncate(text: str, max_chars: int) -> str:
    """Truncate to ``max_chars`` characters, appending ``…`` if cut.

    Counts characters, not bytes — works for CJK without surprises.
    """
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"
