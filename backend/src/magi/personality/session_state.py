"""Session-scoped conversational micro-state with short TTL carryover.

Replaces synthetic global energy/stress/mood counters with causal, short-lived
conversational momentum scoped to ``(persona_id, session_id)``.
"""

from __future__ import annotations

import asyncio

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiosqlite

from magi_plugin_sdk.runtime_paths import get_magi_home

from ..memory.source_event_governance import chat_session_source_reference
from .source_evidence import persona_source_refs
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


@dataclass(frozen=True, slots=True)
class SessionStateOutcome:
    outcome_id: str
    user_id: str
    session_id: str
    accepted_at: float
    shift: SessionStateShift | None
    source_turn_id: str = ""
    source_event_ids: tuple[str, ...] = ()


async def forget_session_state_sources(db_path: Path, references: tuple[str, ...]) -> None:
    if not references or not await asyncio.to_thread(db_path.is_file):
        return
    refs = json.dumps(references)
    async with sqlite_connection_async(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "DELETE FROM session_micro_states WHERE session_ref IN (SELECT value FROM json_each(?))",
            (refs,),
        )
        await db.execute(
            """UPDATE session_micro_states SET state_tag='', reason='', ttl_turns=0, reason_refs_json='[]'
               WHERE EXISTS (SELECT 1 FROM json_each(reason_refs_json)
                             WHERE value IN (SELECT value FROM json_each(?)))""", (refs,),
        )
        await db.commit()
    await secure_compact_sqlite(db_path)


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
                SELECT state_tag, reason, ttl_turns, updated_at, last_outcome_id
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
            if ttl_turns <= 0:
                return None
            if (
                state_tag not in SESSION_STATE_TAGS
                or (current_ts - updated_at) > SESSION_STATE_IDLE_EXPIRY_SECONDS
            ):
                await db.execute(
                    """UPDATE session_micro_states SET state_tag='', reason='', ttl_turns=0, reason_refs_json='[]'
                       WHERE persona_id=? AND session_id=? AND updated_at=? AND last_outcome_id=?""",
                    (self.persona_id, sid, updated_at, row[4]),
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
        source_turn_id: str = "",
        source_event_ids: tuple[str, ...] = (),
    ) -> bool:
        turn = SessionStateOutcome(outcome_id, user_id, session_id, time.time() if now is None else now,
                                   shift, source_turn_id, source_event_ids)
        return await self.apply_batch((turn,))

    async def apply_batch(self, turns: tuple[SessionStateOutcome, ...]) -> bool:
        """Publish the final state and effect receipts of an accepted batch atomically."""
        if not turns:
            return False
        updated = False
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            for turn in sorted(turns, key=lambda item: (item.accepted_at, item.outcome_id)):
                updated = await self._apply(db, turn) or updated
            await db.commit()
        return updated

    async def _apply(self, db: aiosqlite.Connection, turn: SessionStateOutcome) -> bool:
        if not turn.outcome_id.strip() or not turn.user_id.strip():
            raise ValueError("Session state outcome and user identities are required")
        if not turn.session_id.strip():
            return False
        receipt = await db.execute(
            """INSERT INTO persona_outcome_receipts VALUES (?, ?, 'session_state', ?, ?)
               ON CONFLICT(persona_id, outcome_id, effect_kind) DO NOTHING""",
            (self.persona_id, turn.outcome_id, turn.user_id, turn.accepted_at),
        )
        if not receipt.rowcount:
            return False
        rows = await db.execute_fetchall(
            """SELECT state_tag, reason, ttl_turns, updated_at, last_outcome_id, reason_refs_json
               FROM session_micro_states WHERE persona_id=? AND session_id=?""",
            (self.persona_id, turn.session_id),
        )
        previous = rows[0] if rows else None
        if previous and (turn.accepted_at, turn.outcome_id) <= (previous["updated_at"], previous["last_outcome_id"]):
            return False
        tag, reason, ttl, refs = "", "", 0, "[]"
        shift = turn.shift
        if shift and shift.state_tag in SESSION_STATE_TAGS and shift.reason.strip():
            tag = shift.state_tag
            reason = shift.reason.strip()[:MAX_SESSION_STATE_REASON_CHARS]
            ttl = max(1, min(MAX_SESSION_STATE_TTL_TURNS, shift.ttl_turns))
            refs = json.dumps(persona_source_refs(turn.user_id, turn.session_id,
                              turn.source_turn_id or turn.outcome_id, turn.source_event_ids))
        elif previous and previous["ttl_turns"] > 1 and turn.accepted_at - previous["updated_at"] <= SESSION_STATE_IDLE_EXPIRY_SECONDS:
            tag, reason, ttl, refs = previous["state_tag"], previous["reason"], previous["ttl_turns"] - 1, previous["reason_refs_json"]
        await db.execute(
            """INSERT INTO session_micro_states
               (persona_id, session_id, state_tag, reason, ttl_turns, updated_at, last_outcome_id, session_ref, reason_refs_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(persona_id, session_id) DO UPDATE SET state_tag=excluded.state_tag,
                 reason=excluded.reason, ttl_turns=excluded.ttl_turns, updated_at=excluded.updated_at,
                 last_outcome_id=excluded.last_outcome_id, session_ref=excluded.session_ref,
                 reason_refs_json=excluded.reason_refs_json""",
            (self.persona_id, turn.session_id, tag, reason, ttl, turn.accepted_at, turn.outcome_id,
             chat_session_source_reference(user_id=turn.user_id, session_id=turn.session_id), refs),
        )
        return True

    async def clear_session_state(self, session_id: str) -> None:
        """Immediately remove any active micro-state for ``session_id``."""
        sid = str(session_id or "").strip()
        if not sid:
            return
        async with sqlite_connection_async(self._expanded_db_path) as db:
            await db.execute(
                """UPDATE session_micro_states SET reason='', state_tag='', ttl_turns=0, reason_refs_json='[]'
                   WHERE persona_id=? AND session_id=?""",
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
