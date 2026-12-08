"""Typed contracts for durable L2 projection attempt transitions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ...entity_link_projection import DesiredEntityLink, desired_entity_links_from_json


@dataclass(frozen=True, slots=True)
class TerminalClaimFailureContext:
    """Metadata for atomically closing Claims with a terminal job failure."""

    error_type: str
    reason_code: str
    attempt_key: str | None = None
    target_id: str | None = None


@dataclass(frozen=True, slots=True)
class L2EventEntityLinkOutboxItem:
    """One revision-fenced desired entity-link set for an L1 event."""

    event_id: str
    revision: int
    batch_key: str
    lease_token: str
    attempt_count: int
    clear_generation: int
    desired_links: tuple[DesiredEntityLink, ...]


@dataclass(frozen=True, slots=True)
class L2EventEntityLinkOutboxBatch:
    """One atomically published multi-event desired-set batch."""

    batch_key: str
    items: tuple[L2EventEntityLinkOutboxItem, ...]


def outbox_batches_from_rows(
    rows: Sequence[Mapping[str, Any]],
) -> list[L2EventEntityLinkOutboxBatch]:
    items_by_batch: dict[str, list[L2EventEntityLinkOutboxItem]] = {}
    for row in rows:
        batch_key = str(row["batch_key"])
        items_by_batch.setdefault(batch_key, []).append(
            L2EventEntityLinkOutboxItem(
                event_id=str(row["event_id"]),
                revision=int(row["revision"]),
                batch_key=batch_key,
                lease_token=str(row["lease_token"]),
                attempt_count=int(row["attempt_count"]),
                clear_generation=int(row["clear_generation"]),
                desired_links=desired_entity_links_from_json(str(row["desired_links_json"])),
            )
        )
    return [
        L2EventEntityLinkOutboxBatch(
            batch_key=batch_key,
            items=tuple(sorted(items, key=lambda item: item.event_id)),
        )
        for batch_key, items in items_by_batch.items()
    ]


__all__ = [
    "TerminalClaimFailureContext", "L2EventEntityLinkOutboxBatch", "L2EventEntityLinkOutboxItem",
    "outbox_batches_from_rows",
]
