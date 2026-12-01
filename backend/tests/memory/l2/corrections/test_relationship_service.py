from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

import aiosqlite
import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.memory.l2.corrections.current_claim import resolve_current_claim
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.l2.corrections.policy import CorrectionPolicyEvaluator
from magi.memory.l2.corrections.service import (
    MemoryCorrectionConflictError,
    MemoryCorrectionValidationError,
)
from magi.memory.l2.retrieval.common import bounded_scoped_candidate_limit
from magi.memory.l2.retrieval.relationship_history_sql import (
    _build_historical_candidate_query,
)

PROJECT_SCOPE = {
    "all_of": [
        {
            "dimension": "project",
            "context_id": f"ctx_project_{'a' * 64}",
        }
    ]
}
PROJECT_ACTIVITY_SCOPE = {
    "all_of": [
        *PROJECT_SCOPE["all_of"],
        {
            "dimension": "activity",
            "context_id": f"ctx_activity_{'b' * 64}",
        },
    ]
}
OTHER_PROJECT_SCOPE = {
    "all_of": [
        {
            "dimension": "project",
            "context_id": f"ctx_project_{'c' * 64}",
        }
    ]
}


async def _edge(
    store,  # type: ignore[no-untyped-def]
    *,
    object_id: str,
    subject_id: str = "user:u1",
    event_id: str,
    predicate: str = "CURRENT_LIVES_IN",
    observed_at: float | None = None,
    scope: dict | None = None,
    expires_at: float | None = None,
    evidence_class: str | None = None,
) -> str:
    return await store.upsert_knowledge_edge(
        subject_id=subject_id,
        subject_type="user",
        predicate=predicate,
        object_id=object_id,
        object_type="place",
        evidence_event_ids=[event_id],
        confidence=0.8,
        observed_at=float(observed_at if observed_at is not None else time.time()),
        source_type="conversation",
        extraction_method="explicit",
        scope=scope,
        expires_at=expires_at,
        evidence_class=evidence_class,
    )


@pytest.mark.asyncio
async def test_relationship_write_serializes_policy_with_concurrent_correction(
    l2_store_with_schema,
    monkeypatch,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-race",
    )
    policy_read = asyncio.Event()
    release_write = asyncio.Event()
    original_evaluate = CorrectionPolicyEvaluator.evaluate_relationship

    async def paused_evaluate(self, db, candidate):  # type: ignore[no-untyped-def]
        decision = await original_evaluate(self, db, candidate)
        policy_read.set()
        await release_write.wait()
        return decision

    monkeypatch.setattr(
        CorrectionPolicyEvaluator,
        "evaluate_relationship",
        paused_evaluate,
    )
    write_task = asyncio.create_task(
        _edge(
            store,
            object_id="place:hangzhou",
            event_id="evt-during-race",
        )
    )
    await asyncio.wait_for(policy_read.wait(), timeout=1.0)
    correction_task = asyncio.create_task(
        store.apply_relationship_correction(
            triple_id=triple_id,
            request_id="relationship-write-correction-race",
            actor_id="user:u1",
            correction_kind=CorrectionKind.RECORD_ERROR,
            replacement={"object_id": "place:shanghai", "object_type": "place"},
        )
    )
    await asyncio.sleep(0.05)
    assert not correction_task.done()

    release_write.set()
    await asyncio.wait_for(write_task, timeout=2.0)
    await asyncio.wait_for(correction_task, timeout=2.0)

    assert await store.active_correction_evidence_event_ids(["evt-during-race"]) == {
        "evt-during-race"
    }


@pytest.mark.asyncio
async def test_forget_entity_blocks_revert_and_cancels_future_relationship_correction(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-forget-entity",
    )
    applied = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="future-relationship-before-forget-entity",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=time.time() + 3600,
    )
    assert applied is not None
    correction_id = applied["correction"]["correction_id"]
    replacement_id = applied["correction"]["replacement_target_id"]

    await store.forget_entity(entity_id="user:u1")

    with pytest.raises(
        MemoryCorrectionConflictError, match="Forgotten memories cannot be restored"
    ):
        await store.revert_relationship_correction(
            correction_id=correction_id,
            request_id="revert-forgotten-relationship",
            actor_id="user:u1",
        )

    original = await store.get_relationship(triple_id=triple_id)
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert original is not None and original["status"] == "archived"
    assert original["status_reason"] == "user_forget"
    assert replacement is not None and replacement["status"] == "archived"
    assert replacement["status_reason"] == "user_forget"
    await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-replay-forgotten-original",
    )
    await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-replay-forgotten-replacement",
    )
    assert await store.list_current_relationships(subject_id="user:u1") == []
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT transition_applied_at, transition_cancelled_at,
                   transition_cancel_reason,
                   (SELECT COUNT(*) FROM memory_correction_rules
                    WHERE correction_id = memory_corrections.correction_id
                      AND active = 1 AND rule_kind = 'block_claim') AS block_rules
            FROM memory_corrections
            WHERE correction_id = ?
            """,
            (correction_id,),
        ) as cursor:
            governance = await cursor.fetchone()
    assert governance is not None and governance[0] is None
    assert governance[1] is not None
    assert governance[2] == "forget_entity"
    assert governance[3] == 0


@pytest.mark.asyncio
async def test_forget_time_range_blocks_relationship_revert_without_forgetting_replacement(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    observed_at = time.time() - 3600
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-forget-time-range",
        observed_at=observed_at,
    )
    applied = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="relationship-before-forget-time-range",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
    )
    assert applied is not None
    correction_id = applied["correction"]["correction_id"]
    replacement_id = applied["correction"]["replacement_target_id"]

    await store.forget_time_range(start=observed_at - 1, end=observed_at + 1)

    with pytest.raises(
        MemoryCorrectionConflictError, match="Forgotten memories cannot be restored"
    ):
        await store.revert_relationship_correction(
            correction_id=correction_id,
            request_id="revert-time-forgotten-relationship",
            actor_id="user:u1",
        )

    forgotten = await store.get_relationship(triple_id=triple_id)
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert forgotten is not None and forgotten["status"] == "archived"
    assert forgotten["status_reason"] == "user_forget"
    assert forgotten["authority_ref"] == "forget:time_range"
    assert replacement is not None and replacement["status"] == "active"
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT rule_kind
            FROM memory_correction_rules
            WHERE correction_id = ? AND active = 1
            ORDER BY rule_kind
            """,
            (correction_id,),
        ) as cursor:
            rules = [str(row[0]) for row in await cursor.fetchall()]
    assert rules == ["authoritative_slot", "block_claim"]


@pytest.mark.asyncio
async def test_forget_time_range_cancels_future_relationship_and_restores_original(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-future-forget",
        observed_at=time.time() - 3600,
    )
    effective_at = time.time() + 3600
    applied = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="future-relationship-forgotten-before-effective",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert applied is not None
    correction_id = applied["correction"]["correction_id"]
    replacement_id = applied["correction"]["replacement_target_id"]

    await store.forget_time_range(start=effective_at - 1, end=effective_at + 1)

    original = await store.get_relationship(triple_id=original_id)
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert original is not None
    assert original["status"] == "active"
    assert original["valid_to"] is None
    assert replacement is not None and replacement["status"] == "archived"
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            "SELECT active FROM memory_correction_rules WHERE correction_id = ?",
            (correction_id,),
        ) as cursor:
            rules = await cursor.fetchall()
    assert rules and all(row[0] == 0 for row in rules)
    with patch("time.time", return_value=effective_at + 2):
        stats = await store.process_memory_correction_jobs(limit=10)
    assert stats["activated"] == 0
    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [original_id]

    repeated = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="future-relationship-forgotten-before-effective",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert repeated is not None
    assert repeated["created"] is False
    assert repeated["current_relationship"]["triple_id"] == original_id


@pytest.mark.asyncio
async def test_forget_time_range_cancellation_is_idempotent_after_later_relationship_correction(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-idempotent-relationship-forget",
        observed_at=time.time() - 3600,
    )
    effective_at = time.time() + 3600
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="cancelled-relationship-before-later-correction",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert first is not None
    first_id = first["correction"]["correction_id"]

    await store.forget_time_range(start=effective_at - 1, end=effective_at + 1)
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            "SELECT transition_cancelled_at FROM memory_corrections WHERE correction_id = ?",
            (first_id,),
        ) as cursor:
            cancelled_before = await cursor.fetchone()
    later = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="later-relationship-after-cancelled-schedule",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:beijing", "object_type": "place"},
    )
    assert later is not None
    later_id = later["current_relationship"]["triple_id"]

    await store.forget_time_range(start=effective_at - 1, end=effective_at + 1)

    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            "SELECT transition_cancelled_at FROM memory_corrections WHERE correction_id = ?",
            (first_id,),
        ) as cursor:
            cancelled_after = await cursor.fetchone()
    assert cancelled_after == cancelled_before
    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [later_id]


@pytest.mark.asyncio
async def test_forget_time_range_restores_partially_supported_relationship_after_cancel(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    retained_at = time.time() - 3600
    effective_at = time.time() + 3600
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-relationship-retained",
        observed_at=retained_at,
    )
    await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-relationship-forgotten",
        observed_at=effective_at,
    )
    applied = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="partially-supported-relationship-schedule",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert applied is not None
    replacement_id = applied["correction"]["replacement_target_id"]

    await store.forget_time_range(start=effective_at - 1, end=effective_at + 1)

    original = await store.get_relationship(triple_id=original_id)
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert original is not None
    assert original["status"] == "active"
    assert original["valid_to"] is None
    assert original["evidence_event_ids"] == ["evt-relationship-retained"]
    assert replacement is not None and replacement["status"] == "archived"


