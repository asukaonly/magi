"""Resolve chat keeps to the owner's exact projected original, never client text."""

from __future__ import annotations

from zoneinfo import ZoneInfo

from ...memory.l2.experiences.curation import unavailable
from ...memory.l2.experiences.keeps import KeepStore
from ...memory.personal_history import PersonalHistory
from .selection import candidate


async def chat_keep(
    history: PersonalHistory, *, session_id: str, message_id: str, keep: bool | None
) -> bool:
    row = await history.sent_message(session_id, message_id)
    if row is None:
        raise unavailable()
    if keep and not candidate(
        row,
        owner=history.user_id,
        zone=ZoneInfo("UTC"),
        include_chat=False,
        saved=True,
        experience_id=None,
    ):
        raise unavailable()
    return await KeepStore(history.memory.memory_db_path, history.user_id).apply(
        row["event_id"], row["timestamp"], keep
    )
