"""Exercise preference source retraction against persisted L1 and L2 evidence."""

from __future__ import annotations

import asyncio
import multiprocessing
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from magi.config import get_config
from magi.memory.evidence.independence import independent_evidence_key
from magi.memory.l2.assertions.occurrence_stats import (
    ClaimRouteValueKey,
    load_routed_claim_occurrence_stats,
)
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.l2.store import L2CognitionStore

from ..test_durable_forgetting import _build_memory, _event
from .corrections.test_claim_promotion_forgetting import (
    _ROUTE_KEY,
    _materialized_assertion,
    _seed_routed_claim,
)
from .test_preference_exclusions import _open
from .test_preference_lifecycle import _claim_response, _ingest_response


_FOOD = ClaimRouteValueKey(
    target_slot_key="assertion:user:u1:preference_profile:food_preference",
    value_fingerprint="value:rice",
)


def _replay_preference_deletion(directory: Path, event_id: str, expected: dict[str, Any]) -> None:
    async def replay() -> None:
        memory = _build_memory(directory)
        await memory.initialize(start_workers=False)
        try:
            store = memory.l2
            assert store is not None
            assertion_id = expected["assertion_id"]
            assert await memory.forget_source_event(event_id)
            assert await store.get_tom_assertion(assertion_id=assertion_id) == expected
            repeated = await store.forget_source_events([event_id], reason="user_delete_event")
            assert repeated["tom_trait_assertions"] == 0
            assert await store.get_tom_assertion(assertion_id=assertion_id) == expected
        finally:
            await memory.shutdown()

    asyncio.run(replay())


