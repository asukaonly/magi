"""Bounded, ordered admission for interactive chat on the durable L2 queue."""

from __future__ import annotations

import hashlib
from collections.abc import Callable

import aiosqlite

from ....events.events import EventTypes
from ...event_contracts import MemoryEvent
from ..batching_policy import DEFAULT_L2_MAX_EVENTS_PER_BATCH
from .governance import active_projection_event_predicate, ready_projection_job_predicate

LIVE_OWNER_PREFIX = "live-chat:"
OPENING_DELAY_SECONDS = 1.5
RESUME_GAP_SECONDS = 45
IDLE_SECONDS = 7
BURST_IDLE_SECONDS = 12
PROPOSAL_WINDOW_SECONDS = 15 * 60
MAX_WAIT_SECONDS = 30


def chat_owner(user_id: str, session_id: str) -> str:
    """Keep sessions separate without persisting a second copy of the identifiers."""
    scope = f"{len(user_id)}:{user_id}{session_id}".encode()
    return LIVE_OWNER_PREFIX + hashlib.sha256(scope).hexdigest()


def live_chat_owner(event: MemoryEvent) -> str | None:
    if (
        event.source != "chat" or event.event_type != EventTypes.USER_MESSAGE
        or not event.user_id or not event.session_id or not event.turn_id or not event.idempotency_key
        or (event.metadata_json or {}).get("l2_batch_owner")
    ):
        return None
    return chat_owner(event.user_id, event.session_id)


def source_owner(value: str | None) -> str | None:
    """Keep provider-supplied batching keys outside the live chat namespace."""
    if value and value.strip().startswith(LIVE_OWNER_PREFIX):
        return f"source:{value}"
    return value


async def select_chat_prefix(
    db: aiosqlite.Connection,
    *,
    owner: str,
    now: float,
    limit: int,
    force: bool,
    on_deferred_until: Callable[[float], None] | None,
) -> list[str]:
    """Select a single ordered prefix under the same transaction as the claim.

    Never skip a running or delayed predecessor. A suggested change is only
    a scheduling hint. The extraction pipeline still validates the entire reply.
    """
    async with db.execute(
        f"""SELECT event_id, created_at, max_events, min_ready_events, max_wait_seconds,
                   ({ready_projection_job_predicate("j")}) AS ready
            FROM l2_projection_jobs j
            WHERE batch_owner = ? AND status = 'pending'
              AND {active_projection_event_predicate("j.event_id")}
              AND NOT EXISTS (
                  SELECT 1 FROM l2_projection_jobs busy
                  WHERE busy.batch_owner = ? AND busy.status IN ('queued','running')
              )
            ORDER BY created_at, event_id LIMIT ?""",
        (owner, owner, DEFAULT_L2_MAX_EVENTS_PER_BATCH),
    ) as cursor:
        rows = list(await cursor.fetchall())
    if not rows or not rows[0]["ready"]:
        return []
    head = rows[0]
    if head["max_events"] == 1 or head["min_ready_events"] == 1:
        return [str(head["event_id"])]

    async with db.execute(
        """SELECT created_at, EXISTS (
                  SELECT 1 FROM l2_chat_changes c
                  WHERE c.event_id = j.event_id AND c.action = 'suggest'
                    AND c.dismissed_at IS NULL
              ) AS suggested
           FROM l2_projection_jobs j
           WHERE batch_owner = ? AND status = 'completed' AND created_at <= ?
           ORDER BY created_at DESC LIMIT 1""",
        (owner, head["created_at"]),
    ) as cursor:
        previous = await cursor.fetchone()

    first = float(head["created_at"])
    gap = first - float(previous["created_at"]) if previous else float("inf")
    if previous and previous["suggested"] and gap <= PROPOSAL_WINDOW_SECONDS:
        return [str(head["event_id"])]
    # An opening can be answered before its projection finishes. Keep the
    # next turn separate so it can refer to a newly committed suggestion.
    if gap >= RESUME_GAP_SECONDS:
        deadline = first + OPENING_DELAY_SECONDS
        count = 1
    else:
        count = len(rows)
        for index, row in enumerate(rows[1:], start=1):
            if row["max_events"] == 1 or not row["ready"]:
                count = index
                break
            if row["min_ready_events"] == 1:
                # Wake the existing batch through the hinted turn. A later
                # reply must observe this turn's committed projection first.
                return [str(item["event_id"]) for item in rows[:min(index + 1, limit)]]
        idle = IDLE_SECONDS if count == 1 else BURST_IDLE_SECONDS
        deadline = min(
            first + float(head["max_wait_seconds"] or MAX_WAIT_SECONDS),
            float(rows[count - 1]["created_at"]) + idle,
        )
    if force or count < len(rows) or count >= head["max_events"] or now >= deadline:
        return [str(row["event_id"]) for row in rows[:min(count, limit)]]
    if on_deferred_until is not None:
        on_deferred_until(deadline)
    return []
