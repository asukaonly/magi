"""Grounded Claim identity, provenance, replay, and privacy invariants."""

from __future__ import annotations

import asyncio
import re
import time

import aiosqlite
import pytest

from magi.memory.l2.claims.identity import derive_claim_identity_key
from magi.memory.l2.claims.models import (
    ClaimEvidenceInput,
    ClaimEntityRefInput,
    GroundedClaimInput,
    ProjectionOutcomeInput,
)
from magi.memory.l2.claims.outcomes import ClaimTargetOutcomeContext
from magi.memory.l2.models import L2ProjectionLease, derive_projection_attempt_key
from magi.memory.l2.projection.errors import ProjectionAttemptFencedError


async def _running_leases(
    store,  # type: ignore[no-untyped-def]
    event_ids: list[str],
    *,
    consumer_name: str = "claim-ledger-test",
) -> list[L2ProjectionLease]:
    for event_id in event_ids:
        await store.enqueue_projection_job(
            event_id=event_id,
            source="chat",
            event_type="UserMessage",
        )
    rows = await store.claim_projection_jobs(
        consumer_name=consumer_name,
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
    assert len(leases) == len(event_ids)
    assert await store.bind_projection_job_batch(
        leases,
        consumer_name=consumer_name,
    ) == len(leases)
    assert await store.mark_projection_jobs_running(
        leases,
        consumer_name=consumer_name,
    ) == len(leases)
    return leases


def _claim_input(
    *,
    identity_key: str,
    projection_leases: list[L2ProjectionLease],
) -> GroundedClaimInput:
    return GroundedClaimInput(
        identity_key=identity_key,
        extractor_contract_version=1,
        evidence_rule_version=1,
        origin_attempt_key=derive_projection_attempt_key(projection_leases),
        profile_id="chat.user_message",
        user_id=None,
        subject_ref="user:self",
        subject_type="user",
        canonical_predicate="LIKES",
        fact_kind="explicit_fact",
        object_type="topic",
        polarity="positive",
        specificity="concrete",
        confidence=0.92,
        object_value="jazz",
        object_surface="jazz",
        temporal_cue="stable",
    )


def _evidence(
    event_id: str,
    *,
    link_role: str = "supporting",
    required_for_grounding: bool = False,
    evidence_mode: str = "direct",
) -> ClaimEvidenceInput:
    return ClaimEvidenceInput(
        event_id=event_id,
        link_role=link_role,
        required_for_grounding=required_for_grounding,
        event_time=1_720_000_000.0,
        timestamp_confidence="exact",
        timestamp_quality="exact",
        evidence_rule_version=1,
        evidence_mode=evidence_mode,
        source_type="conversation" if link_role == "supporting" else None,
        source_domain="user_authored" if link_role == "supporting" else None,
        author_type="user" if link_role == "supporting" else "assistant",
        evidence_class="user_self_report" if link_role == "supporting" else None,
        evidence_locator={"start": 2, "end": 6, "quote_hash": "opaque"},
    )


def _identity(
    *,
    user_id: str | None = None,
    supporting_event_ids: list[str],
    subject_ref: str = "user:self",
    subject_type: str = "user",
    antecedent_event_ids: list[str] | None = None,
    evidence_mode: str = "direct",
) -> str:
    return derive_claim_identity_key(
        extractor_contract_version=1,
        evidence_rule_version=1,
        user_id=user_id,
        subject_ref=subject_ref,
        subject_type=subject_type,
        canonical_predicate="LIKES",
        fact_kind="explicit_fact",
        object_type="topic",
        polarity="positive",
        specificity="concrete",
        temporal_cue="stable",
        fact_valid_from=None,
        fact_valid_to=None,
        target_from=None,
        target_to=None,
        raw_time_frame=None,
        evidence_mode=evidence_mode,
        object_surface="jazz",
        object_value="jazz",
        supporting_event_ids=supporting_event_ids,
        antecedent_event_ids=antecedent_event_ids or [],
    )


def test_claim_identity_is_order_insensitive_but_role_sensitive() -> None:
    direct = _identity(supporting_event_ids=["evt-b", "evt-a"])
    reordered = _identity(supporting_event_ids=["evt-a", "evt-b"])
    contextual = _identity(
        supporting_event_ids=["evt-a", "evt-b"],
        antecedent_event_ids=["evt-context"],
        evidence_mode="confirmation",
    )

    assert direct == reordered
    assert contextual != direct
    original_roles = _identity(
        supporting_event_ids=["evt-a"], antecedent_event_ids=["evt-b"], evidence_mode="confirmation"
    )
    swapped_roles = _identity(
        supporting_event_ids=["evt-b"], antecedent_event_ids=["evt-a"], evidence_mode="confirmation"
    )
    assert original_roles != swapped_roles


@pytest.mark.asyncio
async def test_grounded_claim_replay_is_idempotent(l2_store_with_schema) -> None:
    identity_key = _identity(supporting_event_ids=["evt-1"])
    leases = await _running_leases(l2_store_with_schema, ["evt-1"])
    first = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[_evidence("evt-1")],
        projection_leases=leases,
    )
    second = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[_evidence("evt-1")],
        projection_leases=leases,
    )

    assert first["created"] is True
    assert second["created"] is False
    assert first["claim_id"] == second["claim_id"]
    assert re.fullmatch(r"clm_[0-9a-f]{32}", first["claim_id"])
    assert first["inserted_evidence_count"] == 1
    assert second["inserted_evidence_count"] == 0
    assert len(second["evidence"]) == 1

    async with aiosqlite.connect(l2_store_with_schema.db_path) as connection:
        columns = {
            row[1]: row[2]
            for row in await (
                await connection.execute("PRAGMA table_info(l2_grounded_claims)")
            ).fetchall()
        }
        assert columns["fact_valid_from"] == columns["target_to"] == "REAL"
        assert "route_key" not in columns
        with pytest.raises(aiosqlite.IntegrityError):
            await connection.execute(
                "INSERT INTO l2_claim_evidence SELECT * FROM l2_claim_evidence WHERE claim_id=?",
                (first["claim_id"],),
            )
        pk = {
            row[1]: row[5]
            for row in await (
                await connection.execute("PRAGMA table_info(l2_claim_evidence)")
            ).fetchall()
            if row[5]
        }
        assert pk == {"claim_id": 1, "event_id": 2, "link_role": 3}
        assert await (
            await connection.execute(
                "SELECT event_id,link_role FROM l2_claim_evidence WHERE claim_id=?",
                (first["claim_id"],),
            )
        ).fetchall() == [("evt-1", "supporting")]


