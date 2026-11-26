"""Unit tests for L2 knowledge-graph write helpers (Phase 1 evidence-aware)."""

from __future__ import annotations

import json
import time

import aiosqlite
import pytest

from _shared.context_scope import context_scope
from magi.memory.context_scope import ContextScopeError
from magi.memory.evidence import EvidenceClass
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.l2.store import L2CognitionStore


@pytest.mark.asyncio
async def test_upsert_knowledge_edge_update_preserves_existing_class_when_new_is_none(
    l2_store_with_schema,
):
    """When an edge is re-observed without a new evidence_class, the existing
    value must not be overwritten with NULL."""
    store = l2_store_with_schema
    now = time.time()
    # First write: class set.
    await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="LIKES",
        object_id="topic:rust",
        object_type="topic",
        evidence_event_ids=["evt_1"],
        confidence=0.5,
        observed_at=now,
        source_type="conversation",
        evidence_class=EvidenceClass.USER_SELF_REPORT.label,
    )
    before = (await store.batch_get_relationships(entity_ids=["user:u1"]))["user:u1"]
    assert len(before) == 1
    assert before[0]["evidence_class"] == EvidenceClass.USER_SELF_REPORT.label
    assert before[0]["evidence_event_ids"] == ["evt_1"]
    # Second write: no class supplied.
    await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="LIKES",
        object_id="topic:rust",
        object_type="topic",
        evidence_event_ids=["evt_2"],
        confidence=0.5,
        observed_at=now + 1.0,
        source_type="conversation",
        evidence_class=None,
    )
    edges = await store.batch_get_relationships(entity_ids=["user:u1"])
    rows = edges["user:u1"]
    assert len(rows) == 1
    assert rows[0]["evidence_class"] == EvidenceClass.USER_SELF_REPORT.label

    assert rows[0]["triple_id"] == before[0]["triple_id"]
    assert set(rows[0]["evidence_event_ids"]) == {"evt_1", "evt_2"}


@pytest.mark.asyncio
async def test_upsert_knowledge_edges_batch_persists_evidence_class(
    l2_store_with_schema,
):
    """The batch variant must also forward evidence_class from each candidate."""
    store = l2_store_with_schema
    now = time.time()
    await store.upsert_knowledge_edges(
        [
            dict(
                subject_id="user:u1",
                subject_type="person",
                predicate="LIKES",
                object_id="topic:rust",
                object_type="topic",
                evidence_event_ids=["evt_1"],
                confidence=1.0,
                observed_at=now,
                source_type="conversation",
                evidence_class=EvidenceClass.USER_SELF_REPORT.label,
            ),
            dict(
                subject_id="user:u1",
                subject_type="person",
                predicate="INTERESTED_IN",
                object_id="organization:acme",
                object_type="organization",
                evidence_event_ids=["evt_2"],
                confidence=0.9,
                observed_at=now,
                source_type="chrome_history",
                evidence_class=EvidenceClass.EXTERNAL_OBSERVATION.label,
            ),
        ]
    )
    edges = await store.batch_get_relationships(entity_ids=["user:u1"])
    rows = edges["user:u1"]
    by_predicate = {row["predicate"]: row for row in rows}
    assert by_predicate["LIKES"]["evidence_class"] == EvidenceClass.USER_SELF_REPORT.label
    assert (
        by_predicate["INTERESTED_IN"]["evidence_class"] == EvidenceClass.EXTERNAL_OBSERVATION.label
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("invalid_scope", ["project-a", [], False])
async def test_upsert_knowledge_edge_rejects_non_object_scope(
    l2_store_with_schema,
    invalid_scope,
    batch,
) -> None:
    store = l2_store_with_schema

    candidate = dict(
        subject_id="user:u1",
        subject_type="person",
        predicate="LIKES",
        object_id="topic:rust",
        object_type="topic",
        evidence_event_ids=["invalid-event"],
        confidence=1.0,
        observed_at=time.time(),
        source_type="conversation",
        scope=invalid_scope,
    )
    with pytest.raises(ContextScopeError):
        if batch:
            await store.upsert_knowledge_edges([candidate])
        else:
            await store.upsert_knowledge_edge(**candidate)
    from magi.core.sqlite import sqlite_connection_async

    async with sqlite_connection_async(store.db_path) as db:
        assert (await (await db.execute("SELECT COUNT(*) FROM knowledge_graph")).fetchone())[0] == 0


@pytest.mark.asyncio
async def test_same_relationship_keeps_distinct_rows_in_distinct_projects(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    now = time.time()

    first_id = await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="LIKES",
        object_id="topic:rust",
        object_type="topic",
        evidence_event_ids=["evt_project_a"],
        confidence=1.0,
        observed_at=now,
        source_type="conversation",
        scope=context_scope(project="project-a"),
    )
    second_id = await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="LIKES",
        object_id="topic:rust",
        object_type="topic",
        evidence_event_ids=["evt_project_b"],
        confidence=1.0,
        observed_at=now + 1,
        source_type="conversation",
        scope=context_scope(project="project-b"),
    )

    first = await store.get_relationship(triple_id=first_id)
    second = await store.get_relationship(triple_id=second_id)
    assert first_id != second_id
    assert first is not None and first["scope"] == context_scope(project="project-a")
    assert second is not None and second["scope"] == context_scope(project="project-b")
    assert first["status"] == second["status"] == "active"