@pytest.mark.asyncio
async def test_forget_time_range_after_due_relationship_activation_restores_original(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-due-relationship-forget",
        observed_at=time.time() - 3600,
    )
    effective_at = time.time() + 3600
    applied = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="due-relationship-before-forget",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert applied is not None
    correction_id = applied["correction"]["correction_id"]
    replacement_id = applied["correction"]["replacement_target_id"]
    with patch("time.time", return_value=effective_at + 1):
        stats = await store.process_memory_correction_jobs(limit=10)
    assert stats["activated"] == 1

    await store.forget_time_range(start=effective_at - 1, end=effective_at + 1)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [original_id]
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert replacement is not None and replacement["status"] == "archived"
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT transition_applied_at, transition_cancelled_at,
                   (SELECT COUNT(*) FROM memory_correction_rules
                    WHERE correction_id = memory_corrections.correction_id
                      AND active = 1) AS active_rules
            FROM memory_corrections WHERE correction_id = ?
            """,
            (correction_id,),
        ) as cursor:
            governance = await cursor.fetchone()
    assert governance is not None and governance[0] is not None
    assert governance[1] is not None
    assert governance[2] == 0


@pytest.mark.asyncio
async def test_forget_time_range_cascades_through_future_relationship_chain(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-forgotten-relationship-chain",
        observed_at=time.time() - 3600,
    )
    first_at = time.time() + 1800
    second_at = first_at + 1800
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="forgotten-relationship-chain-a-b",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=first_at,
    )
    assert first is not None
    first_replacement_id = first["correction"]["replacement_target_id"]
    second = await store.apply_relationship_correction(
        triple_id=first_replacement_id,
        request_id="forgotten-relationship-chain-b-c",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:beijing", "object_type": "place"},
        effective_at=second_at,
    )
    assert second is not None
    second_replacement_id = second["correction"]["replacement_target_id"]

    await store.forget_time_range(start=first_at - 1, end=first_at + 1)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [original_id]
    for replacement_id in (first_replacement_id, second_replacement_id):
        replacement = await store.get_relationship(triple_id=replacement_id)
        assert replacement is not None and replacement["status"] == "archived"
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute("""
            SELECT transition_cancelled_at
            FROM memory_corrections
            WHERE request_id IN (
                'forgotten-relationship-chain-a-b',
                'forgotten-relationship-chain-b-c'
            )
            ORDER BY request_id
            """) as cursor:
            cancellations = await cursor.fetchall()
    assert len(cancellations) == 2
    assert all(row[0] is not None for row in cancellations)
    future_current = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=second_at + 1,
    )
    assert [item["triple_id"] for item in future_current] == [original_id]


@pytest.mark.asyncio
async def test_forget_middle_of_applied_relationship_chain_preserves_latest_then_root(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    base_at = time.time() - 600
    first_at = base_at + 120
    second_at = base_at + 240
    root_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-applied-chain-root",
        observed_at=base_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=root_id,
        request_id="applied-relationship-chain-a-b",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=first_at,
    )
    assert first is not None
    middle_id = first["current_relationship"]["triple_id"]
    second = await store.apply_relationship_correction(
        triple_id=middle_id,
        request_id="applied-relationship-chain-b-c",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:beijing", "object_type": "place"},
        effective_at=second_at,
    )
    assert second is not None
    latest_id = second["current_relationship"]["triple_id"]

    await store.forget_time_range(start=first_at - 1, end=first_at + 1)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [latest_id]
    async with sqlite_connection_async(store.db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT request_id, transition_applied_at, transition_cancelled_at
            FROM memory_corrections
            WHERE request_id IN (
                'applied-relationship-chain-a-b',
                'applied-relationship-chain-b-c'
            )
            ORDER BY request_id
            """) as cursor:
            transitions = await cursor.fetchall()
    assert all(row["transition_applied_at"] is not None for row in transitions)
    assert transitions[0]["transition_cancelled_at"] is not None
    assert transitions[1]["transition_cancelled_at"] is None

    retried = await store.apply_relationship_correction(
        triple_id=root_id,
        request_id="applied-relationship-chain-a-b",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=first_at,
    )
    assert retried is not None
    assert retried["created"] is False
    assert retried["current_relationship"]["triple_id"] == latest_id

    await store.forget_time_range(start=second_at - 1, end=second_at + 1)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [root_id]
    middle = await store.get_relationship(triple_id=middle_id)
    latest = await store.get_relationship(triple_id=latest_id)
    assert middle is not None and middle["status"] == "archived"
    assert latest is not None and latest["status"] == "archived"


@pytest.mark.asyncio
async def test_forget_applied_relationship_with_pending_successor_restores_root(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    base_at = time.time() - 300
    applied_at = base_at + 120
    pending_at = time.time() + 3600
    root_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-mixed-chain-root",
        observed_at=base_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=root_id,
        request_id="mixed-relationship-chain-a-b",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=applied_at,
    )
    assert first is not None
    middle_id = first["current_relationship"]["triple_id"]
    second = await store.apply_relationship_correction(
        triple_id=middle_id,
        request_id="mixed-relationship-chain-b-c",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:beijing", "object_type": "place"},
        effective_at=pending_at,
    )
    assert second is not None
    pending_id = second["correction"]["replacement_target_id"]

    await store.forget_time_range(start=applied_at - 1, end=applied_at + 1)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [root_id]
    pending = await store.get_relationship(triple_id=pending_id)
    assert pending is not None and pending["status"] == "archived"
    async with sqlite_connection_async(store.db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT request_id, transition_applied_at, transition_cancelled_at
            FROM memory_corrections
            WHERE request_id IN (
                'mixed-relationship-chain-a-b',
                'mixed-relationship-chain-b-c'
            )
            ORDER BY request_id
            """) as cursor:
            transitions = await cursor.fetchall()
    assert transitions[0]["transition_applied_at"] is not None
    assert transitions[0]["transition_cancelled_at"] is not None
    assert transitions[1]["transition_applied_at"] is None
    assert transitions[1]["transition_cancelled_at"] is not None


@pytest.mark.asyncio
async def test_correction_source_evidence_is_governed_on_replacement_relationship(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    source_at = time.time() - 120
    later_at = time.time() + 120

    async def resolve_timestamps(event_ids: list[str]) -> dict[str, float]:
        return {
            event_id: source_at
            for event_id in event_ids
            if event_id == "evt-relationship-correction-source"
        }

    store._evidence_timestamp_resolver = resolve_timestamps
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-relationship-original",
        observed_at=time.time() - 3600,
    )
    applied = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="relationship-source-evidence-ledger",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        source_event_id="evt-relationship-correction-source",
    )
    assert applied is not None
    replacement_id = applied["current_relationship"]["triple_id"]
    replacement_fingerprint = applied["current_relationship"]["claim_fingerprint"]

    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT event_id, observed_at
            FROM memory_claim_evidence_events
            WHERE target_kind = 'edge' AND claim_fingerprint = ?
            """,
            (replacement_fingerprint,),
        ) as cursor:
            ledger = [tuple(row) for row in await cursor.fetchall()]
    assert ledger == [("evt-relationship-correction-source", source_at)]

    reinforced_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-relationship-later-evidence",
        observed_at=later_at,
    )
    assert reinforced_id == replacement_id

    await store.forget_time_range(start=source_at - 1, end=source_at + 1)

    replacement = await store.get_relationship(triple_id=replacement_id)
    assert replacement is not None
    assert replacement["status"] == "active"
    assert replacement["evidence_event_ids"] == ["evt-relationship-later-evidence"]


@pytest.mark.asyncio
async def test_replacement_correction_restores_its_reimported_source_support(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    start = time.time() - 1_000
    tokyo = "place:tokyo"
    reimported = "evt-reimported"
    withdrawal = {
        "reason": "history_import_deleted",
        "persist_barrier": False,
        "retain_replay_barriers": False,
    }
    tokyo_id = await _edge(store, object_id=tokyo, event_id=reimported, observed_at=start)
    await _edge(store, object_id=tokyo, event_id="evt-first-period", observed_at=start + 10)
    await store.forget_source_events([reimported], **withdrawal)
    initial = await store.get_relationship(triple_id=tokyo_id)
    assert initial is not None
    assert initial["evidence_event_ids"] == ["evt-first-period"]

    moved = await store.apply_relationship_correction(
        triple_id=tokyo_id,
        request_id="move-to-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=start + 100,
    )
    assert moved is not None
    returned = await store.apply_relationship_correction(
        triple_id=moved["current_relationship"]["triple_id"],
        request_id="return-to-tokyo",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": tokyo, "object_type": "place"},
        effective_at=start + 200,
        source_event_id=reimported,
    )
    assert returned is not None
    assert returned["current_relationship"]["evidence_event_ids"] == [reimported]
    await _edge(store, object_id=tokyo, event_id="evt-later", observed_at=start + 250)
    await store.forget_source_events(["evt-later"], **withdrawal)

    current = await store.list_current_relationships(subject_id="user:u1")
    assert [(row["triple_id"], row["evidence_event_ids"]) for row in current] == [
        (tokyo_id, [reimported])
    ]


@pytest.mark.asyncio
async def test_due_chained_relationship_changes_keep_latest_value(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-scheduled-chain",
        observed_at=time.time() - 3600,
    )
    first_at = time.time() + 1800
    second_at = first_at + 1800
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="scheduled-chain-hangzhou-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=first_at,
    )
    second = await store.apply_relationship_correction(
        triple_id=first["correction"]["replacement_target_id"],
        request_id="scheduled-chain-shanghai-beijing",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:beijing", "object_type": "place"},
        effective_at=second_at,
    )

    with patch("time.time", return_value=second_at + 1):
        stats = await store.process_memory_correction_jobs(limit=10)

    assert stats["activated"] == 2
    current = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=second_at + 1,
    )
    assert [item["triple_id"] for item in current] == [
        second["correction"]["replacement_target_id"]
    ]
    assert current[0]["object_id"] == "place:beijing"


