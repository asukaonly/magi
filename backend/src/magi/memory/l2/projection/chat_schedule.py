"""Bounded, ordered admission for interactive chat on the durable L2 queue."""

from __future__ import annotations

import hashlib
from collections.abc import Callable

import aiosqlite

from ....core.logger import get_logger
from ....events.events import EventTypes
from ...event_contracts import MemoryEvent
from ..batching_policy import DEFAULT_L2_MAX_EVENTS_PER_BATCH
from .governance import active_projection_event_predicate, ready_projection_job_predicate

LIVE_OWNER_PREFIX = "live-chat:"
OPENING_DELAY_SECONDS = 1.5
RESUME_GAP_SECONDS = 45
IDLE_SECONDS = 7
BURST_IDLE_SECONDS = 12
FOLLOWUP_WINDOW_SECONDS = 15
FOLLOWUP_IDLE_SECONDS = 3
PROPOSAL_WINDOW_SECONDS = 15 * 60
MAX_WAIT_SECONDS = 30

logger = get_logger(__name__)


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


async def _has_recent_change(
    db: aiosqlite.Connection, *, head: aiosqlite.Row, previous: aiosqlite.Row, now: float,
) -> bool:
    """Check the predecessor and its still-effective receipt inside the claim."""
    if (
        head["chat_followup_of"] != previous["event_id"]
        or head["attempt_count"] or head["next_retry_at"] is not None
        or previous["completed_at"] is None
        or not 0 <= head["created_at"] - previous["completed_at"] <= FOLLOWUP_WINDOW_SECONDS
        or previous["completed_at"] < previous["created_at"]
    ):
        return False
    async with db.execute(
        f"""SELECT 1 FROM l2_chat_changes c
            JOIN tom_trait_assertions a ON a.assertion_id = c.assertion_id
            WHERE c.event_id = ? AND c.dismissed_at IS NULL AND c.created_at <= ?
              AND c.action IN ('set', 'change', 'correct', 'stop')
              AND {active_projection_event_predicate("c.event_id")}
              AND a.entity_type = 'user' AND a.scope_key = 'global'
              AND a.status = 'stable' AND a.validation_state = 'stable'
              AND a.user_feedback IS NOT 'rejected' AND COALESCE(a.authority_ref, '') NOT LIKE 'forget:%'
              AND (a.valid_from IS NULL OR a.valid_from <= ?)
              AND (a.valid_to IS NULL OR a.valid_to > ?)
              AND (a.expires_at IS NULL OR a.expires_at > ?)
            LIMIT 1""",
        (previous["event_id"], head["created_at"], now, now, now),
    ) as cursor:
        return await cursor.fetchone() is not None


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
                   chat_followup_of, attempt_count, next_retry_at,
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
    first = float(head["created_at"])

    def select(count: int, reason: str) -> list[str]:
        prefix = [str(row["event_id"]) for row in rows[:min(count, limit)]]
        logger.info(
            "L2 chat prefix selected", reason=reason, event_id=prefix[0],
            event_count=len(prefix), waited_ms=round(max(0.0, now - first) * 1000),
        )
        return prefix

    if head["max_events"] == 1 or head["min_ready_events"] == 1:
        return select(1, "individual" if head["max_events"] == 1 else "analysis_hint")

    async with db.execute(
        """SELECT event_id, created_at, completed_at, EXISTS (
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

    gap = first - float(previous["created_at"]) if previous else float("inf")
    if previous and previous["suggested"] and gap <= PROPOSAL_WINDOW_SECONDS:
        return select(1, "suggestion_reply")
    # An opening can be answered before its projection finishes. Keep the
    # next turn separate so it can refer to a newly committed suggestion.
    if gap >= RESUME_GAP_SECONDS:
        deadline = first + OPENING_DELAY_SECONDS
        count = 1
        reason = "opening"
    else:
        count = len(rows)
        for index, row in enumerate(rows[1:], start=1):
            if row["max_events"] == 1 or not row["ready"]:
                count = index
                break
            if row["min_ready_events"] == 1:
                # Wake the existing batch through the hinted turn. A later
                # reply must observe this turn's committed projection first.
                return select(index + 1, "analysis_hint")
        if force or count < len(rows) or count >= head["max_events"]:
            return select(count, "forced" if force else "batch_boundary")
        idle = IDLE_SECONDS if count == 1 else BURST_IDLE_SECONDS
        reason = "idle" if count == 1 else "burst_idle"
        if count == 1 and previous and await _has_recent_change(db, head=head, previous=previous, now=now):
            idle, reason = FOLLOWUP_IDLE_SECONDS, "change_followup"
        deadline = float(rows[count - 1]["created_at"]) + idle
        cap = first + float(head["max_wait_seconds"] or MAX_WAIT_SECONDS)
        if cap < deadline:
            deadline, reason = cap, "oldest_deadline"
    if force or count < len(rows) or now >= deadline:
        return select(count, "forced" if force else reason)
    if on_deferred_until is not None:
        on_deferred_until(deadline)
    return []
