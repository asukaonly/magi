"""Contracts for tentative, Claim-backed self-report portrait lines."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from magi.memory.l2.store import L2CognitionStore
from magi.memory.l2.semantic_routing import ROUTE_CONTRACT_VERSION, profile_literal_slot_key
from magi.user_profile.command_service import UserProfileCommandService
from magi.user_profile.models import UserPortraitProjection, UserProfileProjection
from magi.user_profile.portrait_claim_query import (
    latest_portrait_claim_change_at,
    list_tentative_portrait_claims,
)
from magi.user_profile.portrait_projection_builder import (
    UserPortraitProjectionBuilder,
)
from magi.user_profile.portrait_projection_freshness import portrait_projection_is_stale
from magi.user_profile.portrait_signal_policy import (
    classify_tentative_portrait_claim,
    tentative_portrait_prompt_line,
)


def _route_details(
    *,
    family: str,
    trait_code: str,
    value_fingerprint: str,
    natural_summary: str = "",
) -> dict[str, Any]:
    return {
        "semantic_route_id": f"{family}:{trait_code}",
        "family": family,
        "trait_code": trait_code,
        "object_role": "canonical_value",
        "value_fingerprint": value_fingerprint,
        "target_entity_type": None,
        "scope_key": "global",
        "natural_summary": natural_summary,
    }


def _seed_claim(
    db_path: str,
    *,
    claim_id: str,
    event_id: str,
    predicate: str,
    object_value: Any,
    family: str,
    trait_code: str,
    slot_key: str,
    value_fingerprint: str,
    created_at: float,
    author_type: str = "user",
    evidence_class: str = "user_self_report",
    availability: str = "active",
    fact_kind: str = "explicit_fact",
    fact_valid_from: float | None = None,
    fact_valid_to: float | None = None,
    natural_summary: str = "",
    surface_verified: bool = True,
) -> None:
    # Normal fixtures represent host-verified evidence surfaces. Corruption
    # fixtures explicitly opt out of that provenance contract.
    locator = {"reference_surfaces": {"object": str(object_value)}} if surface_verified else {}
    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            INSERT INTO l2_grounded_claims(
                claim_id, identity_key, extractor_contract_version,
                evidence_rule_version, origin_attempt_key, profile_id, user_id,
                subject_ref, subject_type, canonical_predicate, fact_kind,
                object_type, polarity, specificity, confidence,
                object_value_json, object_surface, temporal_cue,
                fact_valid_from, fact_valid_to, availability, created_at, updated_at
            ) VALUES (?, ?, 1, 1, ?, 'default', 'local_user',
                      'user:local_user', 'user', ?, ?, 'topic', 'positive',
                      'concrete', 0.9, ?, ?, 'stable', ?, ?, ?, ?, ?)
            """,
            (
                claim_id,
                f"identity:{claim_id}",
                f"attempt:{claim_id}",
                predicate,
                fact_kind,
                json.dumps(object_value, ensure_ascii=False),
                str(object_value),
                fact_valid_from,
                fact_valid_to,
                availability,
                created_at,
                created_at,
            ),
        )
        db.execute(
            """
            INSERT INTO l2_claim_evidence(
                claim_id, event_id, link_role, required_for_grounding,
                event_time, timestamp_confidence, timestamp_quality,
                evidence_rule_version, evidence_mode, source_type,
                source_domain, author_type, evidence_class, evidence_locator_json, created_at
            ) VALUES (?, ?, 'supporting', 0, ?, 'exact', 'exact', 1,
                      'direct', 'chat', 'user_authored', ?, ?, ?, ?)
            """,
            (
                claim_id,
                event_id,
                created_at,
                author_type,
                evidence_class,
                json.dumps(locator, ensure_ascii=False),
                created_at,
            ),
        )
        _seed_route_outcome(
            db,
            claim_id=claim_id,
            outcome_id=f"route:{claim_id}:1",
            attempt_key=f"attempt:{claim_id}",
            outcome="routed",
            family=family,
            trait_code=trait_code,
            slot_key=slot_key,
            value_fingerprint=value_fingerprint,
            created_at=created_at,
            natural_summary=natural_summary,
        )
        db.commit()


def _seed_route_outcome(
    db: sqlite3.Connection,
    *,
    claim_id: str,
    outcome_id: str,
    attempt_key: str | None = None,
    outcome: str,
    family: str,
    trait_code: str,
    slot_key: str,
    value_fingerprint: str,
    created_at: float,
    natural_summary: str = "",
) -> None:
    db.execute(
        """
        INSERT INTO l2_claim_projection_outcomes(
            outcome_id, claim_id, attempt_key, target_kind, target_id,
            target_slot_key, route_contract_version, outcome, reason_code,
            details_json, created_at
        ) VALUES (?, ?, ?, 'route', ?, ?, ?, ?, 'route_supported', ?, ?)
        """,
        (
            outcome_id,
            claim_id,
            attempt_key or f"attempt:{outcome_id}",
            f"route:{claim_id}",
            slot_key,
            ROUTE_CONTRACT_VERSION,
            outcome,
            json.dumps(
                _route_details(
                    family=family,
                    trait_code=trait_code,
                    value_fingerprint=value_fingerprint,
                    natural_summary=natural_summary,
                ),
                ensure_ascii=False,
            ),
            created_at,
        ),
    )