@pytest.mark.asyncio
async def test_exclusive_relationship_conflicts_stay_inside_one_project(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    now = time.time()

    project_a_old = await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="CURRENT_LIVES_IN",
        object_id="place:shanghai",
        object_type="place",
        evidence_event_ids=["evt_a_shanghai"],
        confidence=1.0,
        observed_at=now,
        source_type="conversation",
        scope=context_scope(project="project-a"),
    )
    project_b_current = await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="CURRENT_LIVES_IN",
        object_id="place:beijing",
        object_type="place",
        evidence_event_ids=["evt_b_beijing"],
        confidence=1.0,
        observed_at=now + 1,
        source_type="conversation",
        scope=context_scope(project="project-b"),
    )
    project_a_current = await store.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="person",
        predicate="CURRENT_LIVES_IN",
        object_id="place:beijing",
        object_type="place",
        evidence_event_ids=["evt_a_beijing"],
        confidence=1.0,
        observed_at=now + 2,
        source_type="conversation",
        scope=context_scope(project="project-a"),
    )

    old = await store.get_relationship(triple_id=project_a_old)
    other_project = await store.get_relationship(triple_id=project_b_current)
    current = await store.get_relationship(triple_id=project_a_current)
    assert old is not None and old["status"] == "deprecated"
    assert other_project is not None and other_project["status"] == "active"
    assert current is not None and current["status"] == "active"


@pytest.mark.asyncio
async def test_raw_relationship_snapshot_keeps_support_beyond_display_limit(l2_store_with_schema):
    store = l2_store_with_schema
    event_ids = [f"raw-event-{index:02}" for index in range(60)]
    edge_id = await store.upsert_knowledge_edge(
        subject_id="user:reader",
        subject_type="user",
        predicate="LIKES",
        object_id="topic:photography",
        object_type="topic",
        evidence_event_ids=[],
        confidence=0.6,
        observed_at=100.0,
        source_type="conversation",
    )
    # Directly stored snapshots can lack a fingerprint and ledger links.
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph
            SET evidence_event_ids = ?, observation_count = 60, claim_fingerprint = ''
            WHERE triple_id = ?
            """,
            (json.dumps(event_ids), edge_id),
        )
        await db.commit()

    await store.forget_source_events([event_ids[-1]], reason="user_delete_event")
    edge = await store.get_relationship(triple_id=edge_id)
    assert edge["claim_fingerprint"]
    assert edge["observation_count"] == 59
    assert len(edge["evidence_event_ids"]) == 50
    assert event_ids[0] not in edge["evidence_event_ids"]
    assert edge["confidence"] == pytest.approx(1 - (1 - 0.6) ** (59 / 60))

    await store.forget_source_events([event_ids[0]], reason="user_delete_event")
    updated = await store.get_relationship(triple_id=edge_id)
    assert updated["observation_count"] == 58
    assert updated["confidence"] == pytest.approx(1 - (1 - 0.6) ** (58 / 60))


@pytest.mark.asyncio
async def test_forget_replay_redacts_stale_display_without_reducing_confidence(l2_store_with_schema):
    store = l2_store_with_schema
    edge_id = await store.upsert_knowledge_edge(
        subject_id="user:reader",
        subject_type="user",
        predicate="LIKES",
        object_id="topic:photography",
        object_type="topic",
        evidence_event_ids=["retained", "withdrawn"],
        confidence=0.75,
        observed_at=100.0,
        source_type="conversation",
    )
    await store.forget_source_events(["withdrawn"], reason="user_delete_event")
    before = await store.get_relationship(triple_id=edge_id)
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph SET evidence_event_ids = ?, evidence_text = ?, natural_summary = ?
            WHERE triple_id = ?
            """,
            (json.dumps(["retained", "withdrawn"]), "Withdrawn content", "Withdrawn content", edge_id),
        )
        await db.commit()

    await store.forget_source_events(["withdrawn"], reason="user_delete_event")
    repaired = await store.get_relationship(triple_id=edge_id)
    assert repaired["evidence_event_ids"] == ["retained"]
    assert repaired["confidence"] == before["confidence"]
    assert repaired["observation_count"] == before["observation_count"]
    assert repaired["evidence_text"] == ""
    assert repaired["natural_summary"] == ""
    history = await store.get_relationship_correction_history(triple_id=edge_id)

    await store.forget_source_events(["withdrawn"], reason="user_delete_event")
    assert await store.get_relationship_correction_history(triple_id=edge_id) == history


