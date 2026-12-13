"""Read authorized experiences with actual member activity in a calendar interval."""

from __future__ import annotations

from collections.abc import AsyncIterator

from ....core.sqlite import sqlite_connection_async
from ...personal_history import PersonalHistory
from .authority import AuthorizedExperience, authorized_experiences
from .codec import experience_row_to_dict


async def period_experiences(
    history: PersonalHistory, *, start: float, end: float
) -> AsyncIterator[AuthorizedExperience]:
    """Page by pinned status and in-window activity, authorizing all dependencies per page."""
    page_size = 8
    offset = 0
    while True:
        async with sqlite_connection_async(history.memory.l2.db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """
                SELECT e.* FROM experiences e JOIN experience_members m USING(experience_id)
                WHERE e.owner_id=? AND e.status='active'
                  AND m.member_type='event' AND m.role!='excluded'
                  AND m.occurred_at>=? AND m.occurred_at<?
                GROUP BY e.experience_id
                ORDER BY e.user_pinned DESC, MAX(m.occurred_at) DESC, e.experience_id
                LIMIT ? OFFSET ?
                """,
                (history.user_id, start, end, page_size, offset),
            )
        # The membership index only finds candidates. L1 remains authoritative for
        # the timestamp, correction state, and permissions of every original.
        matches = await authorized_experiences(
            history,
            [experience_row_to_dict(row) for row in rows],
            include_chapters=True,
            member_filter=lambda event: (
                start <= event["timestamp"] < end and event["correction_status"] == "uncorrected"
            ),
            include_matching_evidence=True,
        )
        for match in matches:
            yield match
        if len(rows) < page_size:
            break
        offset += page_size