@pytest.mark.asyncio
async def test_forget_time_range_keeps_later_relationship_changes_possible(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-hangzhou-original",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="move-from-hangzhou-before-forget",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    first_correction_id = first["correction"]["correction_id"]

    await store.forget_time_range(start=started_at - 1, end=started_at + 1)

    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT rule_kind, effective_to
            FROM memory_correction_rules
            WHERE correction_id = ? AND claim_fingerprint = ?
            """,
            (first_correction_id, first["correction"]["claim_fingerprint"]),
        ) as cursor:
            old_rule = await cursor.fetchone()
    assert old_rule is not None
    assert old_rule[0] == "close_before"
    assert old_rule[1] == pytest.approx(moved_at)

    second = await store.apply_relationship_correction(
        triple_id=first["current_relationship"]["triple_id"],
        request_id="return-to-hangzhou-after-forget",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:hangzhou", "object_type": "place"},
        effective_at=returned_at,
    )
    current_id = second["current_relationship"]["triple_id"]
    returned_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-hangzhou-current",
        observed_at=returned_at + 20,
    )

    assert returned_id == current_id
    current = await store.get_relationship(triple_id=current_id)
    assert current["status"] == "active"
    assert current["evidence_event_ids"] == ["evt-hangzhou-current"]
    assert await store.active_correction_evidence_event_ids(["evt-hangzhou-current"]) == set()


@pytest.mark.asyncio
async def test_forget_rules_remove_recurrent_relationship_history(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-history-first-hangzhou",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="history-move-to-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    await store.apply_relationship_correction(
        triple_id=first["current_relationship"]["triple_id"],
        request_id="history-return-to-hangzhou",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:hangzhou", "object_type": "place"},
        effective_at=returned_at,
    )

    await store.forget_time_range(start=started_at - 1, end=started_at + 20)

    forgotten = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=started_at + 10,
    )
    middle = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=moved_at + 10,
    )
    current = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=returned_at + 10,
    )
    assert forgotten == []
    assert [item["object_id"] for item in middle] == ["place:shanghai"]
    assert [item["object_id"] for item in current] == ["place:hangzhou"]

    await store.forget_entity(entity_id="user:u1")

    for effective_at in (started_at + 10, moved_at + 10, returned_at + 10):
        assert (
            await store.list_current_relationships(
                subject_id="user:u1",
                effective_at=effective_at,
            )
            == []
        )


@pytest.mark.asyncio
async def test_forget_entity_hides_relationship_retained_only_in_history(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    observed_at = time.time() - 100
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-purged-before-entity-forget",
        observed_at=observed_at,
    )
    unrelated = await _edge(
        store,
        subject_id="user:u2",
        object_id="place:kyoto",
        event_id="unrelated-history",
        observed_at=observed_at,
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            "DELETE FROM knowledge_graph WHERE triple_id IN (?, ?)", (triple_id, unrelated)
        )
        await db.commit()

    assert [
        row["triple_id"]
        for row in await store.list_current_relationships(
            subject_id="user:u1", effective_at=observed_at + 1
        )
    ] == [triple_id]
    assert [
        row["triple_id"]
        for row in await store.list_current_relationships(
            subject_id="user:u2", effective_at=observed_at + 1
        )
    ] == [unrelated]
    await store.forget_entity(entity_id="user:u1")

    assert (
        await store.list_current_relationships(
            subject_id="user:u1",
            effective_at=observed_at + 1,
        )
        == []
    )

    assert [
        row["triple_id"]
        for row in await store.list_current_relationships(
            subject_id="user:u2", effective_at=observed_at + 1
        )
    ] == [unrelated]


@pytest.mark.asyncio
async def test_historical_forget_barrier_survives_recurrence_and_reverts(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-barrier-first-hangzhou",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="barrier-move-to-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    second = await store.apply_relationship_correction(
        triple_id=first["current_relationship"]["triple_id"],
        request_id="barrier-return-to-hangzhou",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:hangzhou", "object_type": "place"},
        effective_at=returned_at,
    )
    await store.forget_time_range(start=started_at - 1, end=started_at + 20)

    reverted_second = await store.revert_relationship_correction(
        correction_id=second["correction"]["correction_id"],
        request_id="revert-current-recurrence",
        actor_id="user:u1",
    )
    assert reverted_second["current_relationship"]["object_id"] == "place:shanghai"

    with pytest.raises(MemoryCorrectionConflictError) as conflict:
        await store.revert_relationship_correction(
            correction_id=first["correction"]["correction_id"],
            request_id="revert-forgotten-first-segment",
            actor_id="user:u1",
        )
    assert conflict.value.code == "memory_forgotten"


@pytest.mark.parametrize(
    ("suffix", "correction_kind", "kwargs", "message"),
    [
        (
            "record-scope",
            CorrectionKind.RECORD_ERROR,
            {
                "replacement": {"object_id": "place:shanghai"},
                "scope": PROJECT_SCOPE,
            },
            "scope is only supported for scope_refinement",
        ),
        (
            "changed-scope",
            CorrectionKind.SITUATION_CHANGED,
            {
                "replacement": {"object_id": "place:shanghai"},
                "effective_at": 1.0,
                "scope": PROJECT_SCOPE,
            },
            "scope is only supported for scope_refinement",
        ),
        (
            "record-time",
            CorrectionKind.RECORD_ERROR,
            {
                "replacement": {"object_id": "place:shanghai"},
                "effective_at": 1.0,
            },
            "effective_at is only supported for situation_changed",
        ),
        (
            "scope-time",
            CorrectionKind.SCOPE_REFINEMENT,
            {
                "replacement": {},
                "scope": PROJECT_SCOPE,
                "effective_at": 1.0,
            },
            "effective_at is only supported for situation_changed",
        ),
        (
            "embedded-scope",
            CorrectionKind.RECORD_ERROR,
            {
                "replacement": {
                    "object_id": "place:shanghai",
                    "scope": PROJECT_SCOPE,
                },
            },
            "relationship replacement scope must use the top-level scope field",
        ),
    ],
)
@pytest.mark.asyncio
async def test_relationship_correction_rejects_fields_for_other_meanings(
    l2_store_with_schema,
    suffix: str,
    correction_kind: CorrectionKind,
    kwargs: dict,
    message: str,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-original",
    )

    with pytest.raises(MemoryCorrectionValidationError, match=message):
        await store.apply_relationship_correction(
            triple_id=triple_id,
            request_id=f"request-invalid-{suffix}",
            actor_id="user:u1",
            correction_kind=correction_kind,
            **kwargs,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("correction_kind", "extra"),
    [
        (CorrectionKind.RECORD_ERROR, {}),
        (CorrectionKind.SITUATION_CHANGED, {"effective_at": time.time() + 3600}),
    ],
)
async def test_relationship_correction_rejects_unchanged_replacement(
    l2_store_with_schema,
    correction_kind: CorrectionKind,
    extra: dict,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-unchanged",
    )

    with pytest.raises(MemoryCorrectionValidationError, match="must change the relationship"):
        await store.apply_relationship_correction(
            triple_id=triple_id,
            request_id=f"request-unchanged-{correction_kind}",
            actor_id="user:u1",
            correction_kind=correction_kind,
            replacement={},
            **extra,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,replacement,scope,message",
    [
        (
            CorrectionKind.RECORD_ERROR,
            {"object_id": "place:shanghai", "slot_key": "caller-controlled-slot"},
            None,
            "Unsupported replacement fields",
        ),
        (CorrectionKind.SCOPE_REFINEMENT, {}, PROJECT_SCOPE, "must change the scope"),
        (CorrectionKind.SCOPE_REFINEMENT, {}, {"unsupported": "value"}, "Unsupported scope fields"),
    ],
)
async def test_invalid_relationship_corrections_leave_current_claim_unchanged(
    l2_store_with_schema, kind, replacement, scope, message
):
    store = l2_store_with_schema
    triple_id = await _edge(
        store, object_id="place:hangzhou", event_id="original", scope=PROJECT_SCOPE
    )
    before = await store.list_current_relationships(
        subject_id="user:u1", context_scope=PROJECT_SCOPE
    )
    assert [row["triple_id"] for row in before] == [triple_id]
    with pytest.raises(MemoryCorrectionValidationError, match=message):
        await store.apply_relationship_correction(
            triple_id=triple_id,
            request_id="invalid-relationship",
            actor_id="user:u1",
            correction_kind=kind,
            replacement=replacement,
            scope=scope,
        )
    assert (
        await store.list_current_relationships(subject_id="user:u1", context_scope=PROJECT_SCOPE)
        == before
    )
    async with sqlite_connection_async(store.db_path) as db:
        assert (await (await db.execute("SELECT COUNT(*) FROM memory_corrections")).fetchone())[0] == 0


@pytest.mark.asyncio
async def test_relationship_scope_refinement_rejects_occupied_destination(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-global-before-occupied-scope",
    )
    project_id = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-project-before-occupied-scope",
        scope=PROJECT_SCOPE,
    )

    with pytest.raises(MemoryCorrectionConflictError) as conflict:
        await store.apply_relationship_correction(
            triple_id=original_id,
            request_id="request-occupied-relationship-scope",
            actor_id="user:u1",
            correction_kind=CorrectionKind.SCOPE_REFINEMENT,
            replacement={},
            scope=PROJECT_SCOPE,
        )

    assert conflict.value.code == "relationship_scope_occupied"
    original = await store.get_relationship(triple_id=original_id)
    project = await store.get_relationship(triple_id=project_id)
    assert original is not None and original["status"] == "active"
    assert project is not None and project["status"] == "active"


@pytest.mark.asyncio
async def test_relationship_scope_refinement_cannot_change_the_claim(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-scope-and-claim-change",
    )

    with pytest.raises(MemoryCorrectionValidationError, match="cannot change the relationship"):
        await store.apply_relationship_correction(
            triple_id=triple_id,
            request_id="request-scope-and-relationship-change",
            actor_id="user:u1",
            correction_kind=CorrectionKind.SCOPE_REFINEMENT,
            replacement={"object_id": "place:shanghai"},
            scope=PROJECT_SCOPE,
        )


@pytest.mark.asyncio
async def test_relationship_history_follows_multi_step_nonexclusive_replacement_chain(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        predicate="LIKES",
        object_id="place:hangzhou",
        event_id="evt-original",
    )
    first = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="replace-liked-place-first",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
    )
    assert first is not None
    middle_id = first["current_relationship"]["triple_id"]
    second = await store.apply_relationship_correction(
        triple_id=middle_id,
        request_id="replace-liked-place-second",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:beijing", "object_type": "place"},
    )
    assert second is not None
    current_id = second["current_relationship"]["triple_id"]

    history = await store.get_relationship_correction_history(triple_id=current_id)

    assert [item["request_id"] for item in history["corrections"]] == [
        "replace-liked-place-first",
        "replace-liked-place-second",
    ]
    assert [(item["object_id"], item["status"]) for item in history["versions"]] == [
        ("place:hangzhou", "active"),
        ("place:hangzhou", "user_rejected"),
        ("place:shanghai", "active"),
        ("place:shanghai", "user_rejected"),
        ("place:beijing", "active"),
    ]


@pytest.mark.asyncio
async def test_reject_relationship_is_durable_across_replay(l2_store_with_schema):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")

    rejected = await store.reject_edge(triple_id=triple_id)

    assert rejected is not None
    assert rejected["status"] == "user_rejected"
    corrections = await store.list_relationship_corrections(triple_id=triple_id)
    assert len(corrections) == 1
    assert corrections[0]["correction_kind"] == CorrectionKind.RECORD_ERROR
    correction_at = float(corrections[0]["created_at"])
    history = await store.get_relationship_correction_history(triple_id=triple_id)
    assert [item["status"] for item in history["versions"]] == [
        "active",
        "user_rejected",
    ]

    for event_id in ("evt-replay-1", "evt-replay-2"):
        returned_id = await _edge(
            store,
            object_id="place:hangzhou",
            event_id=event_id,
        )
        assert returned_id == triple_id
    replayed = await store.get_relationship(triple_id=triple_id)
    assert replayed["status"] == "user_rejected"
    assert replayed["evidence_event_ids"] == ["evt-original"]
    assert await store.active_correction_evidence_event_ids(["evt-replay-1", "evt-replay-2"]) == {
        "evt-replay-1",
        "evt-replay-2",
    }
    assert await store.list_current_relationships(subject_id="user:u1") == []
    historical = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=correction_at - 0.0001,
    )
    rejected_after = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=correction_at + 0.0001,
    )
    assert [item["triple_id"] for item in historical] == [triple_id]
    assert rejected_after == []


@pytest.mark.asyncio
async def test_relationship_replacement_protects_authority_and_deduplicates_conflict(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    old_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    corrected = await store.apply_relationship_correction(
        triple_id=old_id,
        request_id="replace-city",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
    )

    assert corrected is not None
    current = corrected["current_relationship"]
    assert current["object_id"] == "place:shanghai"
    assert current["evidence_event_ids"] == []
    assert current["authority_ref"].startswith("correction:")
    old = await store.get_relationship(triple_id=old_id)
    assert old["status"] == "user_rejected"

    await _edge(store, object_id="place:hangzhou", event_id="evt-old-replay")
    first_conflict = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-conflict-1",
    )
    second_conflict = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-conflict-2",
    )
    assert second_conflict == first_conflict
    conflict = await store.get_relationship(triple_id=first_conflict)
    assert conflict["status"] == "conflicted"
    assert conflict["deprecated_by"] == current["triple_id"]
    assert conflict["evidence_event_ids"] == ["evt-conflict-1", "evt-conflict-2"]

    same_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-support",
    )
    assert same_id == current["triple_id"]
    supported = await store.get_relationship(triple_id=same_id)
    assert supported["source_type"] == "user_correction"
    assert supported["authority_ref"].startswith("correction:")
    assert await store.active_correction_evidence_event_ids(
        ["evt-old-replay", "evt-conflict-1", "evt-conflict-2", "evt-support"]
    ) == {"evt-old-replay", "evt-conflict-1", "evt-conflict-2"}
    active = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in active] == [current["triple_id"]]


@pytest.mark.asyncio
async def test_relationship_correction_uses_persisted_custom_conflict_slot(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    await store.upsert_graph_conflict_rule(
        {
            "predicate": "CURRENT_PROJECT_ROLE",
            "exclusive_group": "current_project_role",
        }
    )
    old_id = await _edge(
        store,
        predicate="CURRENT_PROJECT_ROLE",
        object_id="role:developer",
        event_id="evt-custom-original",
    )
    corrected = await store.apply_relationship_correction(
        triple_id=old_id,
        request_id="replace-custom-role",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "role:designer", "object_type": "role"},
    )

    conflicting_id = await _edge(
        store,
        predicate="CURRENT_PROJECT_ROLE",
        object_id="role:manager",
        event_id="evt-custom-conflict",
    )

    assert corrected is not None
    conflicting = await store.get_relationship(triple_id=conflicting_id)
    assert conflicting["status"] == "conflicted"
    assert conflicting["deprecated_by"] == corrected["current_relationship"]["triple_id"]


@pytest.mark.asyncio
async def test_relationship_situation_change_keeps_pre_change_evidence_historical(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    effective_at = time.time() - 120
    old_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-original",
        observed_at=effective_at - 3600,
    )
    corrected = await store.apply_relationship_correction(
        triple_id=old_id,
        request_id="moved-city",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    current_id = corrected["current_relationship"]["triple_id"]

    returned_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-move",
        observed_at=effective_at - 60,
    )
    assert returned_id == old_id
    historical = await store.get_relationship(triple_id=old_id)
    assert historical["status"] == "deprecated"
    assert historical["valid_to"] == pytest.approx(effective_at)
    assert historical["last_observed_at"] <= effective_at
    assert historical["evidence_event_ids"] == ["evt-before-move", "evt-original"]
    assert await store.active_correction_evidence_event_ids(["evt-before-move"]) == {
        "evt-before-move"
    }
    active = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in active] == [current_id]


@pytest.mark.asyncio
async def test_future_relationship_change_only_blocks_early_replacement_evidence(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    effective_at = time.time() + 600
    old_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-original",
        observed_at=time.time() - 60,
    )
    corrected = await store.apply_relationship_correction(
        triple_id=old_id,
        request_id="future-city-write-boundary",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=effective_at,
    )
    assert corrected is not None
    replacement_id = corrected["correction"]["replacement_target_id"]

    same_value_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-early-replacement",
        observed_at=effective_at - 10,
    )
    third_value_id = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-early-third",
        observed_at=effective_at - 10,
    )
    old_value_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-before-change",
        observed_at=effective_at - 10,
    )

    assert same_value_id == old_id
    assert third_value_id != old_id
    assert old_value_id == old_id
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert replacement["evidence_event_ids"] == []
    assert replacement["status"] == "active"
    historical = await store.get_relationship(triple_id=old_id)
    assert historical["evidence_event_ids"] == ["evt-before-change", "evt-original"]
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute("""
            SELECT status FROM knowledge_graph
            WHERE object_id = 'place:beijing'
            """) as cursor:
            beijing = await cursor.fetchone()
            assert beijing is not None and beijing[0] == "active"


@pytest.mark.asyncio
async def test_situation_change_rejects_time_before_relationship_started(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    observed_at = time.time() - 3600
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-original",
        observed_at=observed_at,
    )

    with pytest.raises(MemoryCorrectionValidationError, match="relationship start time"):
        await store.apply_relationship_correction(
            triple_id=triple_id,
            request_id="relationship-before-start",
            actor_id="user:u1",
            correction_kind=CorrectionKind.SITUATION_CHANGED,
            replacement={"object_id": "place:shanghai", "object_type": "place"},
            effective_at=observed_at - 1,
        )


@pytest.mark.asyncio
async def test_relationship_scope_refinement_and_revert(l2_store_with_schema):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:shanghai", event_id="evt-global")
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )

    assert corrected is not None
    scoped = corrected["current_relationship"]
    correction_at = float(corrected["correction"]["created_at"])
    assert scoped["triple_id"] != triple_id
    assert scoped["scope"] == PROJECT_SCOPE
    assert await store.list_current_relationships(subject_id="user:u1") == []
    matching = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
    )
    assert [item["triple_id"] for item in matching] == [scoped["triple_id"]]

    global_before = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=correction_at - 0.0001,
    )
    global_after = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=correction_at + 0.01,
    )
    scoped_after = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_ACTIVITY_SCOPE,
        effective_at=correction_at + 0.01,
    )
    assert [item["scope"] for item in global_before] == [{}]
    assert global_after == []
    assert [item["scope"] for item in scoped_after] == [PROJECT_SCOPE]

    await _edge(store, object_id="place:shanghai", event_id="evt-wrong-scope")
    unchanged = await store.get_relationship(triple_id=scoped["triple_id"])
    assert unchanged["scope"] == PROJECT_SCOPE
    assert unchanged["evidence_event_ids"] == []

    reverted = await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-scope-city",
        actor_id="user:u1",
    )
    assert reverted["correction"]["state"] == "reverted"
    assert reverted["current_relationship"]["scope"] == {}
    assert reverted["current_relationship"]["evidence_event_ids"] == ["evt-global"]
    assert reverted["subject_revision"] == 2

    reverted_at = float(reverted["correction"]["reverted_at"])
    between = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
        effective_at=(correction_at + reverted_at) / 2,
    )
    after_revert = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=reverted_at + 0.01,
    )
    history = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_ACTIVITY_SCOPE,
        effective_range=(correction_at - 0.001, reverted_at + 0.01),
    )
    ordered_scopes = [
        item["scope"]
        for item in sorted(
            history,
            key=lambda item: item["_governed_range_segments"][0]["start"] or 0.0,
        )
    ]
    assert [item["scope"] for item in between] == [PROJECT_SCOPE]
    assert [item["scope"] for item in after_revert] == [{}]
    assert ordered_scopes == [{}, PROJECT_SCOPE, {}]
    assert len({item["_governed_version_id"] for item in history}) == 3


@pytest.mark.asyncio
async def test_relationship_scope_revert_rejects_new_current_in_original_scope(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    original_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-global-before-scope-move",
    )
    corrected = await store.apply_relationship_correction(
        triple_id=original_id,
        request_id="move-relationship-before-new-global",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    scoped_id = corrected["current_relationship"]["triple_id"]
    new_global_id = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-new-global-after-scope-move",
    )

    with pytest.raises(MemoryCorrectionConflictError) as conflict:
        await store.revert_relationship_correction(
            correction_id=corrected["correction"]["correction_id"],
            request_id="revert-relationship-into-occupied-scope",
            actor_id="user:u1",
        )

    assert conflict.value.code == "relationship_scope_occupied"
    original = await store.get_relationship(triple_id=original_id)
    scoped = await store.get_relationship(triple_id=scoped_id)
    new_global = await store.get_relationship(triple_id=new_global_id)
    assert original is not None and original["status"] != "active"
    assert scoped is not None and scoped["status"] == "active"
    assert new_global is not None and new_global["status"] == "active"
    history = await store.get_relationship_correction_history(triple_id=scoped_id)
    stored = next(
        item
        for item in history["corrections"]
        if item["correction_id"] == corrected["correction"]["correction_id"]
    )
    assert stored["state"] == "active"


@pytest.mark.asyncio
async def test_relationship_scope_refinement_blocks_only_original_scope_replay(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-source",
        scope=PROJECT_SCOPE,
    )
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="move-scoped-relationship",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=OTHER_PROJECT_SCOPE,
    )
    destination_id = corrected["current_relationship"]["triple_id"]

    replayed_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-source-replay",
        scope=PROJECT_SCOPE,
    )
    alternative_id = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-source-alternative",
        scope=PROJECT_SCOPE,
    )

    assert replayed_id == triple_id
    assert await store.active_correction_evidence_event_ids(["evt-source-replay"]) == {
        "evt-source-replay"
    }
    assert alternative_id not in {triple_id, destination_id}
    source_current = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
    )
    destination_current = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=OTHER_PROJECT_SCOPE,
    )
    assert [item["triple_id"] for item in source_current] == [alternative_id]
    assert [item["triple_id"] for item in destination_current] == [destination_id]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("correction_kind", "extra"),
    [
        (CorrectionKind.RECORD_ERROR, {}),
        (CorrectionKind.SITUATION_CHANGED, {"effective_at": time.time() - 60}),
    ],
)
async def test_correction_preserves_existing_relationship_scope(
    l2_store_with_schema,
    correction_kind: CorrectionKind,
    extra: dict,
) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-scoped-original",
        predicate="LIKES",
        observed_at=time.time() - 3600,
        scope=PROJECT_SCOPE,
    )

    result = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id=f"preserve-relationship-scope-{correction_kind}",
        actor_id="user:u1",
        correction_kind=correction_kind,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        **extra,
    )
    repeated = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id=f"preserve-relationship-scope-{correction_kind}",
        actor_id="user:u1",
        correction_kind=correction_kind,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        **extra,
    )

    assert result is not None and repeated is not None
    assert repeated["created"] is False
    assert result["current_relationship"]["scope"] == PROJECT_SCOPE
    assert result["correction"]["scope"] == PROJECT_SCOPE
    assert await store.list_current_relationships(subject_id="user:u1") == []
    matching = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
    )
    assert [item["triple_id"] for item in matching] == [result["current_relationship"]["triple_id"]]
    assert (
        await store.list_current_relationships(
            subject_id="user:u1",
            context_scope=OTHER_PROJECT_SCOPE,
        )
        == []
    )


@pytest.mark.asyncio
async def test_newer_relationship_correction_in_another_scope_does_not_block_revert(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    first_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-first-project",
        scope=PROJECT_SCOPE,
    )
    second_id = await _edge(
        store,
        object_id="place:beijing",
        event_id="evt-second-project",
        scope=OTHER_PROJECT_SCOPE,
    )
    first = await store.apply_relationship_correction(
        triple_id=first_id,
        request_id="correct-first-project-relationship",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
    )
    await store.apply_relationship_correction(
        triple_id=second_id,
        request_id="correct-second-project-relationship",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "place:tokyo", "object_type": "place"},
    )

    reverted = await store.revert_relationship_correction(
        correction_id=first["correction"]["correction_id"],
        request_id="revert-first-project-relationship",
        actor_id="user:u1",
    )

    assert reverted is not None
    assert reverted["current_relationship"]["triple_id"] == first_id
    first_current = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
    )
    second_current = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=OTHER_PROJECT_SCOPE,
    )
    assert [item["object_id"] for item in first_current] == ["place:hangzhou"]
    assert [item["object_id"] for item in second_current] == ["place:tokyo"]


@pytest.mark.asyncio
async def test_revert_restores_missing_relationship_target(l2_store_with_schema) -> None:
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:shanghai", event_id="evt-global")
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city-before-missing-target",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("DELETE FROM knowledge_graph WHERE triple_id = ?", (triple_id,))
        await db.commit()

    reverted = await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-missing-relationship-target",
        actor_id="user:u1",
    )

    assert reverted is not None
    assert reverted["current_relationship"]["triple_id"] == triple_id
    assert reverted["current_relationship"]["scope"] == {}
    assert reverted["current_relationship"]["status"] == "active"


@pytest.mark.asyncio
async def test_relationship_history_prefers_the_most_specific_identity_scope(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    observed_at = time.time() - 10
    await _edge(
        store,
        predicate="LIKES",
        object_id="place:project-only",
        event_id="evt-project-only",
        observed_at=observed_at,
        scope=PROJECT_SCOPE,
    )
    specific_id = await _edge(
        store,
        predicate="LIKES",
        object_id="place:project-coding",
        event_id="evt-project-coding",
        observed_at=observed_at + 1,
        scope=PROJECT_ACTIVITY_SCOPE,
    )
    effective_at = time.time()

    direct = await store.list_current_relationships(
        subject_id="user:u1",
        predicates=["LIKES"],
        context_scope=PROJECT_ACTIVITY_SCOPE,
        effective_at=effective_at,
        limit=1,
    )
    batched = await store.batch_list_current_relationships(
        entity_ids=["user:u1"],
        predicates=["LIKES"],
        context_scope=PROJECT_ACTIVITY_SCOPE,
        effective_at=effective_at,
        limit_per_entity=1,
    )

    assert [item["triple_id"] for item in direct] == [specific_id]
    assert [item["triple_id"] for item in batched["user:u1"]] == [specific_id]


@pytest.mark.asyncio
async def test_relationship_history_uses_original_creation_when_first_version_has_no_start(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:shanghai", event_id="evt-global")
    original = await store.get_relationship(triple_id=triple_id)
    assert original is not None
    await asyncio.sleep(0.01)
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city-without-version-start",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    assert corrected is not None
    correction_at = float(corrected["correction"]["created_at"])
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph_versions
            SET valid_from = NULL
            WHERE triple_id = ? AND previous_version_id IS NULL
            """,
            (triple_id,),
        )
        await db.commit()

    historical = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=(float(original["created_at"]) + correction_at) / 2,
    )

    assert [item["triple_id"] for item in historical] == [triple_id]
    assert [item["scope"] for item in historical] == [{}]