@pytest.mark.asyncio
async def test_reimport_in_a_closed_relationship_period_preserves_its_end(l2_store_with_schema):
    store = l2_store_with_schema
    observation = {
        "subject_id": "user:reader",
        "subject_type": "user",
        "predicate": "VISITED",
        "object_id": "place:osaka",
        "object_type": "place",
        "evidence_event_ids": ["closed-period"],
        "confidence": 0.75,
        "observed_at": 100.0,
        "source_type": "conversation",
    }
    edge_id = await store.upsert_knowledge_edge(**observation, valid_to=200.0)
    await store.forget_source_events(
        ["closed-period"], reason="history_import_deleted",
        persist_barrier=False, retain_replay_barriers=False,
    )
    await store.upsert_knowledge_edge(**observation)
    historical = await store.get_relationship(triple_id=edge_id)
    assert historical["valid_to"] == 200.0
    assert historical["status"] == "deprecated"
    assert historical["evidence_event_ids"] == ["closed-period"]
    assert await store.list_current_relationships(subject_id="user:reader") == []
    past = await store.list_current_relationships(subject_id="user:reader", effective_at=150.0)
    assert [row["triple_id"] for row in past] == [edge_id]

@pytest.mark.asyncio
async def test_reimport_mixed_with_new_evidence_respects_the_authoritative_period(l2_store_with_schema):
    timestamps = {"old": 10.0, "neighbor": 15.0, "return": 201.0, "new": 250.0}

    async def resolve(event_ids):
        return {event_id: timestamps[event_id] for event_id in event_ids}

    store = L2CognitionStore(db_path=l2_store_with_schema.db_path, evidence_timestamp_resolver=resolve)

    async def observe(event_ids, at):
        return await store.upsert_knowledge_edge(
            subject_id="user:reader",
            subject_type="user",
            predicate="CURRENT_LIVES_IN",
            object_id="place:tokyo",
            object_type="place",
            evidence_event_ids=event_ids,
            confidence=0.5,
            observed_at=at,
            source_type="conversation",
            evidence_text="Combined quote",
        )

    async def withdraw(event_id):
        await store.forget_source_events(
            [event_id], reason="history_import_deleted", persist_barrier=False,
            retain_replay_barriers=False,
        )

    tokyo = await observe(["old", "neighbor"], 15.0)
    await withdraw("old")
    moved = await store.apply_relationship_correction(
        triple_id=tokyo, request_id="away", actor_id="user:reader",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=100.0,
    )
    await store.apply_relationship_correction(
        triple_id=moved["current_relationship"]["triple_id"], request_id="returned",
        actor_id="user:reader", correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:tokyo", "object_type": "place"},
        effective_at=200.0, source_event_id="return",
    )
    await observe(["old", "new"], 250.0)
    current = await store.get_relationship(triple_id=tokyo)
    assert set(current["evidence_event_ids"]) == {"return", "new"}
    assert current["evidence_text"] == ""
    assert current["natural_summary"] == ""

    await withdraw("new")
    current = await store.get_relationship(triple_id=tokyo)
    assert current["evidence_event_ids"] == ["return"]
    async with aiosqlite.connect(store.db_path) as db:
        async with db.execute(
            """
            SELECT event_id FROM memory_claim_evidence_events
            WHERE target_kind = 'edge' AND claim_fingerprint = ? AND support_withdrawn_at IS NOT NULL
            """,
            (current["claim_fingerprint"],),
        ) as cursor:
            assert {row[0] for row in await cursor.fetchall()} == {"old", "new"}
