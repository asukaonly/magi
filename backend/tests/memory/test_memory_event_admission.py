"""A missing replay identity must never stand in for another occurrence."""

from __future__ import annotations

from dataclasses import replace

import aiosqlite
import pytest

from _shared.memory_events import projected_event
from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from magi.memory.source_event_governance import (
    memory_event_source_references,
    tombstone_source_event_ids,
    upsert_source_turn_cutoffs,
)
from magi.memory.unified_store import MemoryStoreTuning


@pytest.fixture
async def memory(tmp_path):
    await apply_memory_shared_schema(str(tmp_path / "memory.db"))
    store = build_memory_store(
        l1_db_path=str(tmp_path / "l1.db"), memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memories"),
        tuning=MemoryStoreTuning(
            enable_l1_vectors=False, enable_l2_vectors=False, enable_l3_vectors=False,
            enable_l4_vectors=False, enable_l3_llm_summary=False, async_embeddings=False,
        ),
    )
    await store.initialize(start_workers=False)
    try:
        yield store
    finally:
        await store.shutdown()


def _original(key: str, *, when: float = 100):
    return projected_event(
        event_type="SOURCE_EVENT", source="activities", author_type="external",
        event_id=key, source_item_id=key, user_id="owner", content="Morning walk", timestamp=when,
    )


@pytest.mark.asyncio
async def test_tombstone_for_a_literal_key_only_blocks_the_matching_occurrence(memory):
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await tombstone_source_event_ids(db, event_ids=["None"], reason="user", created_at=200)
        await db.commit()
    forbidden = _original("None")
    assert (await memory.ingest_event(forbidden))["skipped"]
    assert await memory.governed_l1_event_rejection_reason(forbidden) == "source_reference"
    first, second = _original("direct"), _original("projected")
    assert (await memory.ingest_event(first))["l1_written"]
    assert await memory.store_governed_l1_event(second) == second.event_id
    assert "None" not in memory_event_source_references(first)
    assert await memory.l1.count_events() == 2


@pytest.mark.asyncio
async def test_late_event_without_a_turn_never_creates_a_shared_time_range_block(memory):
    await memory.forget_time_range_memory(start=90, end=110, delete_l1_events=True)
    assert (await memory.ingest_event(_original("direct")))["skip_reason"] == "time_range_forgotten"
    assert await memory.store_governed_l1_event(_original("derived")) is None
    assert (await memory.ingest_event(_original("later", when=120)))["l1_written"]
    async with aiosqlite.connect(memory.memory_db_path) as db:
        rows = await db.execute_fetchall("SELECT DISTINCT event_id FROM memory_projection_blocks")
    assert {row[0] for row in rows} == {"direct", "derived"}


@pytest.mark.asyncio
async def test_turn_cutoff_requires_a_provably_later_acceptance(memory):
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await upsert_source_turn_cutoffs(db, turn_ids=["t"], cutoff_at=150, reason="user")
        await db.commit()
    original = replace(_original("source"), turn_id="t")
    for when in (149, 150, float("nan"), float("inf")):
        blocked = replace(original, created_at=when)
        assert await memory.governed_l1_event_rejection_reason(blocked) == "source_reference"
        assert (await memory.ingest_event(blocked))["skipped"]
    assert (await memory.ingest_event(replace(original, created_at=151)))["l1_written"]
