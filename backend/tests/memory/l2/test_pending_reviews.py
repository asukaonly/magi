"""Governed pending-memory review persistence and resolution tests."""

from __future__ import annotations

from _shared.memory_api import MemoryApiStub

import asyncio
import sqlite3

import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.memory.l2.claims.identity import derive_claim_identity_key
from magi.memory.l2.claims.models import (
    ClaimEvidenceInput,
    GroundedClaimInput,
    ProjectionOutcomeInput,
)
from magi.memory.l2.claims.outcomes import ClaimTargetOutcomeContext
from magi.memory.l2.claims.reprojection_write import reproject_claim_route
from magi.memory.l2.models import L2ProjectionLease, derive_projection_attempt_key
from magi.memory.l2.reviews import PendingReviewProposal
from magi.memory.l2.reviews.repository import PendingReviewConflictError
from magi.memory.l2.semantic_routing import (
    ROUTE_CONTRACT_VERSION,
    SemanticRouteInput,
    derive_semantic_route,
)


async def _running_lease(store, event_id: str) -> L2ProjectionLease:  # type: ignore[no-untyped-def]
    return (await _running_leases(store, [event_id]))[0]


async def _running_leases(store, event_ids: list[str]) -> list[L2ProjectionLease]:  # type: ignore[no-untyped-def]
    for event_id in event_ids:
        await store.enqueue_projection_job(
            event_id=event_id,
            source="chat",
            event_type="UserMessage",
        )
    rows = await store.claim_projection_jobs(
        consumer_name="review-test",
        limit=len(event_ids),
    )
    leases = [
        L2ProjectionLease(
            event_id=str(row["event_id"]),
            lease_token=str(row["lease_token"]),
            attempt_count=int(row["attempt_count"]),
        )
        for row in rows
    ]
    assert await store.bind_projection_job_batch(leases, consumer_name="review-test") == len(
        leases
    )
    assert await store.mark_projection_jobs_running(leases, consumer_name="review-test") == len(
        leases
    )
    return leases


async def _ground_claim(
    store,  # type: ignore[no-untyped-def]
    *,
    event_id: str,
    leases: list[L2ProjectionLease],
    value: str = "今年秋天去海边",
    predicate: str = "PLANS_TO",
    fact_kind: str = "future_intent",
    object_type: str = "activity",
    temporal_cue: str = "one_off",
    evidence_rule_version: int = 2,
) -> str:
    identity = derive_claim_identity_key(
        extractor_contract_version=4,
        evidence_rule_version=evidence_rule_version,
        user_id="u1",
        subject_ref="user:u1",
        subject_type="user",
        canonical_predicate=predicate,
        fact_kind=fact_kind,
        object_type=object_type,
        polarity="positive",
        specificity="concrete",
        temporal_cue=temporal_cue,
        fact_valid_from=None,
        fact_valid_to=None,
        target_from=None,
        target_to=None,
        raw_time_frame={"raw": "秋天", "resolution": "unresolved_text"},
        evidence_mode="direct",
        object_surface=value,
        object_value=value,
        supporting_event_ids=[event_id],
        antecedent_event_ids=[],
    )
    stored = await store.upsert_grounded_claim(
        claim=GroundedClaimInput(
            identity_key=identity,
            extractor_contract_version=4,
            evidence_rule_version=evidence_rule_version,
            origin_attempt_key=derive_projection_attempt_key(leases),
            profile_id="chat.user_message",
            user_id="u1",
            subject_ref="user:u1",
            subject_type="user",
            canonical_predicate=predicate,
            fact_kind=fact_kind,
            object_type=object_type,
            polarity="positive",
            specificity="concrete",
            confidence=0.9,
            object_value=value,
            object_surface=value,
            temporal_cue=temporal_cue,
            raw_time_frame={"raw": "秋天", "resolution": "unresolved_text"},
        ),
        evidence=[
            ClaimEvidenceInput(
                event_id=event_id,
                link_role="supporting",
                required_for_grounding=False,
                event_time=1_780_000_000.0,
                timestamp_confidence="approximate_recorded",
                timestamp_quality="approximate_recorded",
                timestamp_anchor_source="file_mtime",
                evidence_rule_version=evidence_rule_version,
                evidence_mode="direct",
                source_type="history_import",
                source_domain="user_authored",
                author_type="user",
            )
        ],
        projection_leases=leases,
    )
    return str(stored["claim_id"])