@pytest.mark.asyncio
async def test_temporal_claim_replay_keeps_the_first_durable_calendar_projection(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-temporal"])
    frames = (
        {
            "raw": "2027-01-15",
            "kind": "target",
            "resolution": "calendar_anchor",
            "resolved_range": [1_800_000_000.0, 1_800_086_400.0],
            "calendar": {"timezone_id": "UTC"},
        },
        {
            "raw": "2027-01-15",
            "kind": "target",
            "resolution": "calendar_anchor",
            "resolved_range": [1_799_971_200.0, 1_800_057_600.0],
            "calendar": {"timezone_id": "Asia/Shanghai"},
        },
    )

    def claim_for(frame: dict[str, object]) -> GroundedClaimInput:
        resolved_range = frame["resolved_range"]
        assert isinstance(resolved_range, list)
        target_from, target_to = (float(value) for value in resolved_range)
        identity_key = derive_claim_identity_key(
            extractor_contract_version=3,
            evidence_rule_version=1,
            user_id=None,
            subject_ref="user:self",
            subject_type="user",
            canonical_predicate="PLANS_TO",
            fact_kind="future_intent",
            object_type="activity",
            polarity="positive",
            specificity="concrete",
            temporal_cue="one_off",
            fact_valid_from=None,
            fact_valid_to=None,
            target_from=target_from,
            target_to=target_to,
            raw_time_frame=frame,
            evidence_mode="direct",
            object_surface="beach trip",
            object_value="beach trip",
            supporting_event_ids=["evt-temporal"],
            antecedent_event_ids=[],
        )
        return GroundedClaimInput(
            identity_key=identity_key,
            extractor_contract_version=3,
            evidence_rule_version=1,
            origin_attempt_key=derive_projection_attempt_key(leases),
            profile_id="chat.user_message",
            user_id=None,
            subject_ref="user:self",
            subject_type="user",
            canonical_predicate="PLANS_TO",
            fact_kind="future_intent",
            object_type="activity",
            polarity="positive",
            specificity="concrete",
            confidence=0.9,
            object_value="beach trip",
            object_surface="beach trip",
            temporal_cue="one_off",
            target_from=target_from,
            target_to=target_to,
            raw_time_frame=frame,
        )

    first = await l2_store_with_schema.upsert_grounded_claim(
        claim=claim_for(frames[0]),
        evidence=[_evidence("evt-temporal")],
        projection_leases=leases,
    )
    replay = await l2_store_with_schema.upsert_grounded_claim(
        claim=claim_for(frames[1]),
        evidence=[_evidence("evt-temporal")],
        projection_leases=leases,
    )

    assert first["identity_key"] == replay["identity_key"]
    assert replay["created"] is False
    first_range = frames[0]["resolved_range"]
    assert isinstance(first_range, list)
    assert replay["target_from"] == first_range[0]
    assert replay["raw_time_frame"]["calendar"]["timezone_id"] == "UTC"
    assert len(await l2_store_with_schema.list_grounded_claims()) == 1


@pytest.mark.asyncio
async def test_concurrent_grounded_claim_upsert_has_one_identity(l2_store_with_schema) -> None:
    identity_key = _identity(supporting_event_ids=["evt-concurrent"])
    leases = await _running_leases(l2_store_with_schema, ["evt-concurrent"])

    async def write_once() -> dict:
        return await l2_store_with_schema.upsert_grounded_claim(
            claim=_claim_input(identity_key=identity_key, projection_leases=leases),
            evidence=[_evidence("evt-concurrent")],
            projection_leases=leases,
        )

    first, second = await asyncio.gather(write_once(), write_once())
    rows = await l2_store_with_schema.list_grounded_claims()

    assert first["claim_id"] == second["claim_id"]
    assert sum(int(row["created"]) for row in (first, second)) == 1
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_grounded_claim_rejects_support_outside_projection_lease_batch(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-leased"])

    with pytest.raises(ValueError, match="subset of projection lease event IDs"):
        await l2_store_with_schema.upsert_grounded_claim(
            claim=_claim_input(
                identity_key=_identity(supporting_event_ids=["evt-not-leased"]),
                projection_leases=leases,
            ),
            evidence=[_evidence("evt-not-leased")],
            projection_leases=leases,
        )

    assert await l2_store_with_schema.list_grounded_claims() == []


@pytest.mark.parametrize("mismatch", ["lease_token", "attempt_count"])
@pytest.mark.asyncio
async def test_claim_writes_require_the_exact_projection_lease(
    l2_store_with_schema,
    mismatch: str,
) -> None:
    exact_leases = await _running_leases(l2_store_with_schema, ["evt-exact"])
    exact = exact_leases[0]
    invalid = L2ProjectionLease(
        event_id=exact.event_id,
        lease_token=("wrong-token" if mismatch == "lease_token" else exact.lease_token),
        attempt_count=(
            exact.attempt_count + 1 if mismatch == "attempt_count" else exact.attempt_count
        ),
    )
    identity_key = _identity(supporting_event_ids=["evt-exact"])

    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.upsert_grounded_claim(
            claim=_claim_input(identity_key=identity_key, projection_leases=[invalid]),
            evidence=[_evidence("evt-exact")],
            projection_leases=[invalid],
        )
    assert await l2_store_with_schema.list_grounded_claims() == []

    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=exact_leases),
        evidence=[_evidence("evt-exact")],
        projection_leases=exact_leases,
    )
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.upsert_claim_entity_ref(
            ClaimEntityRefInput(
                claim_id=stored["claim_id"],
                ref_role="object",
                entity_id="topic:jazz",
                resolution_version=1,
            ),
            projection_leases=[invalid],
        )
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.append_claim_projection_outcome(
            ProjectionOutcomeInput(
                claim_id=stored["claim_id"],
                attempt_key=derive_projection_attempt_key([invalid]),
                target_kind="route",
                outcome="unrouted",
            ),
            projection_leases=[invalid],
        )

    assert await l2_store_with_schema.list_claim_entity_refs(claim_id=stored["claim_id"]) == []
    assert (
        await l2_store_with_schema.list_claim_projection_outcomes(claim_id=stored["claim_id"]) == []
    )

    assert await l2_store_with_schema.upsert_claim_entity_ref(
        ClaimEntityRefInput(
            claim_id=stored["claim_id"],
            ref_role="object",
            entity_id="topic:jazz",
            resolution_version=1,
        ),
        projection_leases=exact_leases,
    )
    exact_outcome = await l2_store_with_schema.append_claim_projection_outcome(
        ProjectionOutcomeInput(
            claim_id=stored["claim_id"],
            attempt_key=derive_projection_attempt_key(exact_leases),
            target_kind="route",
            outcome="unrouted",
        ),
        projection_leases=exact_leases,
    )
    assert exact_outcome is not None


