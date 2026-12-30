"""Choose a few authorized reading anchors without changing any experience."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..memory.evidence.recall import CONVERSATION_SOURCES
from ..memory.history_governance import governance_revision
from ..memory.l1.overview_contracts import EventOverview
from ..memory.l2.experiences.period import period_experiences
from ..memory.l2.experiences.curation import require_version
from ..memory.l2.experiences.organization import OrganizationStore
from ..memory.personal_history import PersonalHistory, history_event
from ..memory.privacy_filter import is_excluded_from_llm
from .passive import private_preview
from .period_text import moment_title, preview_text



def personal_record(event: dict[str, Any]) -> bool:
    """Only user words and direct observations belong in passive reminiscence."""
    if private_preview(event):
        return False
    author = event.get("author_type")
    if event.get("source") in CONVERSATION_SOURCES and author != "user":
        return False
    return (
        event.get("correction_status") == "uncorrected"
        and author not in {"assistant", "system", "tool"}
        and event.get("event_type") not in {"AIResponse", "ActionExecuted"}
        and event.get("content_type") not in {"runtime_derivation", "tool_result"}
        and event.get("evidence_class")
        not in {"assistant_freeform", "assistant_runtime_derivation"}
    )


async def latest_record_preview(history: PersonalHistory, event: dict[str, Any]) -> str:
    """Use only the original already authorized by the empty day's history lookup."""
    if not personal_record(event) or is_excluded_from_llm(event):
        return ""
    metadata = event.get("metadata_json") or {}
    snapshot = metadata.get("activity_snapshot") or {}
    if event.get("privacy_labels") or metadata.get("privacy_labels") or snapshot.get("privacy_labels"):
        return ""
    path = getattr(history.memory.l2, "db_path", None)
    if not path or await OrganizationStore(path, history.user_id).omitted_previews([event["event_id"]]):
        return ""
    # A missing title must not fall back to the raw transcript or capture.
    title, summary = snapshot.get("title"), snapshot.get("summary")
    return moment_title(
        title if isinstance(title, str) else "", event["source"],
        summary if isinstance(summary, str) else "",
    )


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


async def _stories(
    history: PersonalHistory,
    store: OrganizationStore,
    start: float,
    cutoff: float,
    limit: int,
) -> tuple[list[Story], set[str]]:
    stories: list[Story] = []
    used: set[str] = set()
    async for match in period_experiences(
        history, start=start, end=cutoff, accept=personal_record
    ):
        candidates = [row for row in match.matching_evidence if row["event_id"] not in used]
        omitted = await store.omitted_previews([row["event_id"] for row in candidates])
        chapters = {
            ref: preview_text(chapter["title"])
            for chapter in match.chapters
            for ref in chapter["event_ids"]
        }
        moments = []
        for row in candidates:
            key = row["event_id"]
            if key in omitted:
                continue
            label = moment_title(row["content_preview"], row["source"])
            if label:
                moments.append(
                    Moment(key, row["timestamp"], row["source"], label, chapters.get(key, ""))
                )
        if not moments:
            continue
        moments.sort(key=lambda moment: (moment.timestamp, moment.event_id))
        title = preview_text(match.item["user_label"] or "", 200) or moments[0].title
        points = [moments[0], moments[-1]] if len(moments) > 1 else moments
        stories.append(Story(match.item["experience_id"], title, points))
        used.update(match.event_ids)
        if len(stories) >= limit:
            break
    return stories, used


