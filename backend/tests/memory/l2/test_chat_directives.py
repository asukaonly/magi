"""Host-side decisions and transaction integrity for reviewed chat instructions."""

import sqlite3
import time

import pytest

from magi.memory.l2.phase1_models import ChatInstruction
from magi.memory.l2.semantic_routing import profile_literal_slot_key
from magi.user_profile.projection_builder import UserProfileProjectionBuilder
from memory.l2.test_profile_field_writes import _chat_address, _ENTITY


def _candidate(action, event_id, value, trait="communication.address.preferred", *, when=None):
    observed_at = when or time.time()
    return {
        **_chat_address(value, event_id),
        "trait_name": trait,
        "trait_family": "identity_profile"
        if trait.startswith("identity.")
        else "communication_profile",
        "semantic_route_slot_key": profile_literal_slot_key(_ENTITY, trait),
        "first_inferred_at": observed_at,
        "last_validated_at": observed_at,
        "chat_instruction": ChatInstruction(action, event_id, observed_at),
    }


def _receipts(store):
    with sqlite3.connect(store.db_path) as db:
        return db.execute(
            """SELECT event_id, action, assertion_id, previous_assertion_id
               FROM l2_chat_changes ORDER BY created_at"""
        ).fetchall()


async def test_chat_directive_accepts_current_choices_only_once_and_keeps_old_versions(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    write = store.upsert_assertion_candidate
    builder = UserProfileProjectionBuilder(store)
    first = _candidate("set", "e1", "Asuka")
    original = await write(first)
    assert (await builder.build()).preferred_form_of_address == "Asuka"
    assert (await store.get_tom_assertion(assertion_id=original))[
        "source_domain"
    ] == "user_authored"
    await write(first)
    await write(_candidate("set", "e2", "Asuka"))
    shadow = await write(_candidate("suggest", "e3", "Aya"))
    assert (await builder.build()).preferred_form_of_address == "Asuka"
    changed = await write(_candidate("change", "e4", "Lin"))
    assert (await store.get_tom_assertion(assertion_id=shadow))["status"] == "archived"
    assert (await store.get_tom_assertion(assertion_id=original))["status"] == "superseded"
    corrected = await write(_candidate("correct", "e5", "Ling"))
    assert (await builder.build()).preferred_form_of_address == "Ling"
    stopped = await write(_candidate("stop", "e6", "Ling", "communication.address.disallowed"))
    profile = await builder.build()
    assert not profile.preferred_form_of_address
    assert profile.communication["disallowed_forms_of_address"] == ["Ling"]
    assert _receipts(store) == [
        ("e1", "set", original, None),
        ("e3", "conflict", shadow, original),
        ("e4", "change", changed, original),
        ("e5", "correct", corrected, changed),
        ("e6", "stop", stopped, corrected),
    ]


async def test_stale_chat_rename_and_repeated_suggestions_never_override_current(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    write = store.upsert_assertion_candidate
    pending = await write(_candidate("suggest", "e1", "X"))
    assert not (await UserProfileProjectionBuilder(store).build()).preferred_form_of_address
    current = await write(_candidate("set", "e2", "X"))
    assert current == pending
    first = await write(_candidate("change", "e3", "Y", when=time.time() - 100))
    assert (await store.get_tom_assertion(assertion_id=first))["status"] == "shadow"
    assert first == await write(_candidate("suggest", "e4", "Y"))
    assert (await UserProfileProjectionBuilder(store).build()).preferred_form_of_address == "X"
    assert _receipts(store) == [
        ("e1", "suggest", pending, None),
        ("e2", "set", current, None),
        ("e3", "conflict", first, current),
    ]


async def test_shadow_is_not_reused_under_a_new_authoritative_version(l2_store_with_schema):
    store = l2_store_with_schema
    write = store.upsert_assertion_candidate
    await write(_candidate("set", "e1", "X"))
    old = await write(_candidate("suggest", "e2", "Y"))
    new = await write(_candidate("set", "e3", "Z"))
    with sqlite3.connect(store.db_path) as db:
        db.execute("UPDATE tom_trait_assertions SET status='shadow' WHERE assertion_id=?", (old,))
    proposal = await write(_candidate("suggest", "e4", "Y"))
    assert proposal != old
    assert _receipts(store)[-1] == ("e4", "conflict", proposal, new)


@pytest.mark.parametrize("trait", ["identity.real_name", "identity.birth_year"])
async def test_private_identity_and_ungrounded_instructions_do_not_take_effect(
    l2_store_with_schema, trait
):
    store = l2_store_with_schema
    proposed = await store.upsert_assertion_candidate(_candidate("remember", "e1", "1997", trait))
    assert (await store.get_tom_assertion(assertion_id=proposed))["status"] == "tentative"
    for index, patch in enumerate(
        [
            {"source_domain": "external_activity"},
            {"evidence_events": ["different"]},
            {"temporal_scope": "recent"},
            {"chat_instruction": {"action": "set"}},
        ]
    ):
        await store.upsert_assertion_candidate(
            {**_candidate("set", f"invalid-{index}", "X"), **patch}
        )
    assert _receipts(store) == [("e1", "suggest", proposed, None)]


async def test_retaining_a_fact_cannot_choose_an_address_or_response_style(l2_store_with_schema):
    store = l2_store_with_schema
    for event, trait, value in [
        ("name", "communication.address.preferred", "许航"),
        ("style", "communication.response_style.preferred", "Short replies"),
    ]:
        key = await store.upsert_assertion_candidate(_candidate("remember", event, value, trait))
        assert (await store.get_tom_assertion(assertion_id=key))["user_feedback"] != "confirmed"
    assert _receipts(store) == []
    assert not (await UserProfileProjectionBuilder(store).build()).preferred_form_of_address


async def test_chat_style_confirmation_and_receipt_commit_or_rollback_together(
    l2_store_with_schema, monkeypatch
):
    store = l2_store_with_schema
    style = _candidate("set", "e1", "先给结论", "communication.response_style.preferred")

    async def fail(*args, **kwargs):
        raise RuntimeError("receipt failure")

    with monkeypatch.context() as patch:
        patch.setattr("magi.memory.l2.assertions.write.record_chat_change", fail)
        with pytest.raises(RuntimeError, match="receipt failure"):
            await store.upsert_assertion_candidate(style)
    assert not await store.list_current_assertions(entity_id=_ENTITY)
    assertion_id = await store.upsert_assertion_candidate(style)
    row = await store.get_tom_assertion(assertion_id=assertion_id)
    assert (row["status"], row["user_feedback"]) == ("stable", "confirmed")
    assert _receipts(store) == [("e1", "set", assertion_id, None)]


async def test_auto_applied_choice_is_not_independent_authority_after_source_withdrawal(
    l2_store_with_schema,
):
    store = l2_store_with_schema
    await store.upsert_assertion_candidate(_candidate("set", "e1", "X"))
    await store.forget_source_events(["e1"], reason="user_delete_event")
    assert not await store.list_current_assertions(entity_id=_ENTITY)


def test_invalid_instruction_cannot_apply_after_claim_grounding():
    from magi.memory.l2.assertions.materialize import materialize_assertion
    from magi.memory.l2.phase1_models import L2TemporalCue
    from memory.l2.test_assertion_materializer import _claim, _input, _route, NOW

    claim = _claim(predicate="PREFERRED_FORM_OF_ADDRESS", object_ref="X", fact_kind="explicit_fact")
    claim.chat_instruction = ChatInstruction("set", "other", NOW)
    route = _route(claim, object_entity_id=None)
    assert "chat_instruction" not in materialize_assertion(_input(claim, route)).candidate
    claim.chat_instruction = ChatInstruction("set", "evt_1", NOW)
    decision = materialize_assertion(_input(claim, route))
    assert decision.candidate["chat_instruction"] == claim.chat_instruction
    for cue in (L2TemporalCue.ONE_OFF, L2TemporalCue.RECENT):
        claim.temporal_cue = cue
        assert materialize_assertion(_input(claim, route)).action == "event_only"


async def test_repeated_stop_does_not_retire_an_unrelated_address(l2_store_with_schema):
    store = l2_store_with_schema
    await store.upsert_assertion_candidate(_candidate("set", "e1", "X"))
    for event_id in ("e2", "e3"):
        await store.upsert_assertion_candidate(
            _candidate("stop", event_id, "Y", "communication.address.disallowed")
        )
    assert (await UserProfileProjectionBuilder(store).build()).preferred_form_of_address == "X"
    assert [row[1] for row in _receipts(store)] == ["set", "stop"]


async def test_second_stop_retires_current_name_without_overwriting_previous_prohibition(l2_store_with_schema):
    store = l2_store_with_schema
    write = store.upsert_assertion_candidate
    builder = UserProfileProjectionBuilder(store)
    trait = "communication.address.disallowed"
    first = await write(_candidate("stop", "e1", "小舟", trait))
    current = await write(_candidate("set", "e2", "小周"))
    second = await write(_candidate("stop", "e3", "小周", trait))
    assert (await store.get_tom_assertion(assertion_id=current))["status"] == "superseded"
    assert (await store.get_tom_assertion(assertion_id=second))["status"] == "shadow"
    profile = await builder.build()
    assert not profile.preferred_form_of_address
    assert profile.communication["disallowed_forms_of_address"] == ["小舟"]
    assert _receipts(store)[-1] == ("e3", "conflict", second, first)
    await store.forget_source_events(["e3"], reason="user_delete_event")
    assert (await builder.build()).communication["disallowed_forms_of_address"] == ["小舟"]


async def test_ordinary_assertion_logs_omit_current_and_proposed_values(l2_store_with_schema, monkeypatch):
    from unittest.mock import Mock

    log = Mock()
    monkeypatch.setattr("magi.memory.l2.assertions.write.logger", log)
    write = l2_store_with_schema.upsert_assertion_candidate
    await write(_candidate("set", "e1", "private-original"))
    await write(_candidate("suggest", "e2", "private-suggestion"))
    await write(_candidate("change", "e3", "private-replacement"))
    output = str(log.mock_calls)
    assert "shadowed" in output and "superseded" in output
    assert "private-" not in output