@pytest.mark.asyncio
async def test_claim_write_rejects_attempt_key_from_a_different_lease_set(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-attempt-lineage"])
    foreign_leases = [
        L2ProjectionLease(
            event_id="evt-attempt-lineage",
            lease_token="foreign-token",
            attempt_count=leases[0].attempt_count,
        )
    ]

    with pytest.raises(ValueError, match="complete projection lease set"):
        await l2_store_with_schema.upsert_grounded_claim(
            claim=_claim_input(
                identity_key=_identity(supporting_event_ids=["evt-attempt-lineage"]),
                projection_leases=foreign_leases,
            ),
            evidence=[_evidence("evt-attempt-lineage")],
            projection_leases=leases,
        )

    assert await l2_store_with_schema.list_grounded_claims() == []


@pytest.mark.asyncio
async def test_claim_entity_ref_rejects_same_version_entity_drift(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-ref-version"])
    stored_claim = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(
            identity_key=_identity(supporting_event_ids=["evt-ref-version"]),
            projection_leases=leases,
        ),
        evidence=[_evidence("evt-ref-version")],
        projection_leases=leases,
    )
    first = await l2_store_with_schema.upsert_claim_entity_ref(
        ClaimEntityRefInput(
            claim_id=stored_claim["claim_id"],
            ref_role="object",
            entity_id="topic:jazz",
            resolution_version=1,
        ),
        projection_leases=leases,
    )
    replay = await l2_store_with_schema.upsert_claim_entity_ref(
        ClaimEntityRefInput(
            claim_id=stored_claim["claim_id"],
            ref_role="object",
            entity_id="topic:jazz",
            resolution_version=1,
        ),
        projection_leases=leases,
    )

    assert first is not None and replay is not None
    assert first["entity_id"] == replay["entity_id"] == "topic:jazz"
    with pytest.raises(RuntimeError, match="conflicting entity IDs"):
        await l2_store_with_schema.upsert_claim_entity_ref(
            ClaimEntityRefInput(
                claim_id=stored_claim["claim_id"],
                ref_role="object",
                entity_id="topic:blues",
                resolution_version=1,
            ),
            projection_leases=leases,
        )

    refs = await l2_store_with_schema.list_claim_entity_refs(claim_id=stored_claim["claim_id"])
    assert [(item["resolution_version"], item["entity_id"]) for item in refs] == [(1, "topic:jazz")]


@pytest.mark.asyncio
async def test_projection_outcome_is_idempotent_per_attempt_target(l2_store_with_schema) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-2"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(
            identity_key=_identity(supporting_event_ids=["evt-2"]),
            projection_leases=leases,
        ),
        evidence=[_evidence("evt-2")],
        projection_leases=leases,
    )
    outcome = ProjectionOutcomeInput(
        claim_id=stored["claim_id"],
        attempt_key=derive_projection_attempt_key(leases),
        target_kind="route",
        target_id="",
        target_slot_key="route:preference:music",
        route_contract_version=1,
        outcome="projected",
        details={"family": "preference_profile"},
    )

    first = await l2_store_with_schema.append_claim_projection_outcome(
        outcome,
        projection_leases=leases,
    )
    second = await l2_store_with_schema.append_claim_projection_outcome(
        outcome,
        projection_leases=leases,
    )
    rows = await l2_store_with_schema.list_claim_projection_outcomes(claim_id=stored["claim_id"])

    assert first is not None and second is not None
    assert first["outcome_id"] == second["outcome_id"]
    assert len(rows) == 1

    with pytest.raises(RuntimeError, match="claim_projection_outcome_conflict"):
        await l2_store_with_schema.append_claim_projection_outcome(
            ProjectionOutcomeInput(
                claim_id=stored["claim_id"],
                attempt_key=derive_projection_attempt_key(leases),
                target_kind="route",
                target_id="",
                target_slot_key="route:preference:music",
                route_contract_version=1,
                outcome="rejected",
                reason_code="conflicting_replay",
            ),
            projection_leases=leases,
        )

    rows = await l2_store_with_schema.list_claim_projection_outcomes(
        claim_id=stored["claim_id"]
    )
    assert len(rows) == 1
    assert rows[0]["outcome"] == "projected"


