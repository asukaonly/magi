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
    ids = await history.memory.l1.list_active_event_ids_by_chat_message(
        user_id=history.user_id, session_id=session_id, message_id=message_id, limit=2
    )
    if len(ids) != 1:
        raise unavailable()
    rows = await history.originals(ids)
    if len(rows) != 1:
        raise unavailable()
    row = rows[0]
    if (
        row["source"] != "chat"
        or row["author_type"] != "user"
        or row.get("source_item_id") != message_id
        or row.get("session_id") != session_id
        or row.get("event_type") != "UserMessage"
    ):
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
