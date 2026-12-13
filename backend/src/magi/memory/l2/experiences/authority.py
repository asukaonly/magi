"""Cross-check the entire experience against the requesting reader's original events."""

from __future__ import annotations

from typing import Any
import json

from ....core.sqlite import sqlite_connection_async
from ...personal_history import PersonalHistory, history_event
from .curation import CurationStore, unavailable


def evidence(event: dict[str, Any]) -> dict[str, Any]:
    brief = history_event(event)
    return {
        "event_id": event["event_id"],
        "timestamp": event["timestamp"],
        "source": event["source"],
        "content_preview": brief["title"] or brief["summary"],
    }


async def authorized(history: PersonalHistory, refs: list[str]) -> dict[str, dict[str, Any]]:
    if not refs:
        raise unavailable()
    by_id = {row["event_id"]: row for row in await history.originals(refs)}
    if set(refs) != by_id.keys():
        raise unavailable()
    return by_id


async def search_experiences(
    memory: Any, *, query: str, limit: int, user_id: str, event_ids: list[str], client_id: str
) -> list[dict[str, Any]]:
    path = getattr(getattr(memory, "l2", None), "db_path", None)
    if not path or limit <= 0:
        return []
    history = PersonalHistory(memory, user_id=user_id, client_id=client_id)
    async with sqlite_connection_async(path) as db:
        rows = await db.execute_fetchall(
            """
            SELECT e.experience_id,e.time_start,e.time_end,e.user_label,e.source_event_count,
                json_group_array(m.member_id) AS refs
            FROM experiences e JOIN experience_members m USING(experience_id)
            WHERE owner_id=? AND status='active' AND member_type='event' AND role!='excluded'
                AND ((?!='' AND (instr(lower(user_label),lower(?)) OR instr(lower(user_note),lower(?))))
                OR e.experience_id IN (SELECT experience_id FROM experience_members
                  WHERE member_type='event' AND role!='excluded' AND member_id IN (SELECT value FROM json_each(?))))
            GROUP BY e.experience_id ORDER BY e.user_pinned DESC,e.time_end DESC,e.experience_id LIMIT ?
        """,
            (user_id, query, query, query, json.dumps(event_ids), limit),
        )
    if not rows:
        return []
    groups = [json.loads(row["refs"]) for row in rows]
    originals = {
        row["event_id"]: row
        for row in await history.originals([key for group in groups for key in group])
    }
    result = []
    async with sqlite_connection_async(path) as db:
        for row, keys in zip(rows, groups, strict=True):
            if len(keys) != row["source_event_count"] or not set(keys) <= originals.keys():
                continue
            current = await CurationStore(path, user_id).snapshot(db, row["experience_id"])
            if set(current["source_event_ids"]) != set(keys):
                continue
            result.append(
                {
                    "experience_id": row["experience_id"],
                    "title": current["user_label"]
                    or evidence(originals[keys[0]])["content_preview"],
                    "time_start": current["time_start"],
                    "time_end": current["time_end"],
                }
            )
    return result
