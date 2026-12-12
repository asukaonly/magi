"""Finish cross-database redactions enqueued by shared-memory migrations."""

from __future__ import annotations

import time
from typing import Any

from ...core.sqlite import sqlite_connection_async
from ..source_event_governance import (
    plugin_object_identity,
    source_revision_identity,
    tombstone_source_event_ids,
)
from .cleanup import ForgetLayerCleanup
from .references import stored_revision_identity


async def repair_withdrawn_sources(host: Any) -> None:
    """Persist stable replay barriers before removing any recoverable old copies."""
    if host.l1 is None:
        return
    cleanup = ForgetLayerCleanup(host)
    while True:
        async with sqlite_connection_async(host.memory_db_path) as db:
            rows = await db.execute_fetchall(
                "SELECT event_id, block_source_item FROM memory_pending_source_redactions ORDER BY event_id LIMIT 100"
            )
        if not rows:
            return

        policy = {str(row[0]): bool(row[1]) for row in rows}
        events = await host.l1.get_raw_event_source_identities(list(policy))
        barriers: set[str] = set()
        withdrawn: set[str] = set()
        if host.external_source_revisions is not None:
            # Retention may already have removed L1 while a receipt still
            # identifies the original object and version in the journal.
            for event_id, item, version in await host.external_source_revisions(list(policy)):
                if policy[event_id]:
                    barriers.add(item)
                barriers.add(source_revision_identity(item, version))
                withdrawn.add(event_id)
        for event_id, identity in events.items():
            item = str(identity.get("source_item_id") or "")
            if not plugin_object_identity(item):
                continue
            if policy[event_id]:
                barriers.add(item)
            if event_id not in withdrawn:
                revision = await stored_revision_identity(host.l1, event_id, item, identity)
                if revision:
                    barriers.add(revision)
            # A pending operation that has not yet hidden its L1 row owns
            # this step during normal resumption, after derivative cleanup.
            if identity["was_active"]:
                withdrawn.discard(event_id)
            else:
                withdrawn.add(event_id)

        async with sqlite_connection_async(host.memory_db_path) as db:
            await tombstone_source_event_ids(
                db, event_ids=barriers, reason="source_revision_withdrawal", created_at=time.time(),
            )
            await db.commit()
        if withdrawn:
            event_ids = sorted(withdrawn)
            if host.external_derivation_cleanup is not None:
                await host.external_derivation_cleanup(event_ids)
            await cleanup.discard_source_copies("known_events", event_ids)
        async with sqlite_connection_async(host.memory_db_path) as db:
            await db.executemany(
                "DELETE FROM memory_pending_source_redactions WHERE event_id = ?",
                [(event_id,) for event_id in policy],
            )
            await db.commit()