def _seed_assertion_outcome(
    db_path: str,
    *,
    claim_id: str,
    assertion_id: str,
    slot_key: str,
    created_at: float,
    attempt_key: str | None = None,
) -> None:
    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            INSERT INTO l2_claim_projection_outcomes(
                outcome_id, claim_id, attempt_key, target_kind, target_id,
                target_slot_key, route_contract_version, outcome, created_at
            ) VALUES (?, ?, ?, 'assertion', ?, ?, ?, 'projected', ?)
            """,
            (
                f"assertion:{claim_id}:{assertion_id}",
                claim_id,
                attempt_key or f"attempt:{claim_id}",
                assertion_id,
                slot_key,
                ROUTE_CONTRACT_VERSION,
                created_at,
            ),
        )
        db.commit()


def _store(db_path: str, *, visible_event_ids: set[str]) -> L2CognitionStore:
    async def resolve(event_ids: list[str]) -> dict[str, float]:
        return {
            event_id: 1_700_000_000.0 for event_id in event_ids if event_id in visible_event_ids
        }

    return L2CognitionStore(
        db_path=db_path,
        evidence_timestamp_resolver=resolve,
    )


def _patch_portrait_clock(monkeypatch, clock: list[float]) -> None:
    def now() -> float:
        return clock[0]

    monkeypatch.setattr("magi.user_profile.portrait_claim_query.time.time", now)
    monkeypatch.setattr("magi.user_profile.portrait_projection_builder.time.time", now)


@pytest.mark.parametrize(
    ("predicate", "family", "trait_code", "value", "expected"),
    [
        ("LIKES", "preference_profile", "preference.affinity", "纯音乐", "喜欢「纯音乐」"),
        (
            "DISLIKES",
            "preference_profile",
            "preference.affinity",
            "嘈杂环境",
            "不喜欢「嘈杂环境」",
        ),
        (
            "INTERESTED_IN",
            "interest_profile",
            "interest.attention",
            "本地 AI",
            "对「本地 AI」感兴趣",
        ),
        ("REAL_NAME", "identity_profile", "identity.real_name", "明日香", "真实姓名是「明日香」"),
        (
            "PREFERRED_COMMUNICATION_STYLE",
            "communication_profile",
            "communication.response_style.preferred",
            "先讲结论",
            "偏好的沟通方式是「先讲结论」",
        ),
    ],
)
def test_tentative_claim_renderer_uses_only_typed_claim_and_route_fields(
    predicate: str,
    family: str,
    trait_code: str,
    value: str,
    expected: str,
) -> None:
    decision = classify_tentative_portrait_claim(
        {
            "availability": "active",
            "canonical_predicate": predicate,
            "object_display_text": value,
        },
        {
            "target_kind": "route",
            "target_slot_key": "slt_contract",
            "route_contract_version": ROUTE_CONTRACT_VERSION,
            "outcome": "routed",
            "details": _route_details(
                family=family,
                trait_code=trait_code,
                value_fingerprint="val_contract",
                natural_summary="不要采用这段不一致的模型摘要",
            ),
        },
    )

    assert decision is not None
    assert decision.statement == expected
    assert tentative_portrait_prompt_line(decision.statement) == (
        f"用户曾自述：{expected}（尚未形成长期结论）"
    )
    assert "模型摘要" not in decision.statement


def test_tentative_claim_policy_rejects_non_profile_and_stale_routes() -> None:
    claim = {
        "availability": "active",
        "canonical_predicate": "WORKS_ON",
        "object_display_text": "Magi",
    }
    project_route = {
        "target_kind": "route",
        "target_slot_key": "slt_project",
        "route_contract_version": ROUTE_CONTRACT_VERSION,
        "outcome": "routed",
        "details": _route_details(
            family="project_profile",
            trait_code="project.engagement.active",
            value_fingerprint="val_project",
        ),
    }
    stale_route = {
        **project_route,
        "route_contract_version": 0,
        "details": _route_details(
            family="preference_profile",
            trait_code="preference.affinity",
            value_fingerprint="val_stale",
        ),
    }

    assert classify_tentative_portrait_claim(claim, project_route) is None
    assert (
        classify_tentative_portrait_claim(
            {
                "availability": "active",
                "canonical_predicate": "LIKES",
                "object_display_text": "Magi",
            },
            stale_route,
        )
        is None
    )


def test_tentative_claim_renderer_never_falls_back_to_raw_reference():
    route = {
        "target_kind": "route", "target_slot_key": "slt_test",
        "route_contract_version": ROUTE_CONTRACT_VERSION, "outcome": "routed",
        "details": _route_details(
            family="preference_profile", trait_code="preference.affinity", value_fingerprint="val_test",
        ),
    }
    assert classify_tentative_portrait_claim({
        "availability": "active", "canonical_predicate": "LIKES",
        "object_value": "opaque-identity", "object_surface": "opaque-identity",
        "object_display_text": None,
    }, route) is None


@pytest.mark.parametrize("recorded_value", ["苹果", "Apple", "opaque-apple-identity"])
async def test_tentative_portrait_hydrates_catalog_name_across_reload_without_changing_claim(
    tmp_path, recorded_value,
):
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path, claim_id="clm_apple", event_id="event-apple", predicate="DISLIKES",
        object_value=recorded_value, family="preference_profile", trait_code="preference.affinity",
        slot_key="slt_apple", value_fingerprint="val_apple", created_at=100.0,
        surface_verified=recorded_value != "opaque-apple-identity",
    )
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO entity_catalog (entity_id, canonical_name, entity_type, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("opaque-apple-identity", "苹果", "other", 1.0, 1.0),
        )
        db.execute(
            "INSERT INTO l2_claim_entity_refs (claim_id, ref_role, entity_id, resolution_version, created_at) VALUES (?, ?, ?, ?, ?)",
            ("clm_apple", "object", "opaque-apple-identity", 1, 100.0),
        )
        original = db.execute("SELECT * FROM l2_grounded_claims WHERE claim_id = 'clm_apple'").fetchone()
    for _ in range(2):
        store = _store(db_path, visible_event_ids={"event-apple"})
        candidates = await list_tentative_portrait_claims(store, user_id="local_user")
        assert len(candidates) == 1
        assert candidates[0].prompt_line == "用户曾自述：不喜欢「苹果」（尚未形成长期结论）"
        assert candidates[0].basis_refs == ("event:event-apple",)
        projection = await UserPortraitProjectionBuilder(store).build("local_user")
        assert projection.prompt_summary == [candidates[0].prompt_line]
        assert not await portrait_projection_is_stale(projection, user_id="local_user", l2_store=store)
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT * FROM l2_grounded_claims WHERE claim_id = 'clm_apple'").fetchone() == original


async def test_tentative_portrait_drops_unresolved_identity_but_preserves_literal_address(tmp_path):
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    for claim_id, predicate, family, trait in (
        ("clm_unresolved", "LIKES", "preference_profile", "preference.affinity"),
        ("clm_address", "PREFERRED_FORM_OF_ADDRESS", "communication_profile", "communication.address.preferred"),
    ):
        _seed_claim(
            db_path, claim_id=claim_id, event_id=f"event-{claim_id}", predicate=predicate,
            object_value="opaque-identity", family=family, trait_code=trait,
            slot_key=f"slt_{claim_id}", value_fingerprint=f"val_{claim_id}", created_at=100.0,
            surface_verified=claim_id == "clm_address",
        )
        with sqlite3.connect(db_path) as db:
            db.execute(
                "INSERT INTO l2_claim_entity_refs (claim_id, ref_role, entity_id, resolution_version, created_at) VALUES (?, ?, ?, ?, ?)",
                (claim_id, "object", "opaque-identity", 1, 100.0),
            )
    store = _store(db_path, visible_event_ids={"event-clm_unresolved", "event-clm_address"})
    candidates = await list_tentative_portrait_claims(store, user_id="local_user")
    assert len(candidates) == 1
    assert candidates[0].claim_id == "clm_address"
    assert candidates[0].prompt_line == "用户曾自述：希望被称呼为「opaque-identity」（尚未形成长期结论）"


@pytest.mark.parametrize("name", ["小舟", ""])
async def test_profile_edit_retires_an_unprojected_tentative_address(tmp_path, name):
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    trait = "communication.address.preferred"
    slot = profile_literal_slot_key("user:local_user", trait)
    assert slot
    _seed_claim(
        db_path, claim_id="clm_address", event_id="chat", predicate="PREFERRED_FORM_OF_ADDRESS",
        object_value="asuka", family="communication_profile", trait_code=trait,
        slot_key=slot, value_fingerprint="val_old", created_at=100.0,
    )
    store = _store(db_path, visible_event_ids={"chat", "edit"})
    before = await UserPortraitProjectionBuilder(store).build("local_user")
    assert len(await list_tentative_portrait_claims(store, user_id="local_user")) == 1
    command = UserProfileCommandService(unified_memory=None, query_service=None)
    candidate, = command._build_assertion_candidates(
        user_id="local_user", updates={"preferred_form_of_address": name}, evidence_event_ids=["edit"],
    )
    await store.save_profile_assertion(candidate)
    assert await list_tentative_portrait_claims(store, user_id="local_user") == []
    assert await portrait_projection_is_stale(before, user_id="local_user", l2_store=store)
    after = await UserPortraitProjectionBuilder(store).build("local_user")
    assert "asuka" not in " ".join(after.prompt_summary)
    assert not await portrait_projection_is_stale(after, user_id="local_user", l2_store=store)


@pytest.mark.parametrize(("historical_ref", "surface_verified"), [(False, False), (True, False), (True, True)])
async def test_tentative_portrait_does_not_reinterpret_invalidated_reference_as_surface(
    tmp_path, historical_ref, surface_verified,
):
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path, claim_id="clm_removed", event_id="event-removed", predicate="LIKES",
        object_value="opaque-removed-identity", family="preference_profile", trait_code="preference.affinity",
        slot_key="slt_removed", value_fingerprint="val_removed", created_at=100.0,
        surface_verified=surface_verified,
    )
    if historical_ref:
        with sqlite3.connect(db_path) as db:
            db.execute(
                "INSERT INTO l2_claim_entity_refs (claim_id, ref_role, entity_id, resolution_version, created_at, invalidated_at, invalidated_reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("clm_removed", "object", "opaque-removed-identity", 1, 100.0, 101.0, "entity_deleted"),
            )
    store = _store(db_path, visible_event_ids={"event-removed"})
    assert await list_tentative_portrait_claims(store, user_id="local_user") == []
    projection = await UserPortraitProjectionBuilder(store).build("local_user")
    assert projection.prompt_summary == []


@pytest.mark.asyncio
async def test_builder_limits_visible_self_reports_deterministically(
    tmp_path,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path,
        claim_id="claim-like",
        event_id="event-like",
        predicate="LIKES",
        object_value="没有人声的音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_like",
        value_fingerprint="val_like",
        created_at=300.0,
        natural_summary="用户讨厌所有音乐",
    )
    _seed_claim(
        db_path,
        claim_id="claim-style",
        event_id="event-style",
        predicate="PREFERRED_COMMUNICATION_STYLE",
        object_value="先讲结论",
        family="communication_profile",
        trait_code="communication.response_style.preferred",
        slot_key="slt_style",
        value_fingerprint="val_style",
        created_at=290.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-third",
        event_id="event-third",
        predicate="REAL_NAME",
        object_value="明日香",
        family="identity_profile",
        trait_code="identity.real_name",
        slot_key="slt_name",
        value_fingerprint="val_name",
        created_at=280.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-hidden",
        event_id="event-hidden",
        predicate="LIKES",
        object_value="不可见内容",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_hidden",
        value_fingerprint="val_hidden",
        created_at=400.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-passive",
        event_id="event-passive",
        predicate="LIKES",
        object_value="被动观察内容",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_passive",
        value_fingerprint="val_passive",
        created_at=500.0,
        author_type="external",
        evidence_class="external_observation",
    )
    store = _store(
        db_path,
        visible_event_ids={
            "event-like",
            "event-style",
            "event-third",
            "event-passive",
        },
    )

    projection = await UserPortraitProjectionBuilder(store).build("local_user")

    assert projection.prompt_summary == [
        "用户曾自述：喜欢「没有人声的音乐」（尚未形成长期结论）",
        "用户曾自述：偏好的沟通方式是「先讲结论」（尚未形成长期结论）",
    ]
    assert projection.generated_by == "rule"
    assert projection.evidence_refs == [
        "event:event-like",
        "event:event-style",
        "tentative:claim:claim-like",
        "tentative:event:event-like",
        "tentative:claim:claim-style",
        "tentative:event:event-style",
    ]
    assert "用户讨厌所有音乐" not in "\n".join(projection.prompt_summary)
    assert "不可见内容" not in "\n".join(projection.prompt_summary)
    assert "被动观察内容" not in "\n".join(projection.prompt_summary)
    assert "明日香" not in "\n".join(projection.prompt_summary)


@pytest.mark.asyncio
async def test_query_uses_latest_route_and_dedupes_current_portrait_assertions(tmp_path) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    for claim_id, event_id, created_at in (
        ("claim-world", "event-world", 100.0),
        ("claim-duplicate", "event-duplicate", 110.0),
        ("claim-current-review", "event-review", 120.0),
    ):
        _seed_claim(
            db_path,
            claim_id=claim_id,
            event_id=event_id,
            predicate="LIKES",
            object_value="纯音乐",
            family="preference_profile",
            trait_code="preference.affinity",
            slot_key="slt_music",
            value_fingerprint="val_music",
            created_at=created_at,
        )
    _seed_assertion_outcome(
        db_path,
        claim_id="claim-world",
        assertion_id="assert-world",
        slot_key="slt_music",
        created_at=130.0,
    )
    _seed_assertion_outcome(
        db_path,
        claim_id="claim-current-review",
        assertion_id="assert-review",
        slot_key="slt_music",
        created_at=131.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-stale-route",
        event_id="event-stale-route",
        predicate="LIKES",
        object_value="旧路线内容",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_old",
        value_fingerprint="val_old",
        created_at=90.0,
    )
    with sqlite3.connect(db_path) as db:
        _seed_route_outcome(
            db,
            claim_id="claim-stale-route",
            outcome_id="route:claim-stale-route:2",
            outcome="unrouted",
            family="preference_profile",
            trait_code="preference.affinity",
            slot_key="slt_old",
            value_fingerprint="val_old",
            created_at=200.0,
        )
        db.commit()
    store = _store(
        db_path,
        visible_event_ids={
            "event-world",
            "event-duplicate",
            "event-review",
            "event-stale-route",
        },
    )

    candidates = await list_tentative_portrait_claims(
        store,
        user_id="local_user",
        current_assertion_ids={"assert-world", "assert-review"},
        visible_assertion_ids={"assert-world"},
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_query_hides_slot_conflicted_by_current_non_visible_assertion(
    tmp_path,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path,
        claim_id="claim-current",
        event_id="event-current-hidden",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_current",
        created_at=100.0,
    )
    _seed_assertion_outcome(
        db_path,
        claim_id="claim-current",
        assertion_id="assert-current",
        slot_key="slt_music",
        created_at=110.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-tentative-conflict",
        event_id="event-tentative-conflict",
        predicate="DISLIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_conflicting",
        created_at=120.0,
    )

    candidates = await list_tentative_portrait_claims(
        _store(db_path, visible_event_ids={"event-tentative-conflict"}),
        user_id="local_user",
        current_assertion_ids={"assert-current"},
        visible_assertion_ids=set(),
    )

    assert candidates == []


@pytest.mark.asyncio
async def test_query_keeps_claim_for_current_non_visible_assertion_value(tmp_path) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path,
        claim_id="claim-current",
        event_id="event-current-hidden",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_same",
        created_at=100.0,
    )
    _seed_assertion_outcome(
        db_path,
        claim_id="claim-current",
        assertion_id="assert-current",
        slot_key="slt_music",
        created_at=110.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-tentative-duplicate",
        event_id="event-tentative-duplicate",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_same",
        created_at=120.0,
    )

    candidates = await list_tentative_portrait_claims(
        _store(db_path, visible_event_ids={"event-tentative-duplicate"}),
        user_id="local_user",
        current_assertion_ids={"assert-current"},
        visible_assertion_ids=set(),
    )

    assert [candidate.claim_id for candidate in candidates] == ["claim-tentative-duplicate"]


@pytest.mark.asyncio
async def test_query_applies_limit_after_all_tentative_claim_eligibility_filters(
    tmp_path,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    visible_event_ids = {"event-valid"}
    for index in range(100):
        mode = index % 3
        claim_id = f"claim-invalid-{index:03d}"
        event_id = f"event-invalid-{index:03d}"
        passive = mode == 0
        non_profile = mode == 1
        if non_profile:
            visible_event_ids.add(event_id)
        _seed_claim(
            db_path,
            claim_id=claim_id,
            event_id=event_id,
            predicate="WORKS_ON" if non_profile else "LIKES",
            object_value="Magi" if non_profile else f"无效内容 {index}",
            family="project_profile" if non_profile else "preference_profile",
            trait_code=("project.engagement.active" if non_profile else "preference.affinity"),
            slot_key=f"slt_invalid_{index:03d}",
            value_fingerprint=f"val_invalid_{index:03d}",
            created_at=1_000.0 - index,
            author_type="external" if passive else "user",
            evidence_class=("external_observation" if passive else "user_self_report"),
        )
    _seed_claim(
        db_path,
        claim_id="claim-valid",
        event_id="event-valid",
        predicate="LIKES",
        object_value="有效自述",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_valid",
        value_fingerprint="val_valid",
        created_at=1.0,
    )

    candidates = await list_tentative_portrait_claims(
        _store(db_path, visible_event_ids=visible_event_ids),
        user_id="local_user",
        limit=1,
    )

    assert [candidate.claim_id for candidate in candidates] == ["claim-valid"]


@pytest.mark.asyncio
async def test_query_quarantines_conflicting_slot_and_dedupes_same_value(
    tmp_path,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    seeds = (
        (
            "claim-conflict-like",
            "event-conflict-like",
            "LIKES",
            "咖啡",
            "slt_conflict",
            "val_like",
            400.0,
        ),
        (
            "claim-conflict-dislike",
            "event-conflict-dislike",
            "DISLIKES",
            "咖啡",
            "slt_conflict",
            "val_dislike",
            390.0,
        ),
        (
            "claim-same-newer",
            "event-same-newer",
            "LIKES",
            "纯音乐",
            "slt_same",
            "val_same",
            300.0,
        ),
        (
            "claim-same-older",
            "event-same-older",
            "LIKES",
            "纯音乐",
            "slt_same",
            "val_same",
            290.0,
        ),
        (
            "claim-safe",
            "event-safe",
            "INTERESTED_IN",
            "本地 AI",
            "slt_safe",
            "val_safe",
            200.0,
        ),
    )
    for claim_id, event_id, predicate, value, slot_key, fingerprint, created_at in seeds:
        _seed_claim(
            db_path,
            claim_id=claim_id,
            event_id=event_id,
            predicate=predicate,
            object_value=value,
            family=("interest_profile" if predicate == "INTERESTED_IN" else "preference_profile"),
            trait_code=(
                "interest.attention" if predicate == "INTERESTED_IN" else "preference.affinity"
            ),
            slot_key=slot_key,
            value_fingerprint=fingerprint,
            created_at=created_at,
        )

    candidates = await list_tentative_portrait_claims(
        _store(db_path, visible_event_ids={seed[1] for seed in seeds}),
        user_id="local_user",
    )

    assert [candidate.claim_id for candidate in candidates] == [
        "claim-same-newer",
        "claim-safe",
    ]


@pytest.mark.asyncio
async def test_assertion_dedupe_uses_its_original_route_attempt(tmp_path) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path,
        claim_id="claim-asserted",
        event_id="event-asserted",
        predicate="LIKES",
        object_value="原始值",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_original",
        value_fingerprint="val_original",
        created_at=100.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-original-duplicate",
        event_id="event-original-duplicate",
        predicate="LIKES",
        object_value="原始值",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_original",
        value_fingerprint="val_original",
        created_at=90.0,
    )
    _seed_assertion_outcome(
        db_path,
        claim_id="claim-asserted",
        assertion_id="assert-original",
        slot_key="slt_original",
        attempt_key="attempt:claim-asserted",
        created_at=150.0,
    )
    with sqlite3.connect(db_path) as db:
        _seed_route_outcome(
            db,
            claim_id="claim-asserted",
            outcome_id="route:claim-asserted:reprojected",
            attempt_key="route-reproject:v-current:claim-asserted",
            outcome="routed",
            family="preference_profile",
            trait_code="preference.affinity",
            slot_key="slt_reprojected",
            value_fingerprint="val_reprojected",
            created_at=200.0,
        )
        db.commit()

    candidates = await list_tentative_portrait_claims(
        _store(
            db_path,
            visible_event_ids={
                "event-asserted",
                "event-original-duplicate",
            },
        ),
        user_id="local_user",
        current_assertion_ids={"assert-original"},
        visible_assertion_ids={"assert-original"},
    )

    assert [candidate.claim_id for candidate in candidates] == ["claim-asserted"]


@pytest.mark.asyncio
async def test_tombstone_and_expiry_remove_cached_tentative_lines_immediately(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-expiring",
        event_id="event-expiring",
        predicate="LIKES",
        object_value="夜间散步",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_expiring",
        value_fingerprint="val_expiring",
        created_at=100.0,
        fact_valid_to=200.0,
    )
    store = _store(db_path, visible_event_ids={"event-expiring"})
    projection = await UserPortraitProjectionBuilder(store).build("local_user")
    assert "夜间散步" in "\n".join(projection.prompt_summary)

    clock[0] = 250.0
    assert await portrait_projection_is_stale(
        projection,
        user_id="local_user",
        l2_store=store,
    )
    expired = await UserPortraitProjectionBuilder(store).build("local_user")
    assert "夜间散步" not in "\n".join(expired.prompt_summary)

    _seed_claim(
        db_path,
        claim_id="claim-forgotten",
        event_id="event-forgotten",
        predicate="INTERESTED_IN",
        object_value="旅行摄影",
        family="interest_profile",
        trait_code="interest.attention",
        slot_key="slt_forget",
        value_fingerprint="val_forget",
        created_at=180.0,
    )

    async def resolve_visible_events(event_ids: list[str]) -> dict[str, float]:
        return {
            event_id: 1_700_000_000.0
            for event_id in event_ids
            if event_id in {"event-expiring", "event-forgotten"}
        }

    store._evidence_timestamp_resolver = resolve_visible_events
    visible = await UserPortraitProjectionBuilder(store).build("local_user")
    assert "旅行摄影" in "\n".join(visible.prompt_summary)

    assert (
        await store.tombstone_source_events(
            ["event-forgotten"],
            reason="user_request",
        )
        == 1
    )
    assert await portrait_projection_is_stale(
        visible,
        user_id="local_user",
        l2_store=store,
    )
    forgotten = await UserPortraitProjectionBuilder(store).build("local_user")
    assert "旅行摄影" not in "\n".join(forgotten.prompt_summary)


@pytest.mark.asyncio
async def test_expiry_reveals_remaining_conflicted_value_and_invalidates_cache(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-retained",
        event_id="event-retained",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_retained",
        created_at=100.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-expiring-conflict",
        event_id="event-expiring-conflict",
        predicate="DISLIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_music",
        value_fingerprint="val_expiring_conflict",
        created_at=120.0,
        fact_valid_to=200.0,
    )
    store = _store(
        db_path,
        visible_event_ids={"event-retained", "event-expiring-conflict"},
    )

    conflicted = await UserPortraitProjectionBuilder(store).build("local_user")
    assert conflicted.prompt_summary == []

    clock[0] = 250.0
    assert await portrait_projection_is_stale(
        conflicted,
        user_id="local_user",
        l2_store=store,
    )
    rebuilt = await UserPortraitProjectionBuilder(store).build("local_user")
    assert rebuilt.prompt_summary == ["用户曾自述：喜欢「纯音乐」（尚未形成长期结论）"]
    assert not await portrait_projection_is_stale(
        rebuilt,
        user_id="local_user",
        l2_store=store,
    )


@pytest.mark.asyncio
async def test_expiry_changes_same_value_provenance_and_invalidates_cache(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-same-value-retained",
        event_id="event-same-value-retained",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_same_value",
        value_fingerprint="val_same_value",
        created_at=100.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-same-value-expiring",
        event_id="event-same-value-expiring",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_same_value",
        value_fingerprint="val_same_value",
        created_at=120.0,
        fact_valid_to=200.0,
    )
    store = _store(
        db_path,
        visible_event_ids={
            "event-same-value-retained",
            "event-same-value-expiring",
        },
    )

    projection = await UserPortraitProjectionBuilder(store).build("local_user")
    assert projection.prompt_summary == ["用户曾自述：喜欢「纯音乐」（尚未形成长期结论）"]
    assert projection.evidence_refs == [
        "event:event-same-value-expiring",
        "tentative:claim:claim-same-value-expiring",
        "tentative:event:event-same-value-expiring",
    ]

    clock[0] = 250.0
    assert await portrait_projection_is_stale(
        projection,
        user_id="local_user",
        l2_store=store,
    )
    rebuilt = await UserPortraitProjectionBuilder(store).build("local_user")
    assert rebuilt.prompt_summary == projection.prompt_summary
    assert rebuilt.evidence_refs == [
        "event:event-same-value-retained",
        "tentative:claim:claim-same-value-retained",
        "tentative:event:event-same-value-retained",
    ]
    assert not await portrait_projection_is_stale(
        rebuilt,
        user_id="local_user",
        l2_store=store,
    )


@pytest.mark.asyncio
async def test_forget_reveals_remaining_conflicted_value_and_invalidates_cache(
    tmp_path,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    _seed_claim(
        db_path,
        claim_id="claim-forget-retained",
        event_id="event-forget-retained",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_forget_conflict",
        value_fingerprint="val_forget_retained",
        created_at=100.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-forget-removed",
        event_id="event-forget-removed",
        predicate="DISLIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_forget_conflict",
        value_fingerprint="val_forget_removed",
        created_at=120.0,
    )
    store = _store(
        db_path,
        visible_event_ids={"event-forget-retained", "event-forget-removed"},
    )

    conflicted = await UserPortraitProjectionBuilder(store).build("local_user")
    assert conflicted.prompt_summary == []

    assert (
        await store.tombstone_source_events(
            ["event-forget-removed"],
            reason="user_request",
        )
        == 1
    )
    assert await portrait_projection_is_stale(
        conflicted,
        user_id="local_user",
        l2_store=store,
    )
    rebuilt = await UserPortraitProjectionBuilder(store).build("local_user")
    assert rebuilt.prompt_summary == ["用户曾自述：喜欢「纯音乐」（尚未形成长期结论）"]
    assert not await portrait_projection_is_stale(
        rebuilt,
        user_id="local_user",
        l2_store=store,
    )


@pytest.mark.asyncio
async def test_future_validity_start_invalidates_empty_tentative_cache(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-future-valid",
        event_id="event-future-valid",
        predicate="INTERESTED_IN",
        object_value="旅行摄影",
        family="interest_profile",
        trait_code="interest.attention",
        slot_key="slt_future_valid",
        value_fingerprint="val_future_valid",
        created_at=100.0,
        fact_valid_from=200.0,
    )
    store = _store(db_path, visible_event_ids={"event-future-valid"})

    before_start = await UserPortraitProjectionBuilder(store).build("local_user")
    assert before_start.prompt_summary == []

    clock[0] = 250.0
    assert await portrait_projection_is_stale(
        before_start,
        user_id="local_user",
        l2_store=store,
    )
    after_start = await UserPortraitProjectionBuilder(store).build("local_user")
    assert after_start.prompt_summary == ["用户曾自述：对「旅行摄影」感兴趣（尚未形成长期结论）"]
    assert not await portrait_projection_is_stale(
        after_start,
        user_id="local_user",
        l2_store=store,
    )


@pytest.mark.asyncio
async def test_candidate_crossing_before_projection_timestamp_invalidates_empty_cache(
    tmp_path,
    monkeypatch,
) -> None:
    from unittest.mock import AsyncMock
    from magi.user_profile import portrait_projection_freshness as freshness
    from magi.user_profile.models import PORTRAIT_PROMPT_CONTRACT_VERSION

    changed = AsyncMock(wraps=freshness._prompt_inputs_changed)
    monkeypatch.setattr(freshness, "_prompt_inputs_changed", changed)
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [250.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-crossed-before-stamp",
        event_id="event-crossed-before-stamp",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_crossed_before_stamp",
        value_fingerprint="val_crossed_before_stamp",
        created_at=100.0,
        fact_valid_from=200.0,
    )
    store = _store(db_path, visible_event_ids={"event-crossed-before-stamp"})
    projection = UserPortraitProjection(
        user_id="local_user",
        entity_id="user:local_user",
        prompt_summary=[],
        source_revision=await store.current_subject_revision("user:local_user"),
        source_generation=await store.current_clear_generation(),
        input_claim_highwater=await latest_portrait_claim_change_at(
            store,
            user_id="local_user",
        ),
        generated_at=clock[0],
        prompt_contract_version=PORTRAIT_PROMPT_CONTRACT_VERSION,
    )

    assert await portrait_projection_is_stale(
        projection,
        user_id="local_user",
        l2_store=store,
    )

    changed.assert_awaited_once()


@pytest.mark.asyncio
async def test_future_candidate_displaced_by_protected_goals_keeps_cache_fresh(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    _seed_claim(
        db_path,
        claim_id="claim-displaced",
        event_id="event-displaced",
        predicate="LIKES",
        object_value="纯音乐",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_displaced",
        value_fingerprint="val_displaced",
        created_at=100.0,
        fact_valid_from=200.0,
    )
    store = _store(db_path, visible_event_ids={"event-displaced"})
    async def current_assertions(**kwargs):
        return [{
            "assertion_id": f"assert-protected-{index}",
            "entity_id": "user:local_user", "entity_type": "user",
            "trait_family": family, "trait_name": trait,
            "trait_value": text, "natural_summary": text,
            "source_domain": "user_authored", "validation_state": "stable",
            "temporal_scope": scope, "confidence_score": 0.95,
            "evidence_events": [f"event-protected-{index}"], "updated_at": 100.0,
        } for index, (family, trait, text, scope) in enumerate([
            ("project_profile", "project.engagement.active", "用户长期推进 Magi。", "stable"),
            ("goal_profile", "goal.intent", "用户计划完成记忆迁移。", "recent"),
            ("goal_profile", "goal.intent", "用户计划验证桌面发布。", "recent"),
        ])]

    monkeypatch.setattr(store, "list_current_assertions", current_assertions)
    profile = UserProfileProjection(
        user_id="local_user",
        entity_id="user:local_user",
        preferred_form_of_address="小明",
        source_revision=await store.current_subject_revision("user:local_user"),
        source_generation=await store.current_clear_generation(),
    )
    projection = await UserPortraitProjectionBuilder(store, profile_projection=profile).build("local_user")
    cached_summary = list(projection.prompt_summary)
    assert len(cached_summary) == 4
    assert sum("近期计划" in line for line in cached_summary) == 2

    clock[0] = 250.0
    candidates = await list_tentative_portrait_claims(
        store,
        user_id="local_user",
    )
    assert [candidate.claim_id for candidate in candidates] == ["claim-displaced"]
    assert not await portrait_projection_is_stale(
        projection,
        user_id="local_user",
        l2_store=store,
        profile_projection=profile,
    )
    assert projection.prompt_summary == cached_summary


@pytest.mark.asyncio
async def test_unrelated_slot_expiry_does_not_invalidate_unchanged_prompt_selection(
    tmp_path,
    monkeypatch,
) -> None:
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    clock = [150.0]
    _patch_portrait_clock(monkeypatch, clock)
    for claim_id, event_id, value, slot_key, created_at in (
        ("claim-primary-a", "event-primary-a", "纯音乐", "slt_primary_a", 140.0),
        ("claim-primary-b", "event-primary-b", "本地 AI", "slt_primary_b", 130.0),
    ):
        _seed_claim(
            db_path,
            claim_id=claim_id,
            event_id=event_id,
            predicate="LIKES",
            object_value=value,
            family="preference_profile",
            trait_code="preference.affinity",
            slot_key=slot_key,
            value_fingerprint=f"val_{claim_id}",
            created_at=created_at,
        )
    _seed_claim(
        db_path,
        claim_id="claim-secondary-retained",
        event_id="event-secondary-retained",
        predicate="LIKES",
        object_value="咖啡",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_secondary",
        value_fingerprint="val_secondary_retained",
        created_at=110.0,
    )
    _seed_claim(
        db_path,
        claim_id="claim-secondary-expiring",
        event_id="event-secondary-expiring",
        predicate="DISLIKES",
        object_value="咖啡",
        family="preference_profile",
        trait_code="preference.affinity",
        slot_key="slt_secondary",
        value_fingerprint="val_secondary_expiring",
        created_at=120.0,
        fact_valid_to=200.0,
    )
    store = _store(
        db_path,
        visible_event_ids={
            "event-primary-a",
            "event-primary-b",
            "event-secondary-retained",
            "event-secondary-expiring",
        },
    )

    projection = await UserPortraitProjectionBuilder(store).build("local_user")
    original_summary = list(projection.prompt_summary)
    assert len(original_summary) == 2
    assert [
        candidate.claim_id
        for candidate in await list_tentative_portrait_claims(
            store,
            user_id="local_user",
        )
    ] == ["claim-primary-a", "claim-primary-b"]

    clock[0] = 250.0
    assert [
        candidate.claim_id
        for candidate in await list_tentative_portrait_claims(
            store,
            user_id="local_user",
        )
    ] == ["claim-primary-a", "claim-primary-b", "claim-secondary-retained"]
    assert not await portrait_projection_is_stale(
        projection,
        user_id="local_user",
        l2_store=store,
    )
    assert projection.prompt_summary == original_summary