@pytest.mark.asyncio
async def test_forget_redacts_claim_and_invalidates_outcome(l2_store_with_schema) -> None:
    identity_key = _identity(supporting_event_ids=["evt-secret"])
    leases = await _running_leases(l2_store_with_schema, ["evt-secret"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[_evidence("evt-secret")],
        projection_leases=leases,
    )
    await l2_store_with_schema.append_claim_projection_outcome(
        ProjectionOutcomeInput(
            claim_id=stored["claim_id"],
            attempt_key=derive_projection_attempt_key(leases),
            target_kind="assertion",
            target_id="assertion-secret",
            target_slot_key="slot-secret",
            route_contract_version=1,
            outcome="projected",
            details={"summary": "private text"},
        ),
        projection_leases=leases,
    )

    result = await l2_store_with_schema.forget_source_events(
        ["evt-secret"],
        reason="user_request",
    )
    forgotten = await l2_store_with_schema.get_grounded_claim(
        stored["claim_id"],
        include_forgotten=True,
    )
    outcomes = await l2_store_with_schema.list_claim_projection_outcomes(
        claim_id=stored["claim_id"]
    )

    assert result["l2_grounded_claims"] == 1
    assert forgotten is not None
    assert forgotten["availability"] == "forgotten"
    assert forgotten["object_surface"] is None
    assert forgotten["canonical_predicate"] is None
    assert forgotten["subject_ref"] is None
    assert forgotten["evidence"] == []
    assert outcomes[0]["invalidated_reason"] == "source_event_forgotten"
    assert outcomes[0]["details_json"] is None
    assert outcomes[0]["target_id"].startswith("redacted:")
    assert await l2_store_with_schema.get_grounded_claim(stored["claim_id"]) is None

    replay = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[_evidence("evt-secret")],
        projection_leases=leases,
    )
    assert replay["replay_blocked"] is True
    assert replay["claim_id"] is None


