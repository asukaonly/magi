"""Tests for deterministic Phase 1 claim projection into the graph."""

from types import SimpleNamespace

import pytest
from magi_plugin_sdk import ExtractionProfileSpec

from magi.memory.l2.extraction_profiles import ExtractionProfile, build_extraction_profile_registry
from magi.memory.l2.models import L2Phase1FactClaim, L2Phase1Result
from magi.memory.l2.pipeline import L2Pipeline


def _profile(*, allow_assertion: bool = True) -> ExtractionProfile:
    return ExtractionProfile(
        profile_id="chat.user_message",
        allowed_entity_types=frozenset({"group"}),
        allowed_predicates=frozenset({"LIKES"}),
        structured_allowed_entity_types=frozenset({"group"}),
        structured_allowed_predicates=frozenset({"LIKES"}),
        allow_graph=True,
        allow_assertion=allow_assertion,
    )


@pytest.mark.parametrize(
    "entities,predicates,structured,accepted",
    [(["group"], ["LIKES"], [], True), ([], ["LIKES"], ["LIKES"], False), (["group"], [], ["LIKES"], False)],
)
def test_phase1_claim_uses_only_the_model_allowlists(entities, predicates, structured, accepted) -> None:
    spec = ExtractionProfileSpec(
        profile_id="source.music", source_types=["music"],
        allowed_entity_types=entities, allowed_predicates=predicates,
        structured_allowed_entity_types=["group"], structured_allowed_predicates=structured,
    )
    profile = build_extraction_profile_registry([spec])[spec.profile_id]
    claim = L2Phase1FactClaim(
        claim_id="claim:diiv",
        subject_ref="user:u1",
        predicate="LIKES",
        object_ref="group:diiv",
        object_type="group",
        fact_kind="stable_preference",
        evidence_text="我喜欢 DIIV",
        supporting_event_ids=["evt-diiv"],
        confidence=0.8,
        fact_valid_from=1_699_900_000.0,
        fact_valid_to=1_700_100_000.0,
        target_from=1_800_000_000.0,
        target_to=1_800_100_000.0,
    )

    candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
        phase1_result=L2Phase1Result(fact_claims=[claim]),
        semantic_routes=_routes([claim]),
        claim_sources=_sources([claim]),
        evidence_event_ids=["evt-diiv"],
        profile=profile,
    )

    if not accepted:
        assert candidates == []
        assert [item.reason_code for item in outcomes] == ["graph_shape_not_allowed"]
        return
    assert outcomes == []
    assert candidates == [
        {
            "_claim_id": "claim:diiv",
            "subject_id": "user:u1",
            "subject_type": "user",
            "predicate": "LIKES",
            "object_id": "group:diiv",
            "object_type": "group",
            "fact_kind": "stable_preference",
            "evidence_event_ids": ["evt-diiv"],
            "confidence": 0.8,
            "observed_at": 1_700_000_000.0,
            "source_type": "chat",
            "extraction_method": "llm_phase1_grounded",
            "evidence_text": "我喜欢 DIIV",
            "evidence_class": "user_self_report",
            "valid_from": 1_699_900_000.0,
            "valid_to": 1_700_100_000.0,
        }
    ]


def test_future_plan_is_assertion_only_and_never_uses_target_window_as_fact_validity() -> None:
    claim = L2Phase1FactClaim(
        claim_id="claim:goal",
        subject_ref="user:u1",
        predicate="PLANS_TO",
        object_ref="activity:beach-trip",
        object_type="activity",
        fact_kind="future_intent",
        evidence_text="我明天去海边",
        supporting_event_ids=["evt-goal"],
        target_from=1_800_000_000.0,
        target_to=1_800_086_400.0,
    )
    profile = ExtractionProfile(
        profile_id="chat.user_message",
        allowed_entity_types=frozenset({"activity"}),
        allowed_predicates=frozenset({"PLANS_TO"}),
        structured_allowed_entity_types=frozenset({"activity"}),
        structured_allowed_predicates=frozenset({"PLANS_TO"}),
    )

    candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
        phase1_result=L2Phase1Result(fact_claims=[claim]),
        semantic_routes=_routes([claim]),
        claim_sources=_sources([claim]),
        evidence_event_ids=["evt-goal"],
        profile=profile,
    )

    assert candidates == []
    assert len(outcomes) == 1
    assert outcomes[0].outcome == "skipped"
    assert outcomes[0].reason_code == "assertion_only_route"


