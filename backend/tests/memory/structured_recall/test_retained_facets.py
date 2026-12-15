"""Structured aggregates include retained observations only after governance."""

from __future__ import annotations

import time

import pytest

from magi.memory.archives.progress import ArchiveScan
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.asyncio
async def test_aggregate_observer_sees_authorized_active_shadow_free_matches_only(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        now = time.time()
        await store.l1.store(_event("active", content="A page", timestamp=now))
        template = await store.l1.get_event("active")
        for key in ("active", "excluded", "first", "second"):
            await store._archive_l1_event(
                {**template, "event_id": key, "timestamp": now - 100 * 86400},
                archived_at=now,
            )
        seen = []
        result = await store.archives.search(
            layer="l1", limit=1,
            accept_l1=lambda row: row["event_id"] != "excluded",
            scan=ArchiveScan(
                scope=b"facet-test", bounded=True, active_states=store.l1.get_raw_event_active_states,
                observe_l1=lambda record: seen.append(record.record_id),
            ),
        )
        assert sorted(seen) == ["first", "second"]
        assert not result.partial and len(result.items) == 1 and result.total == 2
    finally:
        await store.shutdown()