@pytest.mark.asyncio
async def test_tombstone_immediately_hides_claim_before_cleanup_resumes(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-tombstone-crash"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(
            identity_key=_identity(supporting_event_ids=["evt-tombstone-crash"]),
            projection_leases=leases,
        ),
        evidence=[_evidence("evt-tombstone-crash")],
        projection_leases=leases,
    )

    await l2_store_with_schema.tombstone_source_events(
        ["evt-tombstone-crash"],
        reason="durable_forget_admission",
    )

    assert await l2_store_with_schema.get_grounded_claim(stored["claim_id"]) is None
    forgotten = await l2_store_with_schema.get_grounded_claim(
        stored["claim_id"],
        include_forgotten=True,
    )
    assert forgotten is not None
    assert forgotten["availability"] == "forgotten"
    assert forgotten["object_surface"] is None
    assert forgotten["evidence"] == []


@pytest.mark.asyncio
async def test_forgetting_required_antecedent_redacts_contextual_claim(
    l2_store_with_schema,
) -> None:
    identity_key = _identity(
        supporting_event_ids=["evt-reply"],
        antecedent_event_ids=["evt-question"],
        evidence_mode="confirmation",
    )
    leases = await _running_leases(l2_store_with_schema, ["evt-reply"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[
            _evidence("evt-reply", evidence_mode="confirmation"),
            _evidence(
                "evt-question",
                link_role="antecedent",
                required_for_grounding=True,
                evidence_mode="confirmation",
            ),
        ],
        projection_leases=leases,
    )

    await l2_store_with_schema.forget_source_events(
        ["evt-question"],
        reason="user_request",
    )
    forgotten = await l2_store_with_schema.get_grounded_claim(
        stored["claim_id"],
        include_forgotten=True,
    )

    assert forgotten is not None
    assert forgotten["availability"] == "forgotten"
    assert forgotten["evidence"] == []


@pytest.mark.asyncio
async def test_full_clear_removes_claim_children_before_claims(l2_store_with_schema) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-clear"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(
            identity_key=_identity(supporting_event_ids=["evt-clear"]),
            projection_leases=leases,
        ),
        evidence=[_evidence("evt-clear")],
        projection_leases=leases,
    )
    await l2_store_with_schema.append_claim_projection_outcome(
        ProjectionOutcomeInput(
            claim_id=stored["claim_id"],
            attempt_key=derive_projection_attempt_key(leases),
            target_kind="route",
            outcome="unrouted",
            reason_code="unsupported_route",
        ),
        projection_leases=leases,
    )

    await l2_store_with_schema.clear()

    assert await l2_store_with_schema.list_grounded_claims() == []
    assert (
        await l2_store_with_schema.list_claim_projection_outcomes(claim_id=stored["claim_id"]) == []
    )


