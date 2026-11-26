from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from _shared.db_schema import apply_chain_schema
from magi.core.sqlite import sqlite_connection_async
from magi.memory.l2.assertions.assertion_rekey_coordinator import (
    AssertionEntityRekeyCoordinator,
)
from magi.memory.l2.assertions.support import assertion_evidence_records
from magi.memory.l2.corrections.fingerprints import relationship_triple_id
from magi.memory.l2.graph.relationship_rekey_coordinator import (
    RelationshipIdentityRekeyCoordinator,
)
from magi.memory.l2.store import L2CognitionStore


async def _store(tmp_path: Path) -> L2CognitionStore:
    db_path = str(tmp_path / "memory.db")
    apply_chain_schema("memory_shared", db_path)
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()
    return store


async def _relationship(store: L2CognitionStore) -> str:
    return await store.upsert_knowledge_edge(
        subject_id="user:self",
        subject_type="user",
        predicate="LIKES",
        object_id="food:temporary",
        object_type="food",
        evidence_event_ids=["event-1"],
        confidence=0.9,
        observed_at=time.time(),
        source_type="chat",
    )


async def _assertion(
    store: L2CognitionStore, *, entity_id: str = "person:temporary", events: list[str] | None = None,
) -> str:
    now = time.time()
    return await store.upsert_assertion_candidate(
        {
            "entity_id": entity_id,
            "entity_type": "person",
            "trait_family": "preference_profile",
            "trait_name": "food.preference",
            "trait_value": "ramen",
            "confidence_score": 0.9,
            "evidence_events": ["event-1"] if events is None else events,
            "volatility_index": 0.2,
            "source_domain": "chat",
            "inference_depth": "direct",
            "validation_state": "corroborated",
            "first_inferred_at": now,
            "last_validated_at": now,
            "temporal_scope": "persistent",
        }
    )


@pytest.mark.asyncio
async def test_identity_rekey_coordinators_require_caller_owned_transactions(
    tmp_path: Path,
) -> None:
    store = await _store(tmp_path)

    async with sqlite_connection_async(store.db_path) as db:
        with pytest.raises(RuntimeError, match="Relationship identity rekey"):
            await RelationshipIdentityRekeyCoordinator(db).rekey(
                source_triple_id="missing",
                subject_id="user:self",
                predicate="LIKES",
                object_id="food:canonical",
                now=time.time(),
            )
        with pytest.raises(RuntimeError, match="Assertion identity rekey"):
            await AssertionEntityRekeyCoordinator(db).rekey(
                source_entity_id="person:temporary",
                target_entity_id="person:canonical",
                now=time.time(),
            )


@pytest.mark.asyncio
async def test_relationship_rekey_rolls_back_and_retries_idempotently(
    tmp_path: Path,
) -> None:
    store = await _store(tmp_path)
    source_id = await _relationship(store)
    target_id = relationship_triple_id(
        subject_id="user:self",
        predicate="LIKES",
        object_id="food:canonical",
        scope_key_value="global",
    )

    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        await RelationshipIdentityRekeyCoordinator(db).rekey(
            source_triple_id=source_id,
            subject_id="user:self",
            predicate="LIKES",
            object_id="food:canonical",
            now=time.time(),
        )
        await db.rollback()

    assert await store.get_relationship(triple_id=source_id) is not None
    assert await store.get_relationship(triple_id=target_id) is None

    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        first = await RelationshipIdentityRekeyCoordinator(db).rekey(
            source_triple_id=source_id,
            subject_id="user:self",
            predicate="LIKES",
            object_id="food:canonical",
            now=time.time(),
        )
        await db.commit()
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        repeated = await RelationshipIdentityRekeyCoordinator(db).rekey(
            source_triple_id=target_id,
            subject_id="user:self",
            predicate="LIKES",
            object_id="food:canonical",
            now=time.time(),
        )
        await db.commit()
        async with db.execute(
            "SELECT triple_id, evidence_event_ids FROM knowledge_graph WHERE triple_id = ?",
            (target_id,),
        ) as cursor:
            row = await cursor.fetchone()
        async with db.execute(
            "SELECT COUNT(*) FROM knowledge_graph WHERE subject_id = ? AND predicate = ?",
            ("user:self", "LIKES"),
        ) as cursor:
            count = int((await cursor.fetchone())[0])

    assert first.triple_id == target_id
    assert repeated.triple_id == target_id
    assert row is not None
    assert json.loads(str(row[1])) == ["event-1"]
    assert count == 1