async def _append_route_receipt(
    store,  # type: ignore[no-untyped-def]
    *,
    claim_id: str,
    leases: list[L2ProjectionLease],
    value: str = "今年秋天去海边",
    predicate: str = "PLANS_TO",
    fact_kind: str = "future_intent",
    object_type: str = "activity",
    temporal_cue: str = "one_off",
    object_entity_id: str | None = None,
) -> None:
    route = derive_semantic_route(
        SemanticRouteInput(
            claim_id=claim_id,
            subject_id="user:u1",
            subject_type="user",
            canonical_predicate=predicate,
            fact_kind=fact_kind,
            object_type=object_type,
            object_value=value,
            object_entity_id=object_entity_id,
            temporal_cue=temporal_cue,
            specificity="concrete",
            target_from=None,
            target_to=None,
            raw_time_expression="秋天",
            time_resolution="unresolved_text",
            time_frame={"raw": "秋天", "resolution": "unresolved_text"},
        )
    )
    await store.append_claim_projection_outcome(
        ProjectionOutcomeInput(
            claim_id=claim_id,
            attempt_key=derive_projection_attempt_key(leases),
            target_kind="route",
            target_id=route.route_key or "predicate:PLANS_TO",
            target_slot_key=route.slot_key,
            route_contract_version=ROUTE_CONTRACT_VERSION,
            outcome=route.disposition.value,
            reason_code=route.reason_code,
            details={
                "semantic_route_id": route.semantic_route_id,
                "family": route.family,
                "trait_code": route.trait_code,
                "object_role": route.object_role.value,
                "value_fingerprint": route.value_fingerprint,
                "semantic_target_key": route.semantic_target_key,
                "object_surface": route.object_surface,
                "normalized_target_text": route.normalized_target_text,
                "target_entity_type": route.target_entity_type,
                "goal_lineage_key": route.goal_lineage_key,
                "target_window_key": route.target_window_key,
                "scope_key": route.scope_key,
            },
        ),
        projection_leases=leases,
    )


def _proposal(*claim_ids: str) -> PendingReviewProposal:
    return PendingReviewProposal(
        subject_id="user:u1",
        kind="goal_currentness",
        slot_key="goal-slot:seaside",
        value_fingerprint="goal-value:seaside",
        semantic_lineage_key="goal-lineage:seaside",
        claim_ids=tuple(claim_ids),
        reason_code="goal_ambiguous_time",
        proposed={
            "entity_id": "user:u1",
            "entity_type": "user",
            "trait_family": "goal_profile",
            "trait_name": "goal.intent",
            "trait_value": "今年秋天去海边",
            "confidence_score": 0.9,
            "evidence_events": [],
            "volatility_index": 0.2,
            "source_domain": "user_authored",
            "inference_depth": "explicit",
            "validation_state": "tentative",
            "first_inferred_at": 1_780_000_000.0,
            "last_validated_at": 1_780_000_000.0,
            "target_scope": "global",
            "temporal_scope": "persistent",
            "decay_policy": "evidence_only",
            "decay_anchor_at": 1_780_000_000.0,
            "semantic_route_slot_key": "goal-slot:seaside",
            "semantic_lineage_key": "goal-lineage:seaside",
            "target_window": {"raw": "秋天", "resolution": "unresolved_text"},
            "natural_summary": "用户想在秋天去海边，但年份尚不明确。",
        },
        route_contract_version=5,
        evidence_rule_version=2,
    )


async def _create_review(store, event_id: str = "event-review"):  # type: ignore[no-untyped-def]
    lease = await _running_lease(store, event_id)
    leases = [lease]
    claim_id = await _ground_claim(store, event_id=event_id, leases=leases)
    await _append_route_receipt(store, claim_id=claim_id, leases=leases)
    context = ClaimTargetOutcomeContext.for_claim(
        claim_id=claim_id,
        attempt_key=derive_projection_attempt_key([lease]),
        route_contract_version=5,
    )
    result = await store.upsert_pending_review_with_receipt(
        _proposal(claim_id),
        claim_outcome_context=context,
        projection_leases=leases,
    )
    return result, claim_id, lease


