"""User edits and chat projections must share one governed profile field."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.context_scope import context_scope
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.l2.semantic_routing import SemanticRouteInput, derive_semantic_route
from magi.user_profile.command_service import UserProfileCommandService
from magi.user_profile.models import ProfileUpdatePatch
from magi.user_profile.projection_builder import UserProfileProjectionBuilder
from magi.user_profile.projection_repository import UserProfileProjectionRepository
from magi.user_profile.query_service import UserProfileQueryService

_ENTITY = "user:local_user"


def _chat_address(value="asuka", event_id="evt-chat"):
    route = derive_semantic_route(SemanticRouteInput(
        claim_id="clm_address", subject_id=_ENTITY, subject_type="user",
        canonical_predicate="PREFERRED_FORM_OF_ADDRESS", fact_kind="explicit_fact",
        object_type="concept", object_value=value, object_entity_id=None, temporal_cue="stable",
        specificity="concrete", target_from=None, target_to=None, raw_time_expression="",
        time_resolution="unscheduled",
    ))
    assert route.can_project_assertion
    now = time.time() - 30
    return {
        "entity_id": _ENTITY, "entity_type": "user", "trait_family": route.family,
        "trait_name": route.trait_code, "trait_value": route.canonical_value,
        "source_domain": "user_authored", "semantic_route_slot_key": route.slot_key,
        "temporal_scope": "persistent", "validation_state": "tentative",
        "evidence_events": [event_id], "inference_depth": "direct",
        "confidence_score": 0.9, "volatility_index": 0.1,
        "first_inferred_at": now, "last_validated_at": now,
    }


def _profile(store, *event_ids):
    write = AsyncMock(side_effect=event_ids)
    memory = SimpleNamespace(l1=object(), l2=store, store_governed_l1_event=write)
    query = UserProfileQueryService(
        repository=UserProfileProjectionRepository(store.db_path),
        builder=UserProfileProjectionBuilder(store),
    )
    command = UserProfileCommandService(unified_memory=memory, query_service=query)
    return command, query


async def _edit(command, name):
    return await command.update_from_settings(ProfileUpdatePatch(preferred_form_of_address=name))


async def test_editing_chat_address_preserves_audited_versions_and_clears_current_reads(l2_store_with_schema):
    store = l2_store_with_schema
    command, query = _profile(store, "confirm", "rename", "clear", "restore")
    chat = _chat_address()
    original_id = await store.upsert_assertion_candidate(chat)
    before = await query.get_current_profile()
    assert before.preferred_form_of_address == ""

    confirmed = await _edit(command, " asuka ")
    assert confirmed.field_sources["preferred_form_of_address"]["source"] == "settings_profile"
    assert confirmed.field_sources["preferred_form_of_address"]["assertion_id"] == original_id
    original = await store.get_tom_assertion(assertion_id=original_id)
    assert original["user_feedback"] == "confirmed"
    assert set(original["evidence_events"]) == {"evt-chat", "confirm"}
    assert original["slot_key"] == chat["semantic_route_slot_key"]

    changed = await _edit(command, "小舟")
    assert changed.preferred_form_of_address == "小舟"
    assert not changed.field_conflicts
    assert not await store.list_assertions_by_status(status="shadow")
    current, = await store.list_current_assertions(entity_id=_ENTITY)
    assert current["evidence_events"] == ["rename"]
    assert current["trait_value"] == "小舟"
    old = await store.get_tom_assertion(assertion_id=original_id)
    assert old["status"] == "superseded"
    assert old["valid_to"] == current["valid_from"]
    assert old["superseded_by"] == current["assertion_id"]

    cleared = await _edit(command, None)
    assert cleared.preferred_form_of_address == cleared.display_name == ""
    assert not cleared.field_sources and not cleared.field_conflicts
    assert not await store.list_current_assertions(entity_id=_ENTITY)
    assert not await store.list_tom_assertions(entity_id=_ENTITY)
    assert await store.count_tom_assertions(entity_id=_ENTITY) == 0
    assert not (await store.batch_list_current_assertions(entity_ids=[_ENTITY])).get(_ENTITY)
    assert not await store.get_tom_snapshot(entity_id=_ENTITY, entity_type="user")

    # An in-flight replay cannot reclaim a slot explicitly cleared while it was processing.
    await store.upsert_assertion_candidate(chat)
    assert not await store.list_current_assertions(entity_id=_ENTITY)
    assert not (await query.get_current_profile()).preferred_form_of_address
    assert not (await store.list_shadow_conflicts(entity_id=_ENTITY, entity_type="user")).pairs

    restored = await _edit(command, "asuka")
    assert restored.preferred_form_of_address == "asuka"
    current, = await store.list_current_assertions(entity_id=_ENTITY)
    assert current["assertion_id"] != original_id
    assert current["evidence_events"] == ["restore"]
    assert current["status"] == "stable"
    assert not (await store.list_shadow_conflicts(entity_id=_ENTITY, entity_type="user")).pairs


async def test_profile_edit_is_global_and_keeps_scoped_address(l2_store_with_schema):
    store = l2_store_with_schema
    scope = context_scope(project="magi")
    await store.upsert_assertion_candidate({**_chat_address("同事"), "scope": scope})
    command, _ = _profile(store, "confirm", "clear")
    assert (await _edit(command, "小舟")).preferred_form_of_address == "小舟"
    await _edit(command, "")
    await store.upsert_assertion_candidate(_chat_address())
    assert not (await store.list_shadow_conflicts(entity_id=_ENTITY, entity_type="user")).pairs
    assert not await store.list_current_assertions(entity_id=_ENTITY)
    scoped, = await store.list_current_assertions(entity_id=_ENTITY, context_scope=scope)
    assert scoped["trait_value"] == "同事"


async def test_profile_edit_never_confirms_rejected_or_withdrawn_candidates(l2_store_with_schema):
    store = l2_store_with_schema
    command, _ = _profile(store, "blocked", "withdrawn", None)
    original = await store.upsert_assertion_candidate(_chat_address())
    await store.apply_assertion_correction(
        assertion_id=original, request_id="reject", actor_id="local_user",
        correction_kind=CorrectionKind.RECORD_ERROR,
    )
    with pytest.raises(ValueError, match="correction or withdrawal"):
        await _edit(command, "asuka")
    await store.forget_source_events(["withdrawn"], reason="user_delete_event")
    with pytest.raises(ValueError, match="correction or withdrawal"):
        await _edit(command, "小舟")
    with pytest.raises(ValueError, match="retained audit evidence"):
        await _edit(command, "test")
    assert not await store.list_current_assertions(entity_id=_ENTITY)
    assert (await store.get_tom_assertion(assertion_id=original))["status"] == "user_rejected"