@pytest.mark.asyncio
async def test_forgetting_any_identity_evidence_redacts_the_whole_claim(
    l2_store_with_schema,
) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-a", "evt-b"])
    identity_key = _identity(supporting_event_ids=["evt-a", "evt-b"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(identity_key=identity_key, projection_leases=leases),
        evidence=[_evidence("evt-a"), _evidence("evt-b")],
        projection_leases=leases,
    )

    await l2_store_with_schema.forget_source_events(["evt-a"], reason="user_request")
    forgotten = await l2_store_with_schema.get_grounded_claim(
        stored["claim_id"],
        include_forgotten=True,
    )

    assert forgotten is not None
    assert forgotten["availability"] == "forgotten"
    assert forgotten["evidence"] == []


@pytest.mark.asyncio
async def test_stale_attempt_cannot_append_claim_children(l2_store_with_schema) -> None:
    first = await _running_leases(l2_store_with_schema, ["evt-fenced"])
    stored = await l2_store_with_schema.upsert_grounded_claim(
        claim=_claim_input(
            identity_key=_identity(supporting_event_ids=["evt-fenced"]),
            projection_leases=first,
        ),
        evidence=[_evidence("evt-fenced")],
        projection_leases=first,
    )
    async with aiosqlite.connect(l2_store_with_schema.db_path) as db:
        await db.execute(
            """
            UPDATE l2_projection_jobs
            SET lease_heartbeat_at = ?, updated_at = ?
            WHERE event_id = 'evt-fenced'
            """,
            (time.time() - 60, time.time() - 60),
        )
        await db.commit()
    assert (
        await l2_store_with_schema.requeue_stale_projection_jobs(
            queued_timeout_seconds=30,
            running_timeout_seconds=30,
        )
        == 1
    )

    before = await l2_store_with_schema.list_claim_projection_outcomes(claim_id=stored["claim_id"])
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.append_claim_projection_outcome(
            ProjectionOutcomeInput(
                claim_id=stored["claim_id"],
                attempt_key=derive_projection_attempt_key(first),
                target_kind="route",
                outcome="unrouted",
            ),
            projection_leases=first,
        )
    assert (
        await l2_store_with_schema.list_claim_projection_outcomes(claim_id=stored["claim_id"])
        == before
    )


@pytest.mark.asyncio
async def test_stale_attempt_cannot_write_projection_targets(l2_store_with_schema) -> None:
    leases = await _running_leases(l2_store_with_schema, ["evt-target-fenced"])
    async with aiosqlite.connect(l2_store_with_schema.db_path) as db:
        await db.execute(
            """
            UPDATE l2_projection_jobs
            SET lease_heartbeat_at = ?, updated_at = ?
            WHERE event_id = 'evt-target-fenced'
            """,
            (time.time() - 60, time.time() - 60),
        )
        await db.commit()
    assert (
        await l2_store_with_schema.requeue_stale_projection_jobs(
            queued_timeout_seconds=30,
            running_timeout_seconds=30,
        )
        == 1
    )

    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.upsert_knowledge_edge_with_receipt(
            {
                "subject_id": "user:u1",
                "subject_type": "user",
                "predicate": "LIKES",
                "object_id": "topic:jazz",
                "object_type": "topic",
                "fact_kind": "explicit_fact",
                "evidence_event_ids": ["evt-target-fenced"],
                "confidence": 0.9,
                "observed_at": time.time(),
                "source_type": "chat",
            },
            claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
                claim_id="clm_stale",
                attempt_key=derive_projection_attempt_key(leases),
                route_contract_version=1,
            ),
            projection_leases=leases,
        )
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.upsert_assertion_candidate_with_receipt(
            {
                "entity_id": "user:u1",
                "entity_type": "user",
                "trait_family": "preference_profile",
                "trait_name": "preference.affinity",
                "trait_value": "like",
                "confidence_score": 0.9,
                "evidence_events": ["evt-target-fenced"],
                "volatility_index": 0.2,
                "source_domain": "user_authored",
                "inference_depth": "semantic",
                "validation_state": "tentative",
                "first_inferred_at": time.time(),
                "last_validated_at": time.time(),
                "temporal_scope": "persistent",
                "decay_policy": "evidence_only",
            },
            claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
                claim_id="clm_stale",
                attempt_key=derive_projection_attempt_key(leases),
                route_contract_version=1,
            ),
            projection_leases=leases,
        )
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.upsert_entity_facet(
            entity_id="topic:jazz",
            entity_type="topic",
            facet_name="category",
            facet_value="music",
            evidence_event_ids=["evt-target-fenced"],
            confidence=0.9,
            observed_at=time.time(),
            source_type="chat",
            projection_leases=leases,
        )

    existing_triple_id = await l2_store_with_schema.upsert_knowledge_edge(
        subject_id="user:u1",
        subject_type="user",
        predicate="LIKES",
        object_id="topic:existing",
        object_type="topic",
        evidence_event_ids=["evt-existing"],
        confidence=0.9,
        observed_at=time.time(),
        source_type="chat",
    )
    with pytest.raises(ProjectionAttemptFencedError):
        await l2_store_with_schema.apply_contradiction_hint(
            {
                "target_record_type": "knowledge_graph",
                "target_record_id": existing_triple_id,
                "recommended_action": "mark_deprecated",
                "confidence": 0.9,
            },
            projection_leases=leases,
        )

    relationships = await l2_store_with_schema.get_relationships(subject_id="user:u1")
    assert [(item["triple_id"], item["status"]) for item in relationships] == [
        (existing_triple_id, "active")
    ]
    assert await l2_store_with_schema.list_current_assertions(entity_id="user:u1") == []
    assert await l2_store_with_schema.list_entity_facets(entity_id="topic:jazz") == []


