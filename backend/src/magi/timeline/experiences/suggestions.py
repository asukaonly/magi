"""Explainable cross-day suggestions, never automatic experience writes."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from math import inf, nextafter
from sqlite3 import Error as SQLiteError
from time import time
from typing import Any
from urllib.parse import urlsplit

from ...core.persistence_errors import PersistenceUnavailableError
from ...events.source_activity_snapshot import activity_snapshot_from_metadata
from ...identity import CANONICAL_LOCAL_USER
from ...memory.application_errors import MemoryApplicationError
from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.authority import evidence
from ...memory.l2.experiences.curation import digest, require_version, unavailable
from ...memory.l2.experiences.curation_reader import ExperienceReader, continuation, start_offset
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.personal_history import PersonalHistory
from ...scheduler.contracts import ScheduledTargetType
from ...scheduler.provider import require_scheduler_service
from ..period_text import moment_title, preview_text

Row = dict[str, Any]
BROWSERS = ("chrome_history", "edge_history", "firefox_history", "safari_history")
SOURCES = (*BROWSERS, "github_activity", "netease_music")
POLICY = "objects-v1"
MAX_SELECTION = 5000


def object_ref(event: Row) -> tuple[str, str] | None:
    """Identify a stable object only from structured, connection-scoped observations."""
    source = event["source"]
    metadata = event.get("metadata_json") or {}
    connection = metadata.get("source_connection_id")
    props = activity_snapshot_from_metadata(metadata).get("provenance")
    if (
        not connection
        or not isinstance(props, dict)
        or event.get("correction_status") != "uncorrected"
    ):
        return None
    scope = [source, connection]
    if source in BROWSERS:
        url = props.get("canonical_url")
        if not isinstance(url, str) or not props.get("profile") or not props.get("visit_id"):
            return None
        try:
            parsed = urlsplit(url)
        except ValueError:
            return None
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.hostname
            or parsed.username
            or not parsed.path.strip("/")
        ):
            return None
        return "url", digest([*scope, props["profile"], url])
    if (
        source == "netease_music"
        and props.get("evidence_type") == "latest_track_update"
        and props.get("track_id")
    ):
        return "track", digest([*scope, str(props["track_id"])])
    if source == "github_activity" and props.get("repository") and props.get("number"):
        kind = props.get("event_kind")
        if kind in ("pull_request", "pull_request_review", "issue"):
            return "github", digest(
                [
                    *scope,
                    props["repository"],
                    "issue" if kind == "issue" else "pr",
                    str(props["number"]),
                ]
            )
    return None


def partition(events: list[Row]) -> list[list[Row]]:
    """Use the service's local civil date, independent of the calendar viewport."""
    groups: list[list[Row]] = []
    first = last = 0
    for event in sorted(
        {event["event_id"]: event for event in events}.values(),
        key=lambda e: (e["timestamp"], e["event_id"]),
    ):
        day = datetime.fromtimestamp(event["timestamp"]).date().toordinal()
        if not groups or day - last > 14 or day - first > 90:
            groups.append([])
            first = day
        groups[-1].append(event)
        last = day
    return groups


def store_for(history: PersonalHistory) -> OrganizationStore:
    return OrganizationStore(history.memory.l2.db_path, history.user_id)


