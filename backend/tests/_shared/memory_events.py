"""Build an explicit memory occurrence through the production routing contract."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

import aiosqlite

from magi.events.domain_payloads import TaskContext
from magi.events.events import Event, EventLevel
from magi.memory.event_contracts import MemoryEvent, project_memory_event


def projected_event(
    *,
    event_type: str,
    source: str,
    author_type: str,
    content: str,
    content_type: str = "text",
    event_id: str | None = None,
    correlation_id: str | None = None,
    timestamp: float | None = None,
    level: EventLevel = EventLevel.INFO,
    user_id: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    task_id: str | None = None,
    source_item_id: str | None = None,
    idempotency_key: str | None = None,
    metadata_json: dict[str, Any] | None = None,
) -> MemoryEvent:
    """Specify provenance directly when testing consumers downstream of projection."""
    occurrence = Event(
        type=event_type, data=None, event_id=event_id, correlation_id=correlation_id,
        timestamp=time.time() if timestamp is None else timestamp, source=source, level=level,
    )
    return project_memory_event(
        occurrence, TaskContext(session_id, turn_id, task_id, user_id), event_type=event_type,
        content=content, author_type=author_type, content_type=content_type,
        source_item_id=source_item_id, idempotency_key=idempotency_key, metadata_json=metadata_json,
    )


async def correct_original(db_path: str | Path, event_id: str) -> None:
    """Persist the current correction and its evidence relation in the shared schema."""
    async with aiosqlite.connect(db_path) as db:
        await db.execute("""INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES(?,?,'u','assertion','target','slot','fp','record_error','{}','new',1)""",
                         ("fix-" + event_id, "req-" + event_id))
        await db.execute("""INSERT INTO memory_correction_evidence_events(
            correction_id,event_id,target_kind,created_at) VALUES(?,?,'assertion',1)""",
                         ("fix-" + event_id, event_id))
        await db.commit()