@pytest.mark.asyncio
async def test_quality_counts_latest_routes_and_excludes_forgotten_claims(l2_store_with_schema):
    from dataclasses import replace
    store = l2_store_with_schema
    leases = await _running_leases(store, ['evt-quality'])
    claim = replace(_claim_input(identity_key=_identity(supporting_event_ids=['evt-quality'], user_id='local_user'), projection_leases=leases), user_id='local_user')
    stored = await store.upsert_grounded_claim(claim=claim, evidence=[_evidence('evt-quality')], projection_leases=leases)
    for target_id, outcome in [('old', 'deferred'), ('new', 'accepted')]:
        await store.append_claim_projection_outcome(ProjectionOutcomeInput(claim_id=stored['claim_id'], attempt_key=derive_projection_attempt_key(leases), target_kind='route', target_id=target_id, route_contract_version=7, outcome=outcome, reason_code=outcome), projection_leases=leases)
    counts = await store.get_claim_quality_counts(user_id='local_user')
    assert counts['grounded_claims'] == counts['routed_claims'] == 1
    assert counts['route_by_disposition'] == {'accepted': 1}
    assert (await store.get_claim_quality_counts(user_id='another'))['grounded_claims'] == 0
    await store.forget_source_events(['evt-quality'], reason='user_request')
    assert (await store.get_claim_quality_counts(user_id='local_user'))['grounded_claims'] == 0
    assert (await store.get_claim_quality_counts(user_id='local_user'))['route_by_reason'] == {}