@pytest.mark.asyncio
async def test_assertion_rekey_rolls_back_and_retries_idempotently(
    tmp_path: Path,
) -> None:
    store = await _store(tmp_path)
    assertion_id = await _assertion(store)

    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        await AssertionEntityRekeyCoordinator(db).rekey(
            source_entity_id="person:temporary",
            target_entity_id="person:canonical",
            now=time.time(),
        )
        await db.rollback()

    original = await store.get_tom_assertion(assertion_id=assertion_id)
    assert original is not None
    assert original["entity_id"] == "person:temporary"

    for _ in range(2):
        async with sqlite_connection_async(store.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            await AssertionEntityRekeyCoordinator(db).rekey(
                source_entity_id="person:temporary",
                target_entity_id="person:canonical",
                now=time.time(),
            )
            await db.commit()

    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT entity_id, evidence_events
            FROM tom_trait_assertions
            WHERE assertion_id = ?
            """,
            (assertion_id,),
        ) as cursor:
            row = await cursor.fetchone()
        async with db.execute(
            "SELECT COUNT(*) FROM tom_trait_assertions WHERE entity_id = ?",
            ("person:canonical",),
        ) as cursor:
            count = int((await cursor.fetchone())[0])

    assert row is not None
    assert row[0] == "person:canonical"
    assert json.loads(str(row[1])) == ["event-1"]
    assert count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("collision", [False, True], ids=["renamed-entity", "same-preference"])
async def test_assertion_rekey_preserves_out_of_snapshot_support(tmp_path: Path, collision: bool) -> None:
    store = await _store(tmp_path)
    event_ids = [f"event-{i:03}" for i in range(100)]
    await _assertion(store, events=event_ids[:75] if collision else event_ids)
    if collision:
        # Both rows have 75 observations, with 50 in common.
        await _assertion(store, entity_id="person:canonical", events=event_ids[25:])
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        await AssertionEntityRekeyCoordinator(db).rekey(
            source_entity_id="person:temporary", target_entity_id="person:canonical", now=time.time(),
        )
        await db.commit()
    current = await store.list_current_assertions(entity_id="person:canonical")
    assert len(current) == 1
    winner = current[0]["assertion_id"]
    assert len(current[0]["evidence_events"]) == 50
    removed = next(event for event in event_ids if event not in current[0]["evidence_events"])
    async with sqlite_connection_async(store.db_path) as db:
        before = await assertion_evidence_records(db, [winner])
        assert {e.event_id for e in before[winner]} == set(event_ids)
    await store.forget_source_events([removed], reason="user_delete_event")
    async with sqlite_connection_async(store.db_path) as db:
        after = await assertion_evidence_records(db, [winner])
        assert {e.event_id for e in after[winner] if e.support_withdrawn_at is None} == set(event_ids) - {removed}


@pytest.mark.asyncio
async def test_competing_relationship_rekeys_converge_after_write_lock(
    tmp_path: Path,
) -> None:
    store = await _store(tmp_path)
    source_id = await _relationship(store)
    target_id = relationship_triple_id(
        subject_id="user:self",
        predicate="LIKES",
        object_id="food:canonical",
        scope_key_value="global",
    )
    contender_started = asyncio.Event()

    async with sqlite_connection_async(store.db_path) as owner:
        await owner.execute("BEGIN IMMEDIATE")
        owner_result = await RelationshipIdentityRekeyCoordinator(owner).rekey(
            source_triple_id=source_id,
            subject_id="user:self",
            predicate="LIKES",
            object_id="food:canonical",
            now=time.time(),
        )

        async def contend() -> object:
            async with sqlite_connection_async(store.db_path) as contender:
                contender_started.set()
                await contender.execute("BEGIN IMMEDIATE")
                try:
                    return await RelationshipIdentityRekeyCoordinator(contender).rekey(
                        source_triple_id=source_id,
                        subject_id="user:self",
                        predicate="LIKES",
                        object_id="food:canonical",
                        now=time.time(),
                    )
                finally:
                    await contender.commit()

        contender_task = asyncio.create_task(contend())
        await contender_started.wait()
        await owner.commit()
        contender_result = await contender_task

    assert owner_result.triple_id == target_id
    assert getattr(contender_result, "triple_id") is None
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM knowledge_graph WHERE triple_id = ?",
            (target_id,),
        ) as cursor:
            assert int((await cursor.fetchone())[0]) == 1