@pytest.fixture
def observable_support_curve(monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep 50, 98, 99 and 100 supports distinguishable under the production state machine.
    config = get_config().model_copy(deep=True)
    config.agent.memory.l2.assertion.confidence_base = 0.70
    config.agent.memory.l2.assertion.confidence_slope = 0.002
    monkeypatch.setattr("magi.config.get_config", lambda: config)


@pytest.mark.asyncio
@pytest.mark.parametrize("routed", [False, True], ids=["direct", "routed-claim"])
async def test_retracting_one_of_100_independent_preference_sources(
    tmp_path: Path,
    observable_support_curve: None,
    routed: bool,
) -> None:
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    events = [f"event-{number:03}" for number in range(100)]
    duplicate = "other-import-of-event-001"
    first_event_at = time.time() - 200
    materialized_at = first_event_at + 70
    try:
        store = memory.l2
        assert store is not None and memory.l1 is not None
        for index, event_id in enumerate([*events, duplicate]):
            content = f"I prefer jazz, entry {1 if event_id == duplicate else index}"
            event = replace(
                _event(event_id, content=content, timestamp=first_event_at + index / 10),
                source="history_import",
            )
            await memory.l1.store(event)
        assertion_id = await _materialized_assertion(
            store, event_ids=[*events, duplicate], observed_at=materialized_at
        )
        # A second projection exercises the bounded current-row display list.
        assert (
            await _materialized_assertion(store, event_ids=[duplicate], observed_at=materialized_at)
            == assertion_id
        )
        await memory.l1.store(_event("unrelated", timestamp=first_event_at))
        unrelated_id = await _materialized_assertion(
            store,
            event_ids=["unrelated"],
            trait_name="food_preference",
            trait_value="rice",
            route_key=_FOOD,
        )
        unrelated = await store.get_tom_assertion(assertion_id=unrelated_id)
        before = await store.get_tom_assertion(assertion_id=assertion_id)
        assert before is not None and events[0] not in before["evidence_events"]
        assert await store.count_independent_evidence([*events, duplicate]) == 100

        if routed:
            records = await memory.l1.get_evidence_records([*events, duplicate])
            for index, event_id in enumerate([*events, duplicate]):
                await _seed_routed_claim(
                    store.db_path,
                    claim_id=f"claim:{event_id}",
                    event_id=event_id,
                    event_time=first_event_at + index / 10,
                    created_at=materialized_at,
                    assertion_id=assertion_id,
                    independent_key=independent_evidence_key(records[event_id]),
                )

        assert await memory.forget_source_event(events[0])
        after = await store.get_tom_assertion(assertion_id=assertion_id)
        assert after is not None
        assert after["assertion_id"] == assertion_id and after["updated_at"] >= before["updated_at"]
        assert len(after["evidence_events"]) == 50
        assert after["confidence_score"] == pytest.approx(0.70 + 0.002 * 98)
        assert after["status"] in {"corroborated", "stable"}
        assert await store.get_tom_assertion(assertion_id=unrelated_id) == unrelated
        if routed:
            stats = (await load_routed_claim_occurrence_stats(store.db_path, keys=[_ROUTE_KEY]))[
                _ROUTE_KEY
            ]
            assert stats.evidence_count == 99
    finally:
        await memory.shutdown()

    child = multiprocessing.get_context("spawn").Process(
        target=_replay_preference_deletion, args=(tmp_path, events[0], after),
    )
    child.start()
    try:
        await asyncio.to_thread(child.join, 45)
        assert child.exitcode == 0, f"Preference deletion replay did not finish successfully: {child.exitcode}"
    finally:
        if child.is_alive():
            child.kill()
            await asyncio.to_thread(child.join)
        child.close()

    reopened = _build_memory(tmp_path)
    await reopened.initialize(start_workers=False)
    try:
        store = reopened.l2
        assert store is not None
        assert await store.get_tom_assertion(assertion_id=assertion_id) == after

        await store.reconcile_entity(entity_id="user:u1", entity_type="user")
        reconciled = await store.get_tom_assertion(assertion_id=assertion_id)
        assert reconciled is not None
        assert reconciled["confidence_score"] == pytest.approx(after["confidence_score"])
        assert reconciled["status"] == after["status"]
        assert reconciled["evidence_events"] == after["evidence_events"]

        # Removing one copy still leaves another event in its independent evidence group.
        assert await reopened.forget_source_event(duplicate)
        surviving = await store.get_tom_assertion(assertion_id=assertion_id)
        assert surviving is not None
        assert surviving["confidence_score"] == pytest.approx(after["confidence_score"])
        assert duplicate not in surviving["evidence_events"]
        assert await reopened.forget_source_event(events[1])
        remaining = await store.get_tom_assertion(assertion_id=assertion_id)
        assert remaining is not None
        assert remaining["confidence_score"] == pytest.approx(0.70 + 0.002 * 97)
    finally:
        await reopened.shutdown()


@pytest.mark.asyncio
async def test_collectively_projected_preference_uses_all_surviving_claims(
    l2_store_with_schema: L2CognitionStore,
    observable_support_curve: None,
) -> None:
    store = l2_store_with_schema
    events = ["claim-source-a", "claim-source-b", "claim-source-c", "claim-source-d"]
    materialized = await _materialized_assertion(store, event_ids=events[:2])
    now = time.time()
    for index, event_id in enumerate(events):
        await _seed_routed_claim(
            store.db_path,
            claim_id=f"claim:{event_id}",
            event_id=event_id,
            event_time=now - 100 + index,
            created_at=now - 60,
            assertion_id=materialized if index < 2 else None,
            independent_key=event_id,
        )

    assert await store.tombstone_source_events(events[:1], reason="user_delete_event") == 1
    after_tombstone = await store.get_tom_assertion(assertion_id=materialized)
    assert after_tombstone is not None
    assert after_tombstone["evidence_events"] == events[1:]
    assert after_tombstone["confidence_score"] == pytest.approx(0.70 + 0.002 * 2)

    await store.forget_source_events(events[:1], reason="user_delete_event")
    after_cleanup = await store.get_tom_assertion(assertion_id=materialized)
    assert after_cleanup is not None
    assert after_cleanup["evidence_events"] == events[1:]
    assert after_cleanup["confidence_score"] == pytest.approx(after_tombstone["confidence_score"])
    reopened = L2CognitionStore(db_path=store.db_path)
    await reopened.initialize()
    await reopened.forget_source_events(events[:1], reason="user_delete_event")
    assert await reopened.get_tom_assertion(assertion_id=materialized) == after_cleanup


@pytest.mark.asyncio
async def test_forget_last_source_preserves_only_personally_confirmed_preference(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    event_id = "shared-meal-source"
    confirmed_id = await _materialized_assertion(store, event_ids=[event_id])
    inferred_id = await _materialized_assertion(
        store,
        event_ids=[event_id],
        trait_name="food_preference",
        trait_value="rice",
        route_key=_FOOD,
    )
    confirmed = await store.apply_user_feedback(assertion_id=confirmed_id, feedback="confirmed")
    assert confirmed is not None
    await store.forget_source_events([event_id], reason="user_delete_event")

    reopened = L2CognitionStore(db_path=store.db_path)
    await reopened.initialize()
    current = await reopened.list_current_assertions(entity_id="user:u1")
    assert {row["assertion_id"] for row in current} == {confirmed_id}
    survivor = current[0]
    assert survivor["trait_value"] == "jazz"
    assert survivor["user_feedback"] == "confirmed"
    assert survivor["evidence_events"] == []
    assert survivor["confidence_score"] == confirmed["confidence_score"]
    inferred = await reopened.get_tom_assertion(assertion_id=inferred_id)
    assert inferred is not None and inferred["status"] == "archived"
    assert inferred["evidence_events"] == []
    await reopened.forget_source_events([event_id], reason="user_delete_event")
    assert await reopened.list_current_assertions(entity_id="user:u1") == current


@pytest.mark.asyncio
async def test_forget_chat_with_two_preferences_keeps_only_the_confirmed_one(
    tmp_path: Path,
) -> None:
    memory, adapter = await _open(tmp_path)
    try:
        event_id = "two-preferences"
        text = "我喜欢安静的地方，也喜欢苦咖啡。"
        response = _claim_response(event_id, text, target="安静的地方", text_target=True)
        other = _claim_response(event_id, text, target="苦咖啡", text_target=True)
        response["fact_claims"].extend(other["fact_claims"])
        await _ingest_response(memory, adapter, event_id, text, response)
        store = memory.l2
        assert store is not None
        current = await store.list_current_assertions(entity_id="user:u1")
        assert len(current) == 2
        confirmed_id, inferred_id = (row["assertion_id"] for row in current)
        assert await store.apply_user_feedback(assertion_id=confirmed_id, feedback="confirmed")
        assert await memory.forget_source_event(event_id)

        remaining = await store.list_current_assertions(entity_id="user:u1")
        assert [row["assertion_id"] for row in remaining] == [confirmed_id]
        assert remaining[0]["user_feedback"] == "confirmed"
        assert remaining[0]["evidence_events"] == []
        archived = await store.get_tom_assertion(assertion_id=inferred_id)
        assert archived is not None and archived["status"] == "archived"
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_forgetting_the_correction_source_withdraws_its_replacement_preference(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    original = await _materialized_assertion(store, event_ids=["original-source"])
    applied = await store.apply_assertion_correction(
        assertion_id=original,
        request_id="change-jazz-to-folk",
        actor_id="user:u1",
        correction_kind=CorrectionKind.RECORD_ERROR,
        replacement_value="folk",
        source_event_id="correction-source",
    )
    assert applied is not None
    replacement_id = applied["correction"]["replacement_target_id"]
    current = await store.list_current_assertions(entity_id="user:u1")
    assert [row["assertion_id"] for row in current] == [replacement_id]
    await store.forget_source_events(["correction-source"], reason="user_delete_event")
    remaining = await store.list_current_assertions(entity_id="user:u1")
    assert [row["assertion_id"] for row in remaining] == [original]
    assert remaining[0]["trait_value"] == "jazz"
