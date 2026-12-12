"""Retire derivative recall previews without changing transcript ownership."""

from __future__ import annotations

import json
from typing import Any

from magi_chat_storage.relational import AsyncChatConnection


def channel_content(content: dict[str, Any]) -> dict[str, Any]:
    """Channel deliveries must never carry internal evidence previews."""
    payload = content.get("message_payload")
    if not isinstance(payload, dict):
        return content
    safe = dict(payload)
    safe.pop("recalled_memories", None)
    safe.pop("recalled_memory_summary", None)
    safe.pop("_recall_snapshot_pruned", None)
    return {**content, "message_payload": safe}


def _references(item: object, event_ids: set[str]) -> bool:
    if not isinstance(item, dict):
        return False
    record = item.get("record_ref")
    if isinstance(record, dict) and record.get("kind") == "event" and str(record.get("id")) in event_ids:
        return True
    kind, _, key = str(item.get("feedback_ref") or "").partition(":")
    if kind == "event" and key in event_ids:
        return True
    evidence = item.get("evidence_event_ids")
    return isinstance(evidence, list) and any(
        isinstance(event, str) and event in event_ids for event in evidence
    )


def _retire(raw: str, *, nested: bool, event_ids: set[str]) -> str | None:
    outer = json.loads(raw)
    if not isinstance(outer, dict):
        return None
    payload = outer.get("message_payload") if nested else outer
    if not isinstance(payload, dict):
        return None
    items = payload.get("recalled_memories")
    if not isinstance(items, list):
        return None
    kept = [item for item in items if not _references(item, event_ids)]
    if len(kept) == len(items):
        return None
    if kept:
        payload["recalled_memories"] = kept
        # The original answer can still quote a removed source.
        if not nested:
            payload["_recall_snapshot_pruned"] = True
    else:
        payload.pop("recalled_memories")
        payload.pop("_recall_snapshot_pruned", None)
    payload.pop("recalled_memory_summary", None)
    return json.dumps(outer, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


# The database owner serializes mutations. Keyset pages bound the number of
# payloads decoded at once and do not move when citation fields are removed.
_COPIES = (
    (
        False,
        """SELECT message_id, payload_json FROM chat_messages
           WHERE message_id > ? AND INSTR(payload_json, 'recalled_memories') > 0
           ORDER BY message_id LIMIT 128""",
        "UPDATE chat_messages SET payload_json = ? WHERE message_id = ?",
    ),
    (
        True,
        """SELECT delivery_id, content_json FROM chat_outbound_deliveries
           WHERE delivery_id > ? AND INSTR(content_json, 'recalled_memories') > 0
           ORDER BY delivery_id LIMIT 128""",
        "UPDATE chat_outbound_deliveries SET content_json = ? WHERE delivery_id = ?",
    ),
)


async def retire_recall_citations(db: AsyncChatConnection, event_ids: set[str]) -> int:
    """Remove all matching event references, including multi-source findings."""
    changed = 0
    for nested, select_rows, update_row in _COPIES:
        after = ""
        while rows := await db.execute_fetchall(select_rows, (after,)):
            updates = []
            for row in rows:
                after = str(row[0])
                updated = _retire(row[1], nested=nested, event_ids=event_ids)
                if updated is not None:
                    updates.append((updated, after))
            if updates:
                await db.executemany(update_row, updates)
                changed += len(updates)
    return changed
