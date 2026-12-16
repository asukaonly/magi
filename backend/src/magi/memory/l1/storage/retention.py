"""Release payloads without losing evidence withdrawal or replay identities."""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
import shutil

from magi_plugin_sdk.storage_ports.event_retention import stored_retirement_digest

from ....core.persistence_errors import PersistenceConflictError
from ...event_contracts import RetentionClass
from .connection import event_connection
from .event_deletion import _soft_delete_event_rows
from .event_mapping import event_record_from_mapping

_MIN_FREE_BYTES = 64 * 1024 * 1024
# Let the bounded request drive unique ID lookups. Fresh databases may
# otherwise scan the entire retention class on every small retirement.
_RETIREMENT_PROBE = """
    SELECT e.* FROM json_each(?) requested
    CROSS JOIN fact_events e ON e.event_id=requested.value
    WHERE e.deleted_at IS NULL AND e.retention_class=?
"""


class SqliteEventRetention:
    """The event owner keeps the smallest viable replay record in the facts table."""

    def __init__(self, path: str) -> None:
        self._path = path

    async def retire_events(self, expected: dict[str, str], *, deleted_at: float) -> int:
        if not expected or len(expected) > 32 or not math.isfinite(deleted_at):
            raise ValueError("Invalid retention batch")
        ids = json.dumps(list(expected))
        async with event_connection(self._path, profile="hot_write") as db:
            await db.execute("BEGIN IMMEDIATE")
            rows = await db.execute_fetchall(_RETIREMENT_PROBE, (ids, int(RetentionClass.COMPRESSIBLE)))
            originals = [event_record_from_mapping(dict(row)) for row in rows]
            if {row.event.event_id: stored_retirement_digest(row) for row in originals} != expected:
                raise PersistenceConflictError("The original changed during retention")
            changed = await _soft_delete_event_rows(db, event_ids=list(expected), deleted_at=deleted_at)
            if changed != len(expected):
                raise PersistenceConflictError("Incomplete retention batch")
            # Session/turn, source keys and direct entity IDs still participate
            # in exact withdrawal. Never retain arbitrary projection metadata.
            markers = []
            for row in originals:
                metadata = row.event.metadata_json or {}
                replay = {
                    key: metadata[key] for key in ("source_object_version", "source_connection_id")
                    if isinstance(metadata.get(key), str)
                }
                markers.append((json.dumps(replay) if replay else None, row.event.event_id))
            await db.executemany(
                """UPDATE fact_events SET content='',media_path=NULL,metadata_json=?
                   WHERE event_id=? AND deleted_at IS NOT NULL""", markers,
            )
            for table in ("l1_event_payload", "l1_source_facets", "l1_event_embedding_state"):
                await db.execute(f"DELETE FROM {table} WHERE event_id IN (SELECT value FROM json_each(?))", (ids,))
            await db.commit()
        return int(changed)

    async def reclaim_retired_space(self) -> int:
        """Prefer page reuse. Compact only substantial fragmentation with room for a rewrite."""
        path = Path(self._path)
        async with event_connection(self._path) as db:
            async def value(pragma: str) -> int:
                (row,) = await db.execute_fetchall(pragma)
                return int(row[0])

            page = await value("PRAGMA page_size")
            free = page * await value("PRAGMA freelist_count")
            size = page * await value("PRAGMA page_count")
            if free < _MIN_FREE_BYTES or free * 5 < size:
                return 0
            available = await asyncio.to_thread(shutil.disk_usage, path.parent)
            if available.free < 2 * size + _MIN_FREE_BYTES:
                return 0
            # Busy readers can prevent a checkpoint. Defer until a later pass.
            await db.execute("PRAGMA busy_timeout=100")
            if await value("PRAGMA wal_checkpoint(TRUNCATE)"):
                return 0
            before = await asyncio.to_thread(path.stat)
            await db.execute("VACUUM")
            if await value("PRAGMA wal_checkpoint(TRUNCATE)"):
                return 0
            after = await asyncio.to_thread(path.stat)
            return max(0, before.st_size - after.st_size)