@pytest.mark.asyncio
async def test_identical_review_replay_is_a_timestamp_noop(l2_store_with_schema) -> None:
    first, claim_id, lease = await _create_review(l2_store_with_schema)
    before = (await l2_store_with_schema.list_pending_reviews())[0]
    second = await l2_store_with_schema.upsert_pending_review_with_receipt(
        _proposal(claim_id),
        claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
            claim_id=claim_id,
            attempt_key=derive_projection_attempt_key([lease]),
            route_contract_version=5,
        ),
        projection_leases=[lease],
    )
    after = (await l2_store_with_schema.list_pending_reviews())[0]

    assert first.review_id == second.review_id
    assert second.created is False
    assert second.changed is False
    assert before["version"] == after["version"] == 1
    assert before["updated_at"] == after["updated_at"]


@pytest.mark.asyncio
async def test_review_write_and_claim_receipt_roll_back_together(
    l2_store_with_schema,
    monkeypatch,
) -> None:
    lease = await _running_lease(l2_store_with_schema, "event-review-rollback")
    claim_id = await _ground_claim(
        l2_store_with_schema,
        event_id="event-review-rollback",
        leases=[lease],
    )

    async def fail_receipt(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("receipt failed")

    monkeypatch.setattr(
        "magi.memory.l2.reviews.repository.append_claim_target_outcomes_on_connection",
        fail_receipt,
    )
    with pytest.raises(RuntimeError, match="receipt failed"):
        await l2_store_with_schema.upsert_pending_review_with_receipt(
            _proposal(claim_id),
            claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
                claim_id=claim_id,
                attempt_key=derive_projection_attempt_key([lease]),
                route_contract_version=5,
            ),
            projection_leases=[lease],
        )

    assert await l2_store_with_schema.list_pending_reviews() == []


@pytest.mark.asyncio
async def test_confirm_review_atomically_creates_authoritative_assertion(
    l2_store_with_schema,
) -> None:
    review, claim_id, _lease = await _create_review(l2_store_with_schema)

    resolved = await l2_store_with_schema.resolve_pending_review(
        review_id=review.review_id,
        action="confirm",
        expected_version=1,
        resolved_by="user:u1",
        resolution_event_id="review-event-confirm",
        route_contract_version=5,
        evidence_rule_version=2,
    )

    assert resolved.status == "confirmed"
    assert resolved.version == 2
    assert resolved.assertion_id
    assert await l2_store_with_schema.list_pending_reviews() == []
    confirmed = await l2_store_with_schema.list_pending_reviews(status="confirmed")
    assert confirmed[0]["resolution_action"] == "confirm"
    assertions = await l2_store_with_schema.list_current_assertions(entity_id="user:u1")
    assertion = next(item for item in assertions if item["assertion_id"] == resolved.assertion_id)
    assert assertion["authority_ref"] == review.review_id
    assert assertion["source_domain"] == "user_feedback"
    outcomes = await l2_store_with_schema.list_claim_projection_outcomes(claim_id=claim_id)
    assert {item["target_kind"] for item in outcomes} == {"route", "review", "assertion"}