async def pick_moments(
    history: PersonalHistory,
    facts: EventOverview,
    *,
    start: float,
    cutoff: float,
    monthly: bool,
    filtered: bool = False,
) -> tuple[EventOverview, Reading]:
    """Rehydrate calendar labels from current originals and select independent story anchors."""
    version = await governance_revision(history.memory)
    previews = {row.event_id: row for row in facts.previews if start <= row.timestamp < cutoff}
    verified = []
    originals = await history.originals(list(previews), include_archived=True) if previews else []
    for event in originals:
        row = previews[event["event_id"]]
        if not personal_record(event) or event["timestamp"] != row.timestamp:
            continue
        original = history_event(event)
        verified.append(
            replace(
                row, source=event["source"], title=original["title"], summary=original["summary"]
            )
        )
    facts = replace(facts, previews=verified, partial=facts.partial or len(originals) != len(previews))
    if filtered or not getattr(history.memory, "l2", None):
        require_version(version, await governance_revision(history.memory))
        return facts, Reading([], None)
    store = OrganizationStore(history.memory.l2.db_path, history.user_id)
    stories, used = await _stories(history, store, start, cutoff, 2 if monthly else 1)
    ignored = await store.omitted_previews(list(previews))
    moments = []
    for row in facts.previews:
        if row.event_id in ignored or row.event_id in used:
            continue
        title = moment_title(row.title, row.source, row.summary)
        if title:
            moments.append(Moment(row.event_id, row.timestamp, row.source, title))
    counts = Counter(m.title.casefold() for m in moments)
    sources = Counter(m.source for m in moments)
    # A deliberate note and a less represented source take precedence over recency alone.
    detail = max(
        (m for m in moments if counts[m.title.casefold()] == 1),
        key=lambda m: (
            m.source == "manual_entry",
            m.source not in CONVERSATION_SOURCES,
            -sources[m.source],
            m.timestamp,
            m.event_id,
        ),
        default=None,
    )
    require_version(version, await governance_revision(history.memory))
    return facts, Reading(stories, detail)


async def _comparison_window(
    history: PersonalHistory,
    anchor: dict[str, Any],
    start: float,
    end: float,
    zone: ZoneInfo,
) -> dict[str, Any] | None:
    key = anchor["event_id"]
    page = await history.around(key, limit=2, accept=personal_record)
    if not page or page["anchor"]["timestamp"] != anchor["timestamp"]:
        return None
    day = datetime.fromtimestamp(anchor["timestamp"], zone).date()
    rows = []
    for record in [*page["before"], page["anchor"], *page["after"]]:
        stamp = record["timestamp"]
        if not start <= stamp < end or datetime.fromtimestamp(stamp, zone).date() != day:
            continue
        title = moment_title(record["title"], record["source_type"], record.get("summary", ""))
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
    if not any(row["event_id"] == key for row in rows):
        return None
    return {"anchor_id": key, "records": rows}


async def add_comparison(
    history: PersonalHistory,
    items: list[dict[str, Any]],
    *,
    start: float,
    end: float,
    zone: ZoneInfo,
) -> None:
    """Prefer an exact object with a distinctive neighborhood on both dates."""
    revision = await governance_revision(history.memory)
    store = OrganizationStore(history.memory.l2.db_path, history.user_id)
    best = -1
    winner = None
    for item in items:
        if item["reason"] in {"continuation", "related_update"}:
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
        comparison = []
        for anchor in (first, last):
            window = await _comparison_window(history, anchor, start, end, zone)
            if not window:
                break
            comparison.append(window)
        if len(comparison) != 2:
            continue
        ignored = await store.omitted_previews(
            [m["event_id"] for window in comparison for m in window["records"]]
        )
        if any(window["anchor_id"] in ignored for window in comparison):
            continue
        for window in comparison:
            anchor_key = window["anchor_id"]
            records = window["records"]
            anchor_title = next(row["title"] for row in records if row["event_id"] == anchor_key)
            # Repeated reloads add no information to the two-date comparison.
            window["records"] = [
                row
                for row in records
                if row["event_id"] not in ignored
                and (row["event_id"] == anchor_key or row["title"] != anchor_title)
            ]
        score = sum(len(window["records"]) > 1 for window in comparison)
        if score > best:
            best = score
            winner = item, comparison
        if score == 2:
            break
    require_version(revision, await governance_revision(history.memory))
    if winner:
        item, comparison = winner
        item["comparison"] = comparison