@pytest.mark.asyncio
async def test_relationship_history_does_not_borrow_mutable_current_metadata(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:shanghai", event_id="evt-global")
    original = await store.get_relationship(triple_id=triple_id)
    assert original is not None
    await asyncio.sleep(0.01)
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city-mutable-metadata",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    assert corrected is not None
    scoped_id = corrected["current_relationship"]["triple_id"]
    correction_at = float(corrected["correction"]["created_at"])
    await asyncio.sleep(0.01)
    mutation_at = time.time()
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph
            SET evidence_class = 'external_source', expires_at = ?,
                source_type = 'mutated_current', natural_summary = 'mutated current',
                updated_at = ?
            WHERE triple_id = ?
            """,
            (float(original["created_at"]) - 1, mutation_at, triple_id),
        )
        await db.commit()

    historical = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=(float(original["created_at"]) + correction_at) / 2,
    )
    scoped_before_mutation = await store.list_current_relationships(
        subject_id="user:u1",
        context_scope=PROJECT_SCOPE,
        evidence_classes=["user_self_report"],
        effective_at=(correction_at + mutation_at) / 2,
    )

    assert [item["triple_id"] for item in historical] == [triple_id]
    assert historical[0]["evidence_class"] is None
    assert historical[0]["expires_at"] is None
    assert historical[0]["source_type"] == original["source_type"]
    assert historical[0]["natural_summary"] == original["natural_summary"]
    assert [item["triple_id"] for item in scoped_before_mutation] == [scoped_id]
    assert scoped_before_mutation[0]["evidence_class"] == "user_self_report"
    assert scoped_before_mutation[0]["expires_at"] is None
    assert scoped_before_mutation[0]["source_type"] == "user_correction"


@pytest.mark.asyncio
async def test_relationship_history_keeps_versioned_evidence_class_filtering(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-observed",
        evidence_class="observed_activity",
    )
    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city-evidence-class",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    assert corrected is not None
    scoped_id = corrected["current_relationship"]["triple_id"]
    correction_at = float(corrected["correction"]["created_at"])
    reverted = await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-scope-city-evidence-class",
        actor_id="user:u1",
    )
    assert reverted is not None
    reverted_at = float(reverted["correction"]["reverted_at"])
    scoped_at = (correction_at + reverted_at) / 2

    wrong_class = await store.list_current_relationships(
        context_scope=PROJECT_SCOPE,
        evidence_classes=["calendar_commitment"],
        effective_at=scoped_at,
    )
    matching_class = await store.list_current_relationships(
        context_scope=PROJECT_SCOPE,
        evidence_classes=["user_self_report"],
        effective_at=scoped_at,
    )

    assert wrong_class == []
    assert [item["triple_id"] for item in matching_class] == [scoped_id]
    assert matching_class[0]["evidence_class"] == "user_self_report"


@pytest.mark.asyncio
async def test_relationship_evidence_filter_excludes_unknown_current_and_history(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _edge(
        store,
        object_id="place:unknown-evidence",
        event_id="evt-unknown-evidence",
    )
    original = await store.get_relationship(triple_id=triple_id)
    assert original is not None

    current = await store.list_current_relationships(
        subject_id="user:u1",
        evidence_classes=["user_self_report"],
    )
    assert current == []

    corrected = await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-unknown-evidence",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    assert corrected is not None
    correction_at = float(corrected["correction"]["created_at"])
    historical_at = (float(original["created_at"]) + correction_at) / 2

    filtered_history = await store.list_current_relationships(
        subject_id="user:u1",
        evidence_classes=["user_self_report"],
        effective_at=historical_at,
    )
    unfiltered_history = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=historical_at,
    )

    assert filtered_history == []
    assert [item["triple_id"] for item in unfiltered_history] == [triple_id]


@pytest.mark.asyncio
async def test_relationship_history_keeps_versioned_expiration(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    now = time.time()
    old_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-expiring",
        observed_at=now - 100,
        expires_at=now + 10,
    )
    corrected = await store.apply_relationship_correction(
        triple_id=old_id,
        request_id="future-city-after-expiration",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=now + 100,
    )
    assert corrected is not None

    before_expiration = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=now + 5,
    )
    after_expiration = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=now + 20,
    )

    assert [item["triple_id"] for item in before_expiration] == [old_id]
    assert before_expiration[0]["expires_at"] == pytest.approx(now + 10)
    assert after_expiration == []


@pytest.mark.asyncio
async def test_relationship_history_candidate_window_filters_future_noise_before_limit(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    as_of = time.time()
    target_id = await _edge(
        store,
        object_id="place:historical-target",
        event_id="evt-historical-target",
        observed_at=as_of - 100,
    )
    future_rows = [
        (
            f"triple-future-{index}",
            "user:u1",
            "user",
            "CURRENT_LIVES_IN",
            f"place:future-{index}",
            "place",
            "explicit_fact",
            0.8,
            f'["evt-future-{index}"]',
            as_of + 1_000 + index,
            as_of + 1_000 + index,
            "conversation",
            "explicit",
            as_of + 1_000 + index,
            "active",
            as_of + index,
            as_of + index,
            f"slot-future-{index}",
            f"claim-future-{index}",
            "global",
            "{}",
        )
        for index in range(620)
    ]
    async with sqlite_connection_async(store.db_path) as db:
        await db.executemany(
            """
            INSERT INTO knowledge_graph(
                triple_id, subject_id, subject_type, predicate, object_id, object_type,
                fact_kind, confidence, evidence_event_ids, first_observed_at,
                last_observed_at, source_type, extraction_method, valid_from, status,
                created_at, updated_at, slot_key, claim_fingerprint, scope_key,
                scope_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            future_rows,
        )
        await db.commit()

    historical = await store.list_current_relationships(
        predicates=["CURRENT_LIVES_IN"],
        effective_at=as_of,
        limit=1,
    )

    assert [item["triple_id"] for item in historical] == [target_id]


@pytest.mark.asyncio
async def test_relationship_history_candidate_window_ignores_closed_chain_pressure(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    query_at = time.time() + 1_000
    observed_at = query_at - 2_000
    target_id = await _edge(
        store,
        object_id="place:active-target",
        event_id="evt-active-target",
        observed_at=observed_at,
    )
    closed_rows = []
    active_versions = []
    for index in range(620):
        triple_id = f"triple-closed-{index}"
        slot_key = f"slot-closed-{index}"
        claim_fingerprint = f"claim-closed-{index}"
        closed_at = query_at - 10 + index * 0.001
        closed_rows.append(
            (
                triple_id,
                "user:u1",
                "user",
                "CURRENT_LIVES_IN",
                f"place:closed-{index}",
                "place",
                "explicit_fact",
                0.8,
                f'["evt-closed-{index}"]',
                observed_at,
                observed_at,
                "conversation",
                "explicit",
                observed_at,
                "user_rejected",
                observed_at,
                closed_at,
                slot_key,
                claim_fingerprint,
                "global",
                "{}",
            )
        )
        active_versions.append(
            (
                f"version-closed-{index}",
                triple_id,
                slot_key,
                claim_fingerprint,
                "user:u1",
                "user",
                "CURRENT_LIVES_IN",
                f"place:closed-{index}",
                "place",
                "explicit_fact",
                0.8,
                f'["evt-closed-{index}"]',
                "",
                "active",
                observed_at,
                "global",
                "{}",
                closed_at - 0.000001,
                "",
                1,
                observed_at,
                observed_at,
                "conversation",
                "explicit",
                "user_self_report",
                observed_at,
            )
        )

    async with sqlite_connection_async(store.db_path) as db:
        await db.executemany(
            """
            INSERT INTO knowledge_graph(
                triple_id, subject_id, subject_type, predicate, object_id, object_type,
                fact_kind, confidence, evidence_event_ids, first_observed_at,
                last_observed_at, source_type, extraction_method, valid_from, status,
                created_at, updated_at, slot_key, claim_fingerprint, scope_key,
                scope_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            closed_rows,
        )
        await db.executemany(
            """
            INSERT INTO knowledge_graph_versions(
                version_id, triple_id, slot_key, claim_fingerprint, subject_id,
                subject_type, predicate, object_id, object_type, fact_kind,
                confidence, evidence_event_ids, evidence_text, status, valid_from,
                scope_key, scope_json, created_at, natural_summary,
                observation_count, first_observed_at, last_observed_at, source_type,
                extraction_method, evidence_class, edge_created_at,
                governance_complete
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, 1
            )
            """,
            active_versions,
        )
        await db.commit()

    assert bounded_scoped_candidate_limit(64) == 512
    historical = await store.list_current_relationships(
        subject_id="user:u1",
        predicates=["CURRENT_LIVES_IN"],
        effective_at=query_at,
        limit=64,
    )

    assert [item["triple_id"] for item in historical] == [target_id]


@pytest.mark.asyncio
async def test_relationship_history_common_query_uses_governed_version_index(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:shanghai", event_id="evt-index")
    await store.apply_relationship_correction(
        triple_id=triple_id,
        request_id="scope-city-index-plan",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        replacement={},
        scope=PROJECT_SCOPE,
    )
    candidate_sql, args = _build_historical_candidate_query(
        subject_id="user:u1",
        entity_ids=None,
        direction="outgoing",
        object_id=None,
        predicates=["CURRENT_LIVES_IN"],
        object_types=None,
        evidence_classes=None,
        triple_ids=None,
        requested_scope=PROJECT_SCOPE,
        effective_at=time.time(),
        effective_range=None,
        limit=10,
    )

    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            f"EXPLAIN QUERY PLAN {candidate_sql}",
            tuple(args),
        ) as cursor:
            plan_rows = await cursor.fetchall()

    plan_details = [str(row[3]) for row in plan_rows]
    assert any(
        "idx_kg_versions_governed_subject_time" in detail and "SEARCH v" in detail
        for detail in plan_details
    ), plan_details
    assert not any(
        detail.startswith("SCAN v") or detail.startswith("SCAN g") for detail in plan_details
    ), plan_details


@pytest.mark.asyncio
async def test_relationship_replacement_is_idempotent_and_revertible(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    old_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    command = {
        "triple_id": old_id,
        "request_id": "idempotent-city-replacement",
        "actor_id": "user:u1",
        "correction_kind": CorrectionKind.RECORD_ERROR,
        "replacement": {"object_id": "place:shanghai", "object_type": "place"},
    }

    first = await store.apply_relationship_correction(**command)
    second = await store.apply_relationship_correction(**command)

    assert first["created"] is True
    assert second["created"] is False
    assert first["correction"]["correction_id"] == second["correction"]["correction_id"]
    replacement_id = first["current_relationship"]["triple_id"]
    assert second["current_relationship"]["triple_id"] == replacement_id

    reverted = await store.revert_relationship_correction(
        correction_id=first["correction"]["correction_id"],
        request_id="revert-city-replacement",
        actor_id="user:u1",
    )

    assert reverted["current_relationship"]["triple_id"] == old_id
    assert reverted["current_relationship"]["status"] == "active"
    assert reverted["current_relationship"]["evidence_event_ids"] == ["evt-original"]
    replacement = await store.get_relationship(triple_id=replacement_id)
    assert replacement["status"] == "archived"
    history = await store.get_relationship_correction_history(triple_id=old_id)
    assert [item["status"] for item in history["versions"]] == [
        "active",
        "user_rejected",
        "active",
        "archived",
        "active",
    ]


@pytest.mark.asyncio
async def test_relationship_correction_suppresses_opposite_and_revert_restores_it(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    opposite_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislikes-ramen",
    )
    target_id = await _edge(
        store,
        predicate="LIKES",
        object_id="food:udon",
        event_id="evt-likes-udon",
    )

    corrected = await store.apply_relationship_correction(
        triple_id=target_id,
        request_id="correct-like-to-opposite-object",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "food:ramen", "object_type": "place"},
    )

    assert corrected is not None
    replacement_id = corrected["current_relationship"]["triple_id"]
    opposite = await store.get_relationship(triple_id=opposite_id)
    assert opposite["status"] == "deprecated"
    assert opposite["deprecated_by"] == replacement_id
    assert opposite["status_reason"] == (
        "user_correction_conflict:" + corrected["correction"]["correction_id"]
    )
    current = await store.list_current_relationships(subject_id="user:u1")
    assert [item["triple_id"] for item in current] == [replacement_id]

    reverted = await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-like-opposite-correction",
        actor_id="user:u1",
    )

    assert reverted is not None
    restored_opposite = await store.get_relationship(triple_id=opposite_id)
    assert restored_opposite["status"] == "active"
    assert restored_opposite["valid_to"] is None
    assert restored_opposite["deprecated_by"] is None
    assert restored_opposite["status_reason"] is None
    current_ids = {
        item["triple_id"] for item in await store.list_current_relationships(subject_id="user:u1")
    }
    assert current_ids == {target_id, opposite_id}


@pytest.mark.asyncio
async def test_relationship_correction_suppresses_exclusive_fact_and_restores_it(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    residence_id = await _edge(
        store,
        predicate="CURRENT_LIVES_IN",
        object_id="place:beijing",
        event_id="evt-residence-beijing",
    )
    target_id = await _edge(
        store,
        predicate="VISITED",
        object_id="place:tokyo",
        event_id="evt-visited-tokyo",
    )

    corrected = await store.apply_relationship_correction(
        triple_id=target_id,
        request_id="correct-visit-to-residence",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={
            "predicate": "CURRENT_LIVES_IN",
            "object_id": "place:shanghai",
            "object_type": "place",
        },
    )

    assert corrected is not None
    residence = await store.get_relationship(triple_id=residence_id)
    assert residence["status"] == "deprecated"
    assert residence["deprecated_by"] == corrected["current_relationship"]["triple_id"]

    await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-visit-to-residence",
        actor_id="user:u1",
    )
    restored = await store.get_relationship(triple_id=residence_id)
    assert restored["status"] == "active"
    assert restored["valid_to"] is None


@pytest.mark.asyncio
async def test_relationship_conflict_refresh_keeps_revert_owner_and_evidence(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    opposite_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislike-before-correction",
    )
    target_id = await _edge(
        store,
        predicate="LIKES",
        object_id="food:udon",
        event_id="evt-like-original",
    )
    corrected = await store.apply_relationship_correction(
        triple_id=target_id,
        request_id="correct-like-with-refresh",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement={"object_id": "food:ramen", "object_type": "place"},
    )
    assert corrected is not None

    refreshed_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislike-after-correction",
    )
    assert refreshed_id == opposite_id
    refreshed = await store.get_relationship(triple_id=opposite_id)
    assert refreshed["status"] == "conflicted"
    assert refreshed["evidence_event_ids"] == [
        "evt-dislike-after-correction",
        "evt-dislike-before-correction",
    ]

    await store.revert_relationship_correction(
        correction_id=corrected["correction"]["correction_id"],
        request_id="revert-like-with-refresh",
        actor_id="user:u1",
    )
    restored = await store.get_relationship(triple_id=opposite_id)
    assert restored["status"] == "active"
    assert restored["status_reason"] is None
    assert restored["deprecated_by"] is None
    assert restored["valid_to"] is None
    assert restored["evidence_event_ids"] == [
        "evt-dislike-after-correction",
        "evt-dislike-before-correction",
    ]
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute(
            """
            SELECT restored_at
            FROM memory_relationship_conflict_effects
            WHERE correction_id = ? AND victim_triple_id = ?
            """,
            (corrected["correction"]["correction_id"], opposite_id),
        ) as cursor:
            effect = await cursor.fetchone()
    assert effect is not None and effect[0] is not None


@pytest.mark.asyncio
async def test_future_relationship_conflict_preserves_waiting_evidence_and_reverts(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    now = time.time()
    opposite_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislike-initial",
        observed_at=now - 120,
    )
    target_id = await _edge(
        store,
        predicate="LIKES",
        object_id="food:udon",
        event_id="evt-like-udon",
        observed_at=now - 60,
    )
    effective_at = now + 600
    corrected = await store.apply_relationship_correction(
        triple_id=target_id,
        request_id="future-like-with-waiting-evidence",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "food:ramen", "object_type": "place"},
        effective_at=effective_at,
    )
    assert corrected is not None

    before_due_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislike-before-due",
        observed_at=effective_at - 10,
    )
    assert before_due_id == opposite_id
    before_due = await store.get_relationship(triple_id=opposite_id)
    assert before_due["status"] == "active"
    assert before_due["evidence_event_ids"] == [
        "evt-dislike-before-due",
        "evt-dislike-initial",
    ]

    delayed_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-dislike-after-due-before-runner",
        observed_at=effective_at + 10,
    )
    assert delayed_id == opposite_id
    delayed = await store.get_relationship(triple_id=opposite_id)
    assert delayed["status"] == "conflicted"

    with patch("time.time", return_value=effective_at + 20):
        processed = await store.process_memory_correction_jobs(limit=20)
        assert processed["activated"] == 1
        after_due = await store.list_current_relationships(
            subject_id="user:u1",
            effective_at=effective_at + 20,
        )
        assert {(item["predicate"], item["object_id"]) for item in after_due} == {
            ("LIKES", "food:ramen")
        }
        await store.revert_relationship_correction(
            correction_id=corrected["correction"]["correction_id"],
            request_id="revert-future-like-with-waiting-evidence",
            actor_id="user:u1",
        )

    restored = await store.get_relationship(triple_id=opposite_id)
    assert restored["status"] == "active"
    assert restored["valid_to"] is None
    assert restored["deprecated_by"] is None
    assert restored["evidence_event_ids"] == [
        "evt-dislike-after-due-before-runner",
        "evt-dislike-before-due",
        "evt-dislike-initial",
    ]


@pytest.mark.asyncio
async def test_future_relationship_conflict_keeps_old_facts_visible_until_effective_time(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    now = time.time()
    opposite_id = await _edge(
        store,
        predicate="DISLIKES",
        object_id="food:ramen",
        event_id="evt-future-dislikes",
        observed_at=now - 120,
    )
    target_id = await _edge(
        store,
        predicate="LIKES",
        object_id="food:udon",
        event_id="evt-future-likes",
        observed_at=now - 60,
    )
    effective_at = now + 600

    corrected = await store.apply_relationship_correction(
        triple_id=target_id,
        request_id="future-like-opposite-correction",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "food:ramen", "object_type": "place"},
        effective_at=effective_at,
    )

    assert corrected is not None
    before = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=now,
    )
    assert {(item["predicate"], item["object_id"]) for item in before} == {
        ("DISLIKES", "food:ramen"),
        ("LIKES", "food:udon"),
    }
    pending_opposite = await store.get_relationship(triple_id=opposite_id)
    assert pending_opposite["status"] == "active"

    with patch("time.time", return_value=effective_at + 1):
        committed_before_runner = await store.list_current_relationships(
            subject_id="user:u1",
        )
        current_claim_before_runner = await resolve_current_claim(
            store.db_path,
            correction=corrected["correction"],
        )
        assert {(item["predicate"], item["object_id"]) for item in committed_before_runner} == {
            ("DISLIKES", "food:ramen"),
            ("LIKES", "food:udon"),
        }
        assert current_claim_before_runner is not None
        assert current_claim_before_runner["triple_id"] == target_id
        processed = await store.process_memory_correction_jobs(limit=20)
        assert processed["activated"] == 1
        applied_opposite = await store.get_relationship(triple_id=opposite_id)
        assert applied_opposite["status"] == "deprecated"
        after = await store.list_current_relationships(
            subject_id="user:u1",
            effective_at=effective_at + 1,
        )
        assert {(item["predicate"], item["object_id"]) for item in after} == {
            ("LIKES", "food:ramen")
        }
        await store.revert_relationship_correction(
            correction_id=corrected["correction"]["correction_id"],
            request_id="revert-future-like-opposite",
            actor_id="user:u1",
        )
    restored = await store.get_relationship(triple_id=opposite_id)
    assert restored["status"] == "active"
    assert restored["valid_to"] is None


@pytest.mark.asyncio
async def test_relationship_request_id_retry_ignores_transport_only_fields(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    old_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    command = {
        "triple_id": old_id,
        "request_id": "relationship-idempotent-transport",
        "actor_id": "user:u1",
        "correction_kind": CorrectionKind.RECORD_ERROR,
        "replacement": {"object_id": "place:shanghai", "object_type": "place"},
        "reason": "  The original relationship was wrong  ",
        "audit_event_id": "audit-first",
    }

    first = await store.apply_relationship_correction(**command)
    second = await store.apply_relationship_correction(
        **{
            **command,
            "audit_event_id": "audit-retry",
            "expected_updated_at": -1.0,
        }
    )

    assert first is not None and second is not None
    assert first["created"] is True
    assert second["created"] is False
    assert first["correction"]["correction_id"] == second["correction"]["correction_id"]


@pytest.mark.asyncio
async def test_relationship_request_retry_ignores_later_conflict_rule_changes(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    old_id = await _edge(
        store,
        predicate="LIKES",
        object_id="topic:original",
        event_id="evt-original",
    )
    command = {
        "triple_id": old_id,
        "request_id": "relationship-idempotent-after-rule-change",
        "actor_id": "user:u1",
        "correction_kind": CorrectionKind.RECORD_ERROR,
        "replacement": {"object_id": "topic:replacement", "object_type": "place"},
    }

    first = await store.apply_relationship_correction(**command)
    await store.upsert_graph_conflict_rule(
        {
            "predicate": "LIKES",
            "opposite_predicates": ["HATES"],
            "opposite_resolution": "mark_conflicted",
        }
    )
    second = await store.apply_relationship_correction(**command)

    assert first is not None and second is not None
    assert first["created"] is True
    assert second["created"] is False
    assert first["correction"]["correction_id"] == second["correction"]["correction_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"triple_id": "triple:another"},
        {"actor_id": "user:another"},
        {"replacement": {"object_id": "place:beijing", "object_type": "place"}},
        {"reason": "A different reason"},
        {
            "scope": {
                "all_of": [
                    {
                        "dimension": "project",
                        "context_id": "ctx_project_" + "a" * 64,
                    }
                ]
            }
        },
        {"source_event_id": "evt:another"},
        {
            "correction_kind": CorrectionKind.SITUATION_CHANGED,
            "effective_at": time.time() + 3600,
        },
    ],
)
async def test_request_id_reuse_with_different_relationship_intent_conflicts(
    l2_store_with_schema,
    changes,
):
    store = l2_store_with_schema
    old_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    command = {
        "triple_id": old_id,
        "request_id": "relationship-request-bound-to-intent",
        "actor_id": "user:u1",
        "correction_kind": CorrectionKind.RECORD_ERROR,
        "replacement": {"object_id": "place:shanghai", "object_type": "place"},
        "reason": "The original relationship was wrong",
    }
    await store.apply_relationship_correction(**command)

    with pytest.raises(MemoryCorrectionConflictError, match="different correction"):
        await store.apply_relationship_correction(**{**command, **changes})


@pytest.mark.asyncio
async def test_relationship_request_id_reuse_with_different_effective_time_conflicts(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    old_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    effective_at = time.time() + 3600
    command = {
        "triple_id": old_id,
        "request_id": "relationship-request-bound-to-effective-time",
        "actor_id": "user:u1",
        "correction_kind": CorrectionKind.SITUATION_CHANGED,
        "replacement": {"object_id": "place:shanghai", "object_type": "place"},
        "effective_at": effective_at,
    }
    await store.apply_relationship_correction(**command)

    with pytest.raises(MemoryCorrectionConflictError, match="different correction"):
        await store.apply_relationship_correction(**{**command, "effective_at": effective_at + 60})


@pytest.mark.asyncio
async def test_user_forgotten_relationship_does_not_warm_on_replay(l2_store_with_schema):
    store = l2_store_with_schema
    triple_id = await _edge(store, object_id="place:hangzhou", event_id="evt-original")
    await store.forget_entity(entity_id="user:u1")

    replayed_id = await _edge(
        store,
        object_id="place:hangzhou",
        event_id="evt-replay",
    )

    assert replayed_id == triple_id
    replayed = await store.get_relationship(triple_id=triple_id)
    assert replayed["status"] == "archived"
    assert replayed["status_reason"] == "user_forget"


@pytest.mark.asyncio
async def test_situation_change_reactivates_a_closed_relationship_as_a_new_segment(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    tokyo_id = await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-original",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=tokyo_id,
        request_id="move-tokyo-to-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    assert first is not None
    shanghai_id = first["current_relationship"]["triple_id"]
    second = await store.apply_relationship_correction(
        triple_id=shanghai_id,
        request_id="move-shanghai-to-tokyo",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:tokyo", "object_type": "place"},
        effective_at=returned_at,
    )

    assert second is not None
    assert second["current_relationship"]["triple_id"] == tokyo_id
    assert second["current_relationship"]["valid_from"] == pytest.approx(returned_at)
    assert second["current_relationship"]["evidence_event_ids"] == []

    expected_objects = ("place:tokyo", "place:shanghai", "place:tokyo")
    for effective_at, expected_object in zip(
        (started_at + 50, moved_at + 50, returned_at + 50),
        expected_objects,
        strict=True,
    ):
        single = await store.list_current_relationships(
            subject_id="user:u1",
            effective_at=effective_at,
        )
        batch = await store.batch_list_current_relationships(
            entity_ids=["user:u1"],
            effective_at=effective_at,
        )
        assert [item["object_id"] for item in single] == [expected_object], effective_at
        assert [item["object_id"] for item in batch["user:u1"]] == [expected_object], effective_at

    timeline = await store.list_current_relationships(
        subject_id="user:u1",
        effective_range=(started_at, returned_at + 100),
        limit=10,
    )
    timeline.sort(key=lambda item: float(item["valid_from"] or 0.0))
    assert [item["object_id"] for item in timeline] == list(expected_objects)
    assert [item["valid_from"] for item in timeline] == pytest.approx(
        [started_at, moved_at, returned_at]
    )
    assert [item["valid_to"] for item in timeline[:2]] == pytest.approx([moved_at, returned_at])
    assert timeline[2]["valid_to"] is None
    tokyo_segments = [item for item in timeline if item["triple_id"] == tokyo_id]
    assert len(tokyo_segments) == 2
    assert len({item["_governed_version_id"] for item in tokyo_segments}) == 2

    history = await store.get_relationship_correction_history(triple_id=tokyo_id)
    assert [(item["object_id"], item["status"]) for item in history["versions"]] == [
        ("place:tokyo", "active"),
        ("place:tokyo", "deprecated"),
        ("place:shanghai", "active"),
        ("place:shanghai", "deprecated"),
        ("place:tokyo", "active"),
    ]


@pytest.mark.asyncio
async def test_recurring_relationship_evidence_stays_in_its_valid_segment(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    tokyo_id = await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-original",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=tokyo_id,
        request_id="evidence-move-to-shanghai",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    assert first is not None
    shanghai_id = first["current_relationship"]["triple_id"]
    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-history",
        observed_at=started_at + 20,
    )
    second = await store.apply_relationship_correction(
        triple_id=shanghai_id,
        request_id="evidence-return-to-tokyo",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:tokyo", "object_type": "place"},
        effective_at=returned_at,
    )
    assert second is not None

    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-gap",
        observed_at=moved_at + 20,
    )
    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-current",
        observed_at=returned_at + 20,
    )
    await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-shanghai-history",
        observed_at=moved_at + 20,
    )
    await _edge(
        store,
        object_id="place:shanghai",
        event_id="evt-shanghai-late",
        observed_at=returned_at + 20,
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            "UPDATE knowledge_graph SET expires_at = ? WHERE triple_id = ?",
            (returned_at + 30, tokyo_id),
        )
        await db.commit()
    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-expired",
        observed_at=returned_at + 40,
    )

    tokyo = await store.get_relationship(triple_id=tokyo_id)
    shanghai = await store.get_relationship(triple_id=shanghai_id)
    assert tokyo["status"] == "active"
    assert tokyo["evidence_event_ids"] == ["evt-tokyo-current"]
    assert shanghai["status"] == "deprecated"
    assert shanghai["evidence_event_ids"] == ["evt-shanghai-history"]

    first_tokyo = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=started_at + 50,
    )
    historical_shanghai = await store.list_current_relationships(
        subject_id="user:u1",
        effective_at=moved_at + 50,
    )
    assert first_tokyo[0]["evidence_event_ids"] == [
        "evt-tokyo-history",
        "evt-tokyo-original",
    ]
    assert historical_shanghai[0]["evidence_event_ids"] == ["evt-shanghai-history"]


@pytest.mark.asyncio
async def test_reverting_a_relationship_cycle_keeps_only_original_segment_evidence(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    started_at = time.time() - 1_000
    moved_at = started_at + 100
    returned_at = started_at + 200
    tokyo_id = await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-original",
        observed_at=started_at,
    )
    first = await store.apply_relationship_correction(
        triple_id=tokyo_id,
        request_id="revert-cycle-first",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:shanghai", "object_type": "place"},
        effective_at=moved_at,
    )
    assert first is not None
    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-history",
        observed_at=started_at + 20,
    )
    second = await store.apply_relationship_correction(
        triple_id=first["current_relationship"]["triple_id"],
        request_id="revert-cycle-second",
        actor_id="user:u1",
        correction_kind=CorrectionKind.SITUATION_CHANGED,
        replacement={"object_id": "place:tokyo", "object_type": "place"},
        effective_at=returned_at,
    )
    assert second is not None
    await _edge(
        store,
        object_id="place:tokyo",
        event_id="evt-tokyo-second-segment",
        observed_at=returned_at + 20,
    )

    await store.revert_relationship_correction(
        correction_id=second["correction"]["correction_id"],
        request_id="undo-cycle-second",
        actor_id="user:u1",
    )
    reverted = await store.revert_relationship_correction(
        correction_id=first["correction"]["correction_id"],
        request_id="undo-cycle-first",
        actor_id="user:u1",
    )

    assert reverted is not None
    assert reverted["current_relationship"]["triple_id"] == tokyo_id
    assert reverted["current_relationship"]["status"] == "active"
    assert reverted["current_relationship"]["evidence_event_ids"] == [
        "evt-tokyo-history",
        "evt-tokyo-original",
    ]


@pytest.mark.asyncio
async def test_relationship_reactivation_rejects_unsafe_existing_rows(
    l2_store_with_schema,
):
    store = l2_store_with_schema

    active_target = await _edge(
        store,
        predicate="LIKES",
        object_id="place:active-target",
        event_id="evt-active-target",
    )
    await _edge(
        store,
        predicate="LIKES",
        object_id="place:active-replacement",
        event_id="evt-active-replacement",
    )
    with pytest.raises(MemoryCorrectionConflictError):
        await store.apply_relationship_correction(
            triple_id=active_target,
            request_id="reject-active-replacement",
            actor_id="user:u1",
            correction_kind=CorrectionKind.RECORD_ERROR,
            replacement={"object_id": "place:active-replacement", "object_type": "place"},
        )

    rejected_target = await _edge(
        store,
        predicate="LIKES",
        object_id="place:rejected-target",
        event_id="evt-rejected-target",
    )
    rejected_replacement = await _edge(
        store,
        predicate="LIKES",
        object_id="place:rejected-replacement",
        event_id="evt-rejected-replacement",
    )
    await store.reject_edge(triple_id=rejected_replacement)
    with pytest.raises(MemoryCorrectionConflictError):
        await store.apply_relationship_correction(
            triple_id=rejected_target,
            request_id="reject-user-rejected-replacement",
            actor_id="user:u1",
            correction_kind=CorrectionKind.RECORD_ERROR,
            replacement={
                "object_id": "place:rejected-replacement",
                "object_type": "place",
            },
        )

    forgotten_target = await _edge(
        store,
        predicate="LIKES",
        object_id="place:forgotten-target",
        event_id="evt-forgotten-target",
    )
    forgotten_replacement = await _edge(
        store,
        predicate="LIKES",
        object_id="place:forgotten-replacement",
        event_id="evt-forgotten-replacement",
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph
            SET status = 'archived', status_reason = 'user_forget'
            WHERE triple_id = ?
            """,
            (forgotten_replacement,),
        )
        await db.commit()
    with pytest.raises(MemoryCorrectionConflictError):
        await store.apply_relationship_correction(
            triple_id=forgotten_target,
            request_id="reject-forgotten-replacement",
            actor_id="user:u1",
            correction_kind=CorrectionKind.RECORD_ERROR,
            replacement={
                "object_id": "place:forgotten-replacement",
                "object_type": "place",
            },
        )

    started_at = time.time() - 1_000
    overlap_target = await _edge(
        store,
        predicate="LIKES",
        object_id="place:overlap-target",
        event_id="evt-overlap-target",
        observed_at=started_at,
    )
    overlap_replacement = await _edge(
        store,
        predicate="LIKES",
        object_id="place:overlap-replacement",
        event_id="evt-overlap-replacement",
        observed_at=started_at,
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            UPDATE knowledge_graph
            SET status = 'deprecated', status_reason = 'user_correction', valid_to = ?
            WHERE triple_id = ?
            """,
            (started_at + 200, overlap_replacement),
        )
        await db.commit()
    with pytest.raises(MemoryCorrectionConflictError, match="overlaps"):
        await store.apply_relationship_correction(
            triple_id=overlap_target,
            request_id="reject-overlapping-replacement",
            actor_id="user:u1",
            correction_kind=CorrectionKind.SITUATION_CHANGED,
            replacement={
                "object_id": "place:overlap-replacement",
                "object_type": "place",
            },
            effective_at=started_at + 100,
        )