@pytest.mark.asyncio
async def test_confirmation_rolls_back_assertion_when_claim_receipt_fails(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    review, claim_id, _lease = await _create_review(store)
    before = await store.list_claim_projection_outcomes(claim_id=claim_id)
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            CREATE TRIGGER fail_assertion_receipt BEFORE INSERT ON l2_claim_projection_outcomes
            WHEN NEW.target_kind = 'assertion' AND EXISTS (
                SELECT 1 FROM tom_trait_assertions
                WHERE assertion_id = NEW.target_id AND source_domain = 'user_feedback'
                  AND user_feedback = 'confirm'
            )
            BEGIN SELECT RAISE(ABORT, 'assertion receipt failed'); END
            """
        )
        await db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="assertion receipt failed"):
        await store.resolve_pending_review(
            review_id=review.review_id,
            action="confirm",
            expected_version=1,
            resolved_by="user:u1",
            resolution_event_id="review-event-rollback",
            route_contract_version=5,
            evidence_rule_version=2,
        )

    (pending,) = await store.list_pending_reviews()
    assert (pending["review_id"], pending["version"]) == (review.review_id, 1)
    assert await store.list_current_assertions(entity_id="user:u1") == []
    assert await store.list_claim_projection_outcomes(claim_id=claim_id) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("winner_action", ["confirm", "reject"])
async def test_review_resolution_uses_optimistic_concurrency(
    l2_store_with_schema, monkeypatch, winner_action
):
    import json
    from tests._shared.sqlite_contention import hold_first_transaction
    from magi.memory.l2.reviews import repository

    store = l2_store_with_schema
    review, claim_id, _lease = await _create_review(store, "event-review-concurrency")
    gate = hold_first_transaction(monkeypatch, repository)

    async def resolve(action, event_id):
        return await store.resolve_pending_review(
            review_id=review.review_id,
            action=action,
            expected_version=1,
            resolved_by="user:u1",
            resolution_event_id=event_id,
            route_contract_version=5,
            evidence_rule_version=2,
        )

    tasks = [asyncio.create_task(resolve(winner_action, "review-event-win"))]
    try:
        await asyncio.wait_for(gate.first_locked.wait(), timeout=2)
        tasks.append(
            asyncio.create_task(
                resolve("reject" if winner_action == "confirm" else "confirm", "review-event-lose")
            )
        )
        await asyncio.wait_for(gate.second_attempted.wait(), timeout=2)
        assert all(not task.done() for task in tasks)
    finally:
        gate.release_first.set()
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=5)
    status = "confirmed" if winner_action == "confirm" else "rejected"
    assert results[0].status == status and results[0].version == 2
    assert isinstance(results[1], PendingReviewConflictError)
    assert await store.list_pending_reviews() == []
    rows = await store.list_pending_reviews(status=status)
    assert len(rows) == 1
    assert (
        rows[0]["review_id"],
        rows[0]["version"],
        rows[0]["resolution_action"],
        rows[0]["resolution_event_id"],
    ) == (review.review_id, 2, winner_action, "review-event-win")
    assertions = await store.list_current_assertions(entity_id="user:u1")
    if winner_action == "confirm":
        assert len(assertions) == 1
        assert (
            assertions[0]["assertion_id"],
            assertions[0]["authority_ref"],
            assertions[0]["source_domain"],
        ) == (results[0].assertion_id, review.review_id, "user_feedback")
    else:
        assert assertions == [] and results[0].assertion_id is None
    outcomes = await store.list_claim_projection_outcomes(claim_id=claim_id)
    resolved = [
        row for row in outcomes if row["attempt_key"] == f"review-resolve:{review.review_id}:v1"
    ]
    assert {row["target_kind"] for row in resolved} == (
        {"review", "assertion"} if winner_action == "confirm" else {"review"}
    )
    assert len(resolved) == (2 if winner_action == "confirm" else 1)
    receipt = next(row for row in resolved if row["target_kind"] == "review")
    assert receipt["outcome"] == status and receipt["reason_code"] == f"user_{winner_action}"
    assert json.loads(receipt["details_json"]) == {"resolution_event_id": "review-event-win"}
    assert "review-event-lose" not in json.dumps(outcomes)


@pytest.mark.asyncio
async def test_confirm_with_edit_creates_a_user_owned_slot(l2_store_with_schema) -> None:
    review, claim_id, _lease = await _create_review(
        l2_store_with_schema,
        "event-review-edit",
    )

    resolved = await l2_store_with_schema.resolve_pending_review(
        review_id=review.review_id,
        action="confirm_with_edit",
        expected_version=1,
        resolved_by="user:u1",
        resolution_event_id="review-event-edit",
        edit={"trait_value": "明年春天去海边"},
        route_contract_version=5,
        evidence_rule_version=2,
    )

    assertions = await l2_store_with_schema.list_current_assertions(entity_id="user:u1")
    assertion = next(item for item in assertions if item["assertion_id"] == resolved.assertion_id)
    assert assertion["trait_value"] == "明年春天去海边"
    assert assertion["natural_summary"] == ""
    assert assertion["slot_key"].startswith("review-edit-slot:")
    outcomes = await l2_store_with_schema.list_claim_projection_outcomes(claim_id=claim_id)
    assertion_receipt = next(item for item in outcomes if item["target_kind"] == "assertion")
    assert assertion_receipt["target_slot_key"] == assertion["slot_key"]


@pytest.mark.asyncio
async def test_review_store_rejects_description_edits_without_resolving_review(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    review, _claim_id, _lease = await _create_review(store, "event-review-summary-edit")

    with pytest.raises(ValueError, match="unsupported fields"):
        await store.resolve_pending_review(
            review_id=review.review_id,
            action="confirm_with_edit",
            expected_version=1,
            resolved_by="user:u1",
            resolution_event_id="review-event-summary-edit",
            edit={"trait_value": "明年春天去海边", "natural_summary": "用户计划明天去海边。"},
            route_contract_version=5,
            evidence_rule_version=2,
        )

    pending = await store.list_pending_reviews(subject_id="user:u1")
    assert len(pending) == 1
    assert pending[0]["review_id"] == review.review_id
    assert pending[0]["status"] == "pending"
    assert pending[0]["version"] == 1
    assert pending[0]["proposed"]["trait_value"] == "今年秋天去海边"
    assert pending[0]["proposed"]["natural_summary"] == "用户想在秋天去海边，但年份尚不明确。"
    assert await store.list_current_assertions(entity_id="user:u1") == []


@pytest.mark.asyncio
async def test_source_forgetting_reconciles_then_closes_shared_review(
    l2_store_with_schema,
) -> None:
    event_ids = ["event-review-shared-a", "event-review-shared-b"]
    leases = await _running_leases(l2_store_with_schema, event_ids)
    claim_ids: list[str] = []
    for event_id in event_ids:
        claim_id = await _ground_claim(
            l2_store_with_schema,
            event_id=event_id,
            leases=leases,
        )
        await _append_route_receipt(
            l2_store_with_schema,
            claim_id=claim_id,
            leases=leases,
        )
        claim_ids.append(claim_id)

    review = await l2_store_with_schema.upsert_pending_review_with_receipt(
        _proposal(*claim_ids),
        claim_outcome_context=ClaimTargetOutcomeContext(
            claim_ids=tuple(claim_ids),
            attempt_key=derive_projection_attempt_key(leases),
            route_contract_version=ROUTE_CONTRACT_VERSION,
        ),
        projection_leases=leases,
    )

    first_result = await l2_store_with_schema.forget_source_events(
        [event_ids[0]],
        reason="test_forget_shared_review_support",
    )
    pending = await l2_store_with_schema.list_pending_reviews()
    assert first_result["l2_pending_reviews"] == 0
    assert len(pending) == 1
    assert pending[0]["review_id"] == review.review_id
    assert pending[0]["claim_ids"] == [claim_ids[1]]
    assert pending[0]["version"] == 2

    second_result = await l2_store_with_schema.forget_source_events(
        [event_ids[1]],
        reason="test_forget_last_review_support",
    )
    assert second_result["l2_pending_reviews"] == 1
    assert await l2_store_with_schema.list_pending_reviews() == []
    closed = await l2_store_with_schema.list_pending_reviews(status="closed")
    assert closed[0]["review_id"] == review.review_id
    assert closed[0]["close_reason"] == "source_event_forgotten"


@pytest.mark.asyncio
async def test_route_reprojection_closes_review_that_is_no_longer_authorized(
    l2_store_with_schema,
) -> None:
    review, claim_id, _lease = await _create_review(
        l2_store_with_schema,
        "event-review-route-change",
    )
    async with sqlite_connection_async(l2_store_with_schema.db_path) as db:
        await db.execute(
            """
            UPDATE l2_grounded_claims
            SET canonical_predicate = 'BIRTH_DATE', updated_at = updated_at + 1
            WHERE claim_id = ?
            """,
            (claim_id,),
        )
        await db.commit()

    result = await reproject_claim_route(
        l2_store_with_schema.db_path,
        claim_id=claim_id,
    )

    assert result.target_outcomes_invalidated == 1
    assert result.targets_archived == 1
    assert await l2_store_with_schema.list_pending_reviews() == []
    closed = await l2_store_with_schema.list_pending_reviews(status="closed")
    assert closed[0]["review_id"] == review.review_id
    assert closed[0]["close_reason"] == "route_contract_changed"


@pytest.mark.asyncio
@pytest.mark.parametrize(("trait_name", "original", "edited", "summary", "expected"), [
    ("preference.affinity", "like", "dislike", "用户喜欢草莓。", "用户不喜欢草莓。"),
    ("goal.intent", "去海边", "申请项目", "用户计划去海边。", "用户计划申请项目。"),
    ("goal.intent", "去海边", "去海边", "用户计划明年去海边。 原文时间: 明年", "用户计划明年去海边。 原文时间: 明年"),
])
async def test_public_review_value_edit_invalidates_only_stale_wording(
    l2_store_with_schema, monkeypatch, trait_name, original, edited, summary, expected,
) -> None:
    from dataclasses import replace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.api.routers.memory import memory_router
    from magi.i18n import language_context
    from magi.memory.l2.assertion_display import decorate_assertion_display
    from magi.memory.l2.pipeline.claim_persistence import EVIDENCE_RULE_VERSION

    store = l2_store_with_schema
    is_affinity = trait_name == "preference.affinity"
    lease = await _running_lease(store, "review-edit-event")
    claim_id = await _ground_claim(
        store, event_id="review-edit-event", leases=[lease], value="草莓" if is_affinity else original,
        predicate="LIKES" if is_affinity else "PLANS_TO", fact_kind="stable_preference" if is_affinity else "future_intent",
        object_type="food" if is_affinity else "activity", temporal_cue="stable" if is_affinity else "one_off",
        evidence_rule_version=EVIDENCE_RULE_VERSION,
    )
    await _append_route_receipt(
        store, claim_id=claim_id, leases=[lease], value="草莓" if is_affinity else original,
        predicate="LIKES" if is_affinity else "PLANS_TO", fact_kind="stable_preference" if is_affinity else "future_intent",
        object_type="food" if is_affinity else "activity", temporal_cue="stable" if is_affinity else "one_off",
        object_entity_id="food:strawberry" if is_affinity else None,
    )
    base = _proposal(claim_id)
    proposal = replace(
        base, route_contract_version=ROUTE_CONTRACT_VERSION, evidence_rule_version=EVIDENCE_RULE_VERSION,
        proposed={**base.proposed, "trait_name": trait_name, "trait_family": "preference_profile" if is_affinity else "goal_profile",
                  "trait_value": original, "natural_summary": summary, "target_entity_id": "food:strawberry" if is_affinity else ""},
    )
    review = await store.upsert_pending_review_with_receipt(
        proposal, claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
            claim_id=claim_id, attempt_key=derive_projection_attempt_key([lease]), route_contract_version=ROUTE_CONTRACT_VERSION,
        ), projection_leases=[lease],
    )
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            "INSERT INTO entity_catalog (entity_id, canonical_name, entity_type, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("food:strawberry", "草莓", "food", 1.0, 1.0),
        )
        await db.commit()
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    monkeypatch.setattr("magi.api.routers.memory.dependencies._resolve_unified_memory", lambda: MemoryApiStub(l2=store, identity_resolver=None))
    with language_context("zh-CN"):
        response = TestClient(app).post(f"/api/memory/l2/reviews/{review.review_id}/resolve", json={
            "action": "confirm_with_edit", "expected_version": 1, "edit": {"trait_value": edited},
        })
        assert response.status_code == 200, response.text
        row = await store.get_tom_assertion(assertion_id=response.json()["assertion_id"])
        assert row is not None
        assert row["trait_value"] == edited
        assert row["natural_summary"] == (summary if original == edited else "")
        assert (await decorate_assertion_display(store.db_path, [row]))[0]["display_text"] == expected