def test_one_off_preference_stays_out_of_reusable_graph_relationships() -> None:
    claim = L2Phase1FactClaim(
        claim_id="claim:trip-moment",
        subject_ref="user:u1",
        predicate="LIKES",
        object_ref="group:trip-moment",
        object_type="group",
        fact_kind="explicit_fact",
        temporal_cue="one_off",
        evidence_text="这次最喜欢的是随便找早餐店的过程",
        supporting_event_ids=["evt-trip"],
        confidence=0.8,
    )

    candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
        phase1_result=L2Phase1Result(fact_claims=[claim]),
        semantic_routes=_routes([claim]),
        claim_sources=_sources([claim]),
        evidence_event_ids=["evt-trip"],
        profile=_profile(),
    )

    assert candidates == []
    assert len(outcomes) == 1
    assert outcomes[0].outcome == "skipped"
    assert outcomes[0].reason_code == "assertion_only_route"


@pytest.mark.parametrize("support", [[], ["event:evt-diiv"], ["#evt-diiv"], ["evt-diiv", "event:evt-diiv"]])
def test_phase1_graph_projection_rejects_missing_support(support) -> None:
    claim = L2Phase1FactClaim(
        supporting_event_ids=support,
        claim_id="claim:diiv",
        subject_ref="user:u1",
        predicate="LIKES",
        object_ref="group:diiv",
        object_type="group",
    )

    candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
        phase1_result=L2Phase1Result(fact_claims=[claim]),
        semantic_routes=_routes([claim]),
        claim_sources=_sources([claim]),
        evidence_event_ids=["evt-diiv"],
        profile=_profile(),
    )

    assert candidates == []
    assert len(outcomes) == 1
    assert outcomes[0].outcome == "rejected"
    assert outcomes[0].reason_code == "missing_grounded_support"
    assert outcomes[0].claim_id == "claim:diiv"


def test_negative_predicate_never_becomes_a_positive_graph_edge() -> None:
    for predicate in ("LIKES", "DISLIKES", "LIVES_IN"):
        claim = L2Phase1FactClaim.from_dict({
            "assertion_mode": "asserted",
            "claim_id": "claim:negative",
            "subject_ref": "user:u1",
            "predicate": predicate,
            "object_ref": "group:target",
            "object_type": "group",
            "polarity": "negative",
            "supporting_event_ids": ["evt-negative"],
            "evidence_text": "我并不喜欢这个乐队",
            "temporal_cue": "recent",
        })
        claim.claim_id = "claim:negative"
        candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
            phase1_result=L2Phase1Result(fact_claims=[claim]),
            semantic_routes=_routes([claim]),
            claim_sources=_sources([claim]),
            evidence_event_ids=["evt-negative"],
            profile=_profile(),
        )
        assert candidates == []
        assert outcomes[0].reason_code == (
            "negative_preference_exclusion" if predicate in {"LIKES", "DISLIKES"}
            else "negative_claim_requires_scoped_exclusion"
        )
        assert claim.polarity == "negative"
        assert claim.temporal_cue == "recent"


def _routes(claims, object_ids=None):
    from magi.memory.l2.semantic_routing import SemanticRouteInput, derive_semantic_route

    return {
        claim.claim_id: derive_semantic_route(SemanticRouteInput(
            claim_id=claim.claim_id,
            subject_id=claim.subject_ref,
            subject_type=claim.subject_type,
            canonical_predicate=claim.predicate,
            fact_kind=str(claim.fact_kind),
            object_type=claim.object_type,
            object_value=claim.object_ref,
            object_entity_id=(object_ids.get(claim.claim_id) if object_ids is not None else claim.object_ref),
            temporal_cue=claim.temporal_cue.value,
            specificity=claim.specificity,
            target_from=claim.target_from,
            target_to=claim.target_to,
            raw_time_expression=claim.raw_time_expression,
            time_resolution="unscheduled",
            polarity=claim.polarity,
        ))
        for claim in claims
    }


def test_graph_projection_obeys_route_rejection_instead_of_reinterpreting_claim():
    claim = L2Phase1FactClaim(
        claim_id="claim:mismatch", subject_ref="user:u1", predicate="LIKES",
        object_ref="group:diiv", object_type="group", fact_kind="future_intent",
        supporting_event_ids=["evt-diiv"], evidence_text="我打算听 DIIV",
    )
    candidates, outcomes = L2Pipeline(None).claim_graph.project_phase1_graph_candidates(
        phase1_result=L2Phase1Result(fact_claims=[claim]),
        semantic_routes=_routes([claim]),
        claim_sources=_sources([claim]),
        evidence_event_ids=["evt-diiv"], profile=_profile(),
    )
    assert candidates == []
    assert outcomes[0].reason_code == "predicate_fact_kind_mismatch"


def _sources(claims, event=None, evidence_class="user_self_report"):
    from magi.memory.l2.pipeline.claim_evidence import ClaimGraphSource
    event = event or SimpleNamespace(timestamp=1_700_000_000.0, source="chat")
    return {claim.claim_id: ClaimGraphSource(event, evidence_class) for claim in claims}