async def refresh(history: PersonalHistory, *, batches: int = 1) -> None:
    store = store_for(history)
    state = await store.state()
    if not state["enabled"]:
        return
    local = PersonalHistory(history.memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    for _ in range(batches):
        try:
            batch, events = await store.scan(local, POLICY, SOURCES)
            if not batch["reset"] and batch["after"] == batch["through"] and not state["failure"]:
                return
            index = [
                (event["event_id"], key[1], event["timestamp"])
                for event in events
                if (key := object_ref(event))
            ]
            await store.publish(batch, index)
            if batch["next"] == batch["through"]:
                return
            state = await store.state()
            if not state["enabled"]:
                return
        except MemoryApplicationError:
            raise
        except Exception as exc:
            await store.failure(state["revision"])
            raise MemoryApplicationError(
                reason="unavailable", detail="History organization is paused"
            ) from exc


async def _organization_scheduled() -> bool:
    """Check the live job and its owning capability before reporting progress."""
    target = ScheduledTargetType.TIMELINE_ORGANIZATION
    try:
        scheduler = require_scheduler_service()
        schedule = await scheduler.get_schedule(target.value)
        return (
            schedule is not None
            and schedule.target_type == target
            and await scheduler.get_schedule_availability(schedule) == "enabled"
        )
    except (RuntimeError, SQLiteError, PersistenceUnavailableError):
        return False


async def organization(history: PersonalHistory, edits: Row | None = None) -> Row:
    store = store_for(history)
    if edits is not None:
        if "enabled" in edits or "model_enabled" in edits:
            await store.configure(
                enabled=edits.get("enabled"), model_enabled=edits.get("model_enabled")
            )
        if edits.get("refresh") or edits.get("enabled"):
            await refresh(history, batches=4)
    state = await store.state()
    status = "ready"
    failure = state["failure"]
    pending = 0
    if not state["enabled"]:
        status = "disabled"
    elif failure:
        status = "failed"
    else:
        try:
            checkpoint, _ = await store.checkpoint(history, POLICY, state)
        except (PersistenceUnavailableError, NotImplementedError):
            status, failure = "failed", "history_unavailable"
        else:
            pending = checkpoint["through"] - checkpoint["after"]
            if not state["updated_at"] or checkpoint["reset"] or pending:
                if await _organization_scheduled():
                    status = "running"
                else:
                    status, failure = "failed", "scheduler_unavailable"
    return {
        "enabled": bool(state["enabled"]),
        "model_enabled": bool(state["model_enabled"]),
        "status": status,
        "updated_at": state["updated_at"],
        "pending": pending if history.client_id == "local-owner" else 0,
        "failure": failure,
    }


def _eligible_observations(events: list[Row], links: list[Row], *, calendar: bool) -> list[Row]:
    """Remove suppressed dates before measuring gaps, keeping ongoing anchors."""
    blocked = set()
    for link in links:
        decision = (link["kind"] or "").partition("/")[0]
        if decision in {"deleted", "dismiss"} or (calendar and decision == "less"):
            blocked.add(link["event_id"])
        if link["experience_id"] and (
            link["status"] != "active"
            or link["progress"] != "ongoing"
            or link["role"] == "excluded"
        ):
            blocked.add(link["event_id"])
    return [event for event in events if event["event_id"] not in blocked]


async def _card(
    history: PersonalHistory,
    group: list[Row],
    links: list[Row],
    start: float | None,
    end: float | None,
    *,
    expansion: dict[str, list[str]] | None = None,
) -> Row | None:
    if len({datetime.fromtimestamp(event["timestamp"]).date() for event in group}) < 2:
        return None
    ids = {e["event_id"] for e in group}
    members = [link for link in links if link["event_id"] in ids and link["experience_id"]]
    targets = {link["experience_id"] for link in members}
    if len(targets) > 1:
        return None
    target = next(iter(targets), None)
    target_version = None
    target_title = None
    if target:
        try:
            item = await ExperienceReader(history).detail(target)
        except MemoryApplicationError:
            return None
        target_version = (item["structure_revision"], item["decision_revision"])
        target_title = preview_text(item["display_title"])
    saved = {link["event_id"] for link in members}
    selected = [e for e in group if e["event_id"] not in saved]
    if not selected:
        return None
    if len(selected) > MAX_SELECTION:
        # Keep each civil day represented, then fill with the most recent observations.
        first_per_day: dict[int, str] = {}
        for event in selected:
            day = datetime.fromtimestamp(event["timestamp"]).date().toordinal()
            first_per_day.setdefault(day, event["event_id"])
        keep = set(first_per_day.values())
        for event in reversed(selected):
            if len(keep) >= MAX_SELECTION:
                break
            keep.add(event["event_id"])
        selected = [event for event in selected if event["event_id"] in keep]
    # Bind the complete authorized object for revalidation, but expose and
    # select only unsaved observations from the requested calendar window.
    visible = [
        event for event in selected
        if (start is None or event["timestamp"] >= start) and (end is None or event["timestamp"] < end)
    ]
    if not visible:
        return None
    full_refs = [event["event_id"] for event in selected]
    refs = [event["event_id"] for event in visible]
    reason, anchor = object_ref(selected[0]) or ("", "")
    identity = digest([history.user_id, anchor, target, full_refs])
    if expansion is not None:
        expansion[identity] = full_refs
    fingerprint = digest(
        [
            POLICY,
            identity,
            target_version,
            [
                (
                    e["event_id"],
                    e["timestamp"],
                    e["content"],
                    e.get("source_item_id"),
                    e.get("correction_status"),
                )
                for e in group
            ],
        ]
    )
    latest = visible[-1]
    title = moment_title(evidence(latest)["content_preview"], latest["source"])
    if not title:
        return None
    return {
        "suggestion_id": identity,
        "input_fingerprint": fingerprint,
        "event_ids": refs,
        "reason": "continuation" if target else reason,
        "target_experience_id": target,
        "target_experience_title": target_title,
        "time_start": visible[0]["timestamp"],
        "time_end": latest["timestamp"],
        "title": title,
        "evidence": [evidence(e) for e in visible],
        **({"outside_count": len(selected) - len(visible)} if len(visible) < len(selected) else {}),
    }


async def suggestions(
    history: PersonalHistory,
    *,
    limit: int = 3,
    start: float | None = None,
    end: float | None = None,
    only_anchor: str | None = None,
    target: str | None = None,
    expansion: dict[str, list[str]] | None = None,
) -> list[Row]:
    store = store_for(history)
    if not (await store.state())["enabled"]:
        return []
    # Overlay the latest committed originals without any writes on the read path.
    batch, events = await store.scan(history, POLICY, SOURCES)
    if batch["next"] < batch["through"]:
        return []
    pending = [
        (event["event_id"], key[1], event["timestamp"])
        for event in events
        if (key := object_ref(event))
    ]
    # Filter before partitioning so a future sighting cannot establish a
    # recurrence or enter the count for an explicitly extended selection.
    cutoff = time()
    result = []
    for offset in range(0, 512, 64):
        anchors = await store.anchors(
            start, end, offset, 64, reset=batch["reset"], pending=pending, anchor=only_anchor,
            target=target,
        )
        if not anchors:
            break
        keys = list(dict.fromkeys(row["event_id"] for rows in anchors.values() for row in rows))
        events = await history.originals(keys)
        by_anchor: dict[str, list[Row]] = defaultdict(list)
        for event in events:
            if event["timestamp"] >= cutoff:
                continue
            key = object_ref(event)
            if not key or key[1] not in anchors:
                continue
            if key[0] == "url" and not moment_title(evidence(event)["content_preview"], event["source"]):
                continue
            by_anchor[key[1]].append(event)
        for anchor, rows in by_anchor.items():
            eligible = _eligible_observations(
                rows, anchors[anchor], calendar=start is not None or end is not None
            )
            for group in partition(eligible):
                card = await _card(history, group, anchors[anchor], start, end, expansion=expansion)
                if card and (target is None or card["target_experience_id"] == target):
                    result.append(card)
        if len(result) >= limit or len(anchors) < 64:
            break
    if only_anchor:
        return result
    return sorted(result, key=_reading_priority)[:limit]


def _reading_priority(card: Row) -> tuple[int, float, str]:
    """Prefer user-established stories and changes over frequent identical visits."""
    days = {datetime.fromtimestamp(row["timestamp"]).date() for row in card["evidence"]}
    distinct = {row["content_preview"] for row in card["evidence"]}
    if card["reason"] == "continuation":
        tier = 0
    elif len(days) < 2:
        tier = 3
    elif card["reason"] != "url" or len(distinct) > 1:
        tier = 1
    else:
        tier = 2
    return tier, -card["time_end"], card["suggestion_id"]


async def verify_suggestion(history: PersonalHistory, body: Row) -> list[str]:
    expansion: dict[str, list[str]] = {}
    cards = await suggestions(
        history, start=body.get("time_start"), end=body.get("time_end"),
        target=body.get("target_experience_id"), expansion=expansion,
    )
    for card in cards:
        if card["suggestion_id"] == body.get("suggestion_id"):
            for field in ("input_fingerprint", "event_ids", "target_experience_id"):
                require_version([body.get(field)], [card.get(field)])
            if body.get("include_related"):
                return expansion[card["suggestion_id"]]
            return list(card["event_ids"])
    raise MemoryApplicationError(
        reason="conflict", detail="Suggestion changed. Refresh before organizing."
    )


async def verify_draft(history: PersonalHistory, draft: Row, originals: dict[str, Row]) -> str:
    """Recompute the original offer even when newer cards have displaced it."""
    fingerprint: str | None = draft["input_fingerprint"]
    if not fingerprint:
        return ""
    first = object_ref(originals[draft["offered"][0]])
    if first:
        start = originals[draft["offered"][0]]["timestamp"] if draft["calendar_offer"] else None
        # A half-open window keeps every tied observation. Recreate the
        # exact offered subset, never the edited or subsequently saved subset.
        end = nextafter(originals[draft["offered"][-1]]["timestamp"], inf) if draft["calendar_offer"] else None
        cards = await suggestions(history, only_anchor=first[1], start=start, end=end)
        if any(
            card["input_fingerprint"] == fingerprint
            and card["event_ids"] == draft["offered"]
            for card in cards
        ):
            return fingerprint
    raise MemoryApplicationError(
        reason="conflict", detail="Suggestion changed. Recheck the originals."
    )


async def feedback_page(history: PersonalHistory, limit: int, cursor: str | None) -> Row:
    """Allow reversal after a target completes or a group no longer spans two days."""
    store = store_for(history)
    revision = await governance_revision(history.memory)
    scope = ["feedback", history.user_id, history.client_id, revision]
    before = start_offset(scope, cursor) if cursor is not None else None
    cards: list[Row] = []
    last = 0
    while len(cards) <= limit:
        decisions = await store.decisions(before, limit + 1)
        if not decisions:
            break
        for before, kind, refs in decisions:
            events = sorted(
                await history.originals(refs), key=lambda e: (e["timestamp"], e["event_id"])
            )
            if not events:
                continue
            if len(cards) == limit:
                require_version(revision, await governance_revision(history.memory))
                return {"items": cards, "next_cursor": continuation(scope, last)}
            last = before
            ids = [event["event_id"] for event in events]
            identity = digest([kind, ids])
            cards.append(
                {
                    "suggestion_id": identity,
                    "feedback_kind": kind,
                    "input_fingerprint": identity,
                    "event_ids": ids,
                    "reason": (object_ref(events[0]) or ("continuation", ""))[0],
                    "time_start": events[0]["timestamp"],
                    "time_end": events[-1]["timestamp"],
                    "title": preview_text(evidence(events[-1])["content_preview"]),
                    "evidence": [evidence(e) for e in events],
                }
            )
    require_version(revision, await governance_revision(history.memory))
    return {"items": cards, "next_cursor": None}


async def feedback(
    history: PersonalHistory, action: str, event_ids: list[str], feedback_kind: str | None = None
) -> Row:
    if set(event_ids) != {e["event_id"] for e in await history.originals(event_ids)}:
        raise unavailable()
    await store_for(history).respond(action, event_ids, feedback_kind)
    return {"ok": True}
