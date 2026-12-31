"""Presentation projection for the memory story feed."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from ....memory.l3.insight_renderer import is_insight_text

INSIGHT_CATEGORIES = [
    "state_change",
    "trend_shift",
    "conflict_resolution",
    "task_reflection",
    "goal_refinement",
    "preference_emergence",
    "risk_escalation",
    "milestone_review",
]
TEMPORAL_CATEGORIES = ["day", "week", "month", "quarter", "year"]

STORY_FEED_GROUPS = {"periodic", "observations", "tasks", "memory_update", "other"}
SUMMARY_STORY_GROUPS = {"periodic", "observations", "tasks", "other"}

_OBSERVATION_CATEGORIES = {
    "trend_shift",
    "preference_emergence",
    "conflict_resolution",
    "risk_escalation",
}
_TASK_CATEGORIES = {"task_reflection", "goal_refinement", "milestone_review"}
_MEMORY_UPDATE_CATEGORIES = {"state_change"}
_FEATURED_PERIODIC_CATEGORIES = {"week", "month", "quarter", "year"}

_STORY_PREVIEW_MAX_CHARS = 180
_MARKDOWN_HEADING_PATTERN = re.compile(r"^\s{0,3}#{1,6}\s+")
_MARKDOWN_LIST_PATTERN = re.compile(r"^\s*(?:[-*+] |\d+[.)]\s+)")
_MARKDOWN_LINK_PATTERN = re.compile(r"!?\[([^\]]+)\]\([^)]*\)")


def empty_story_feed_stats() -> dict[str, int]:
    return {"highlights": 0, "periodic": 0, "observations": 0, "tasks": 0}


def prepare_story_feed_items(
    rows: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    items = [item for row in rows if (item := _row_to_story_item(row)) is not None]
    items = _filter_expired_state_items(items, now=now)
    items.sort(
        key=lambda item: (
            0 if item["review_state"] == "pending_confirmation" else 1,
            -(item["display_timestamp"] or 0),
        )
    )
    return items


def filter_story_feed_items(
    items: list[dict[str, Any]],
    *,
    surface: str = "all",
    group: str | None = None,
) -> list[dict[str, Any]]:
    filtered = list(items)
    if surface == "summary":
        filtered = [item for item in filtered if bool(item.get("summary_feed_visible"))]
    if group:
        filtered = [item for item in filtered if item.get("feed_group") == group]
    return filtered


def build_story_feed_stats(items: list[dict[str, Any]]) -> dict[str, int]:
    stats = empty_story_feed_stats()
    for item in items:
        if item.get("review_state") == "archived" or not item.get("summary_feed_visible"):
            continue
        feed_group = str(item.get("feed_group") or "")
        if item.get("summary_type") == "insight":
            stats["highlights"] += 1
        if feed_group in {"periodic", "observations", "tasks"}:
            stats[feed_group] += 1
    return stats


def _row_to_story_item(row: dict[str, Any]) -> dict[str, Any] | None:
    """Project a raw L3 summary row into a story-feed item."""
    metadata = _decode_metadata(row.get("insight_metadata") or {})
    content = str(row.get("content") or "")
    title = str(row.get("title") or "").strip()
    summary_type = str(row.get("summary_type") or "")
    summary_category = str(row.get("summary_category") or "")

    if summary_type == "temporal" and row.get("generated_by_model") == "rule-summary":
        return None
    essence_prose = row.get("essence_prose") or None
    if summary_type == "insight":
        outcomes = metadata.get("outcomes")
        names = (
            str(outcome.get("trait_name") or "")
            for outcome in outcomes if isinstance(outcome, dict)
        ) if isinstance(outcomes, list) else ()
        if not content.strip() or not is_insight_text(f"{title}\n{content}\n{essence_prose or ''}", names):
            return None

    feed_group = _story_feed_group(summary_type, summary_category)
    display_timestamp = _display_timestamp(row)
    preview_text = _story_preview_text(
        essence_prose=essence_prose,
        title=title,
        content=content,
    )
    detail_lead_text = str(essence_prose or content).strip() if title else ""
    return {
        "summary_id": row.get("summary_id") or row.get("id"),
        "summary_type": row.get("summary_type"),
        "summary_category": row.get("summary_category"),
        "title": title,
        "content": content,
        "essence_prose": essence_prose,
        "period_start": row.get("period_start"),
        "period_end": row.get("period_end"),
        "updated_at": row.get("updated_at"),
        "review_state": row.get("review_state") or "neutral",
        "insight_key": row.get("insight_key"),
        "insight_metadata": metadata,
        "evidence_event_count": int(row.get("source_event_count") or 0),
        "generated_by_model": row.get("generated_by_model"),
        "narrative_style": row.get("narrative_style") or "default",
        "salience_until": _salience_until(metadata),
        "feed_group": feed_group,
        "summary_feed_visible": feed_group in SUMMARY_STORY_GROUPS,
        "featured_rank": _featured_rank(feed_group, summary_category),
        "display_timestamp": display_timestamp,
        "preview_text": preview_text,
        "detail_lead_text": detail_lead_text,
    }


def _decode_metadata(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


def _story_feed_group(summary_type: str, summary_category: str) -> str:
    if summary_type != "insight" or summary_category in TEMPORAL_CATEGORIES:
        return "periodic"
    if summary_category in _MEMORY_UPDATE_CATEGORIES:
        return "memory_update"
    if summary_category in _OBSERVATION_CATEGORIES:
        return "observations"
    if summary_category in _TASK_CATEGORIES:
        return "tasks"
    return "other"


def _featured_rank(feed_group: str, summary_category: str) -> int | None:
    if feed_group == "periodic" and summary_category in _FEATURED_PERIODIC_CATEGORIES:
        return 0
    return None


def _display_timestamp(row: dict[str, Any]) -> float:
    for key in ("period_end", "updated_at", "period_start"):
        value = row.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0


def _story_preview_text(
    *,
    essence_prose: Any,
    title: str,
    content: str,
) -> str:
    preview = ""
    for candidate in (essence_prose, title, content):
        source = re.sub(r"```.*?```", " ", str(candidate or "").strip(), flags=re.DOTALL)
        preview_lines: list[str] = []
        for raw_line in source.splitlines():
            if _MARKDOWN_HEADING_PATTERN.match(raw_line):
                continue
            line = _MARKDOWN_LIST_PATTERN.sub("", raw_line.strip())
            line = _MARKDOWN_LINK_PATTERN.sub(r"\1", line)
            line = re.sub(r"(?:\*\*|__|`)", "", line)
            line = re.sub(r"\s+", " ", line).strip()
            if not line or line in preview_lines:
                continue
            preview_lines.append(line)
            if len(preview_lines) == 2:
                break
        preview = " ".join(preview_lines).strip()
        if preview:
            break

    if len(preview) <= _STORY_PREVIEW_MAX_CHARS:
        return preview

    clipped = preview[:_STORY_PREVIEW_MAX_CHARS].rstrip()
    sentence_ends = [clipped.rfind(mark) for mark in "。！？.!?"]
    sentence_end = max(sentence_ends)
    if sentence_end >= _STORY_PREVIEW_MAX_CHARS // 2:
        return clipped[: sentence_end + 1]
    return clipped.rstrip("，、；;：: ") + "…"


def _salience_until(metadata: dict[str, Any]) -> float | None:
    salience_until_raw = metadata.get("salience_until")
    if isinstance(salience_until_raw, (int, float)):
        return float(salience_until_raw)
    return None


def _filter_expired_state_items(
    items: list[dict[str, Any]],
    *,
    now: float | None,
) -> list[dict[str, Any]]:
    reference_time = time.time() if now is None else now
    return [
        item
        for item in items
        if not (
            item["feed_group"] == "memory_update"
            and item.get("salience_until") is not None
            and item["salience_until"] < reference_time
        )
    ]


__all__ = [
    "INSIGHT_CATEGORIES",
    "TEMPORAL_CATEGORIES",
    "STORY_FEED_GROUPS",
    "SUMMARY_STORY_GROUPS",
    "build_story_feed_stats",
    "empty_story_feed_stats",
    "filter_story_feed_items",
    "prepare_story_feed_items",
]
