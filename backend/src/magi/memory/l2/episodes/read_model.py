"""Read-model helpers for L2 episode review API responses."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi.memory.l2.episodes.presentation import serialize_l1_event_preview
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES


if TYPE_CHECKING:
    from magi.memory.l1.event_store import L1EventStore
    from magi.memory.l2.store import L2CognitionStore


async def fetch_l1_events_by_ids(
    l1: L1EventStore | None,
    event_ids: list[str],
) -> list[dict[str, Any]]:
    if l1 is None or not event_ids:
        return []
    return await l1.fetch_events(
        event_ids,
        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
    )


async def attach_episode_entity_previews(
    l2: L2CognitionStore,
    items: list[dict[str, Any]],
) -> None:
    memberships = [list(dict.fromkeys(item.get("primary_entity_ids") or [])) for item in items]
    ids = list(dict.fromkeys(key for members in memberships for key in members))
    labels = await l2.presentation.get_entity_labels(ids) if ids else {}
    for item, members in zip(items, memberships, strict=True):
        item["primary_entities"] = [
            {"id": key, "name": labels[key][0], "type": labels[key][1]}
            for key in members if key in labels
        ]


async def serialize_episode_event_previews(
    l1: L1EventStore | None,
    event_memberships: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    event_ids = [
        str(item.get("event_id") or "").strip()
        for item in event_memberships
        if item.get("event_id")
    ]
    hydrated_events = await fetch_l1_events_by_ids(l1, event_ids)
    l1_events_by_id = {
        str(item.get("event_id") or ""): item
        for item in hydrated_events
        if item.get("event_id")
    }

    events = [
        serialize_l1_event_preview(l1_events_by_id.get(str(item.get("event_id") or "")), membership=item)
        for item in event_memberships
    ]
    events.sort(key=lambda item: (
        item.get("timestamp") is None,
        float(item.get("timestamp") or item.get("added_at") or 0.0),
    ))
    return events
