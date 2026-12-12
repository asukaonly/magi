"""Source withdrawal safety checks for portable snapshots."""

from __future__ import annotations

import sqlite3

from .errors import MemoryPortabilityError


def require_complete_source_cleanup(connection: sqlite3.Connection) -> None:
    """Keep interrupted withdrawals out of portable backups and readable exports."""
    blocked = connection.execute(
        """
        SELECT EXISTS (SELECT 1 FROM memory_pending_source_redactions)
            OR EXISTS (
                SELECT 1 FROM memory_forget_operations
                WHERE status != 'completed' AND execution_ready = 1
                  AND selector_kind IN ('source_records', 'known_events', 'entity', 'episode', 'time_range')
            )
        """
    ).fetchone()
    if blocked and blocked[0]:
        raise MemoryPortabilityError(
            "operation_in_progress", "Memory withdrawal must finish before export or backup.", status_code=409,
        )