@pytest.mark.asyncio
async def test_reported_subject_uses_unique_active_single_original_bindings(l2_store_with_schema):
    from dataclasses import replace
    from types import SimpleNamespace
    from magi.memory.statements import annotate_statements
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    store = l2_store_with_schema
    leases = await _running_leases(store, ["own", "two", "three"])

    async def report(ids, reference):
        identity_key = _identity(
            user_id="u", subject_ref=reference, subject_type="person", supporting_event_ids=ids,
        )
        item = replace(_claim_input(identity_key=identity_key, projection_leases=leases),
                       user_id="u", subject_ref=reference, subject_type="person")
        stored = await store.upsert_grounded_claim(
            claim=item, evidence=[_evidence(event) for event in ids], projection_leases=leases,
        )
        await store.upsert_claim_entity_ref(ClaimEntityRefInput(
            claim_id=stored["claim_id"], ref_role="subject", entity_id=reference, resolution_version=1,
        ), projection_leases=leases)
        return stored["claim_id"]

    key = await report(["own"], "person:zhou")
    await report(["two", "three"], "person:li")
    assert await store.reported_subjects(user_id="u", event_ids=["own", "two", "three"]) == {
        "own": ("person:zhou", None, None),
    }
    assert not await store.reported_subjects(user_id="other", event_ids=["own"])
    source = dict(event_id="own", source="chat", user_id="u", author_type="user", content="小周爱听爵士")
    with bind_use(UseContext.capture(
        owner_id="u", sender_ref="u", purpose="chat", persona_id="q", visibility_scope=OWNER_PRIVATE,
    )):
        rows = [source.copy()]
        await annotate_statements(SimpleNamespace(l2=store), rows, owner_id="u")
        attribution = rows[0]["statement_attribution"]
        assert attribution["basis"] == "reported" and attribution["author_ref"] == "owner"
        assert "zhou" not in str(attribution) and attribution["subject_ref"] != "owner"
        rows = [{**source, "correction_status": "later_corrected"}]
        await annotate_statements(SimpleNamespace(l2=store), rows, owner_id="u")
        assert "statement_attribution" not in rows[0]
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute("UPDATE l2_claim_entity_refs SET invalidated_at = ? WHERE claim_id = ?", (time.time(), key))
        await db.commit()
    assert not await store.reported_subjects(user_id="u", event_ids=["own"])
    await report(["two"], "person:zhou")
    await report(["two"], "person:other")
    assert not await store.reported_subjects(user_id="u", event_ids=["two"])
