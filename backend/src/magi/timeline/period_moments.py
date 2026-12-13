"""Choose a few authorized reading anchors without changing any experience."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..memory.history_governance import governance_revision
from ..memory.l1.overview_contracts import EventOverview
from ..memory.l2.experiences.authority import experience_cards
from ..memory.l2.experiences.curation import require_version
from ..memory.l2.experiences.organization import OrganizationStore
from ..memory.personal_history import PersonalHistory
from .presentation_text import display_text, readable_label


@dataclass(frozen=True)
class Moment:
    event_id: str
    timestamp: float
    source: str
    title: str
    chapter: str = ""


@dataclass(frozen=True)
class Story:
    experience_id: str
    title: str
    moments: list[Moment]


@dataclass(frozen=True)
class Reading:
    stories: list[Story]
    detail: Moment | None


def _title(title: str, source: str) -> str:
    text = readable_label(display_text(title, source))
    return " ".join(text.split())[:120]


async def pick_moments(
    history: PersonalHistory,
    facts: EventOverview,
    *,
    cutoff: float,
    monthly: bool,
) -> Reading:
    """Use the existing three previews per day. A preview never grants access to a story."""
    previews = {
        row.event_id: row
        for row in facts.previews
        if row.timestamp < cutoff and _title(row.title, row.source)
    }
    if not previews:
        return Reading([], None)
    version = await governance_revision(history.memory)
    store = OrganizationStore(history.memory.l2.db_path, history.user_id)
    ignored = await store.omitted_previews(list(previews))
    candidates = [key for key in previews if key not in ignored]
    events = {
        row["event_id"]
        for row in await history.originals(candidates)
        if row["correction_status"] == "uncorrected"
        and row["timestamp"] == previews[row["event_id"]].timestamp
    }
    moments = {
        key: Moment(key, row.timestamp, row.source, _title(row.title, row.source))
        for key, row in previews.items()
        if key in events
    }
    stories: list[Story] = []
    used: set[str] = set()
    for card in await experience_cards(history, event_ids=list(moments)):
        members = [moments[key] for key in card["source_event_ids"] if key in moments]
        if not members:
            continue
        used.update(member.event_id for member in members)
        members.sort(key=lambda m: (m.timestamp, m.event_id))
        titles = {
            ref: chapter["title"] for chapter in card["chapters"] for ref in chapter["event_ids"]
        }
        points = [members[0], members[-1]] if len(members) > 1 else members
        stories.append(
            Story(
                card["experience_id"],
                card["title"][:200],
                [
                    Moment(m.event_id, m.timestamp, m.source, m.title, titles.get(m.event_id, ""))
                    for m in points
                ],
            )
        )
    # Prefer visible change. Keep pinned and recency order within each group.
    stories.sort(key=lambda story: -len(story.moments))
    counts = Counter(m.title.casefold() for m in moments.values())
    others = [
        m for m in moments.values() if m.event_id not in used and counts[m.title.casefold()] == 1
    ]
    detail = max(others, key=lambda m: (m.timestamp, m.event_id), default=None)
    require_version(version, await governance_revision(history.memory))
    return Reading(stories[: 2 if monthly else 1], detail)


async def add_comparison(
    history: PersonalHistory,
    items: list[dict[str, Any]],
    *,
    start: float,
    end: float,
    zone: ZoneInfo,
) -> None:
    """Show two dates for one exact object. Only offered originals can enter a draft."""
    revision = await governance_revision(history.memory)
    store = OrganizationStore(history.memory.l2.db_path, history.user_id)
    for item in items:
        if item["reason"] == "continuation":
            continue
        candidates = [row for row in item["evidence"] if start <= row["timestamp"] < end]
        if len(candidates) < 2:
            continue
        first, last = candidates[0], candidates[-1]
        if (
            datetime.fromtimestamp(first["timestamp"], zone).date()
            == datetime.fromtimestamp(last["timestamp"], zone).date()
        ):
            continue
        comparison: list[dict[str, Any]] = []
        for anchor in (first, last):
            key = anchor["event_id"]
            page = await history.around(key, limit=2)
            if not page or page["anchor"]["correction_status"] != "uncorrected":
                return
            rows = []
            day = datetime.fromtimestamp(anchor["timestamp"], zone).date()
            for record in [*page["before"], page["anchor"], *page["after"]]:
                stamp = record["timestamp"]
                if not start <= stamp < end or datetime.fromtimestamp(stamp, zone).date() != day:
                    continue
                title = _title(record["title"], record["source_type"])
                if not title or record["correction_status"] != "uncorrected":
                    continue
                rows.append(
                    {
                        "event_id": record["event_id"],
                        "timestamp": stamp,
                        "title": title,
                        "source": record["source_type"],
                    }
                )
            comparison.append({"anchor_id": key, "records": rows})
        ignored = await store.omitted_previews(
            [m["event_id"] for window in comparison for m in window["records"]]
        )
        for window in comparison:
            window["records"] = [m for m in window["records"] if m["event_id"] not in ignored]
            if not any(m["event_id"] == window["anchor_id"] for m in window["records"]):
                return
        require_version(revision, await governance_revision(history.memory))
        item["comparison"] = comparison
        return
