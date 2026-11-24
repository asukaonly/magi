"""Session-scoped conversational micro-state with short TTL carryover.

Replaces synthetic global energy/stress/mood counters with causal, short-lived
conversational momentum scoped to ``(persona_id, session_id)``.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from magi_plugin_sdk.runtime_paths import get_magi_home

from ..core.sqlite import secure_compact_sqlite, sqlite_connection_async

logger = logging.getLogger(__name__)

SESSION_STATE_TAGS = frozenset({"engaged", "playful", "gentle", "guarded", "focused"})
SESSION_STATE_IDLE_EXPIRY_SECONDS = 1800.0  # 30 minutes
MAX_SESSION_STATE_TTL_TURNS = 3
MAX_SESSION_STATE_REASON_CHARS = 140


@dataclass(frozen=True, slots=True)
class SessionStateShift:
    """Validated conversational momentum shift emitted by post-turn analysis."""

    state_tag: str
    reason: str
    ttl_turns: int = 2


@dataclass(frozen=True, slots=True)
class SessionMicroState:
    """Active short-lived conversational state for one (persona, session)."""

    persona_id: str
    session_id: str
    state_tag: str
    reason: str
    ttl_turns: int
    updated_at: float


def parse_session_state_shift(raw: Any) -> SessionStateShift | None:
    """Parse and validate an untrusted session_state_shift payload."""
    if not isinstance(raw, dict):
        return None
    tag = str(raw.get("state_tag") or "").strip().lower()
    if tag not in SESSION_STATE_TAGS:
        return None
    reason = " ".join(str(raw.get("reason") or "").split()).strip()
    if not reason:
        return None
    try:
        ttl = int(raw.get("ttl_turns", 2))
    except (TypeError, ValueError):
        ttl = 2
    ttl = max(1, min(MAX_SESSION_STATE_TTL_TURNS, ttl))
    return SessionStateShift(
        state_tag=tag,
        reason=reason[:MAX_SESSION_STATE_REASON_CHARS],
        ttl_turns=ttl,
    )


class SessionStateEngine:
    """SQLite-backed store for per-(persona_id, session_id) conversational carryover."""

    def __init__(
        self,
        db_path: str = str(get_magi_home() / "data/memory/emotional_state.db"),
        *,
        persona_id: str = "",
    ) -> None:
        self.db_path = db_path
        self.persona_id = persona_id

    @property
    def _expanded_db_path(self) -> str:
        return str(Path(self.db_path).expanduser())

    async def init(self) -> None:
        """Ensure database parent directory exists; schema is managed by Alembic."""
        Path(self._expanded_db_path).parent.mkdir(parents=True, exist_ok=True)

    async def get_session_state(
        self,
        session_id: str,
        *,
        now: float | None = None,
    ) -> SessionMicroState | None:
        """Return the active micro-state for ``session_id`` or None if absent/expired."""
        sid = str(session_id or "").strip()
        if not sid:
            return None
        current_ts = time.time() if now is None else float(now)
        async with sqlite_connection_async(self._expanded_db_path) as db:
            async with db.execute(
                """
                SELECT state_tag, reason, ttl_turns, updated_at
                FROM session_micro_states
                WHERE persona_id = ? AND session_id = ?
                """,
                (self.persona_id, sid),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None
            state_tag, reason, ttl_turns, updated_at = (
                str(row[0]),
                str(row[1]),
                int(row[2]),
                float(row[3]),
            )
            if (
                ttl_turns <= 0
                or state_tag not in SESSION_STATE_TAGS
                or (current_ts - updated_at) > SESSION_STATE_IDLE_EXPIRY_SECONDS
            ):
                await db.execute(
                    "DELETE FROM session_micro_states WHERE persona_id = ? AND session_id = ?",
                    (self.persona_id, sid),
                )
                await db.commit()
                return None
            return SessionMicroState(
                persona_id=self.persona_id,
                session_id=sid,
                state_tag=state_tag,
                reason=reason,
                ttl_turns=ttl_turns,
                updated_at=updated_at,
            )

    async def apply_turn_outcome(
        self,
        *,
        outcome_id: str,
        user_id: str,
        session_id: str,
        shift: SessionStateShift | None,
        now: float | None = None,
    ) -> bool:
        """Atomically apply or decay a session micro-state with outcome idempotency."""
        if not outcome_id.strip() or not user_id.strip():
            raise ValueError("Session state outcome and user identities are required")
        sid = str(session_id or "").strip()
        if not sid:
            return False
        current_ts = time.time() if now is None else float(now)
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                """
                SELECT 1 FROM persona_outcome_receipts
                WHERE persona_id = ? AND outcome_id = ? AND effect_kind = 'session_state'
                """,
                (self.persona_id, outcome_id),
            ) as cursor:
                if await cursor.fetchone() is not None:
                    return False

            async with db.execute(
                """
                SELECT ttl_turns, updated_at
                FROM session_micro_states
                WHERE persona_id = ? AND session_id = ?
                """,
                (self.persona_id, sid),
            ) as cursor:
                existing_row = await cursor.fetchone()
            existing_updated_at = float(existing_row[1]) if existing_row is not None else None

            if existing_updated_at is not None and current_ts < existing_updated_at:
                # Out-of-order recovery for an older turn must not overwrite or decay newer state.
                pass
            elif shift is not None and shift.state_tag in SESSION_STATE_TAGS and shift.reason.strip():
                ttl = max(1, min(MAX_SESSION_STATE_TTL_TURNS, int(shift.ttl_turns)))
                await db.execute(
                    """
                    INSERT INTO session_micro_states
                        (persona_id, session_id, state_tag, reason, ttl_turns, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(persona_id, session_id) DO UPDATE SET
                        state_tag = excluded.state_tag,
                        reason = excluded.reason,
                        ttl_turns = excluded.ttl_turns,
                        updated_at = excluded.updated_at
                    """,
                    (
                        self.persona_id,
                        sid,
                        shift.state_tag,
                        shift.reason.strip()[:MAX_SESSION_STATE_REASON_CHARS],
                        ttl,
                        current_ts,
                    ),
                )
            elif existing_row is not None:
                remaining = int(existing_row[0]) - 1
                updated_at = float(existing_row[1])
                if remaining <= 0 or (current_ts - updated_at) > SESSION_STATE_IDLE_EXPIRY_SECONDS:
                    await db.execute(
                        "DELETE FROM session_micro_states WHERE persona_id = ? AND session_id = ?",
                        (self.persona_id, sid),
                    )
                else:
                    await db.execute(
                        """
                        UPDATE session_micro_states
                        SET ttl_turns = ?, updated_at = ?
                        WHERE persona_id = ? AND session_id = ?
                        """,
                        (remaining, max(updated_at, current_ts), self.persona_id, sid),
                    )

            await db.execute(
                "INSERT INTO persona_outcome_receipts VALUES (?, ?, 'session_state', ?, ?)",
                (self.persona_id, outcome_id, user_id, current_ts),
            )
            await db.commit()
        return True

    async def clear_session_state(self, session_id: str) -> None:
        """Immediately remove any active micro-state for ``session_id``."""
        sid = str(session_id or "").strip()
        if not sid:
            return
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute(
                "DELETE FROM session_micro_states WHERE persona_id = ? AND session_id = ?",
                (self.persona_id, sid),
            )
            await db.commit()

    async def clear_all(self) -> int:
        """Delete all learned session states and receipts across personas."""
        deleted = 0
        async with sqlite_connection_async(self._expanded_db_path) as db:
            for table_name in (
                "session_micro_states",
                "persona_outcome_receipts",
            ):
                cursor = await db.execute(f"DELETE FROM {table_name}")
                deleted += max(0, int(cursor.rowcount or 0))
            await db.commit()
        await secure_compact_sqlite(self._expanded_db_path)
        logger.info("Cleared all learned session micro-state records")
        return deleted


__all__ = [
    "MAX_SESSION_STATE_REASON_CHARS",
    "MAX_SESSION_STATE_TTL_TURNS",
    "SESSION_STATE_IDLE_EXPIRY_SECONDS",
    "SESSION_STATE_TAGS",
    "SessionMicroState",
    "SessionStateEngine",
    "SessionStateShift",
    "parse_session_state_shift",
]
