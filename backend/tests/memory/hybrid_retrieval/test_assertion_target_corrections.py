"""Correction authority retains an unchanged text target across source lifecycle."""

from __future__ import annotations

import time

import aiosqlite
import pytest

from magi.context.assembler import PromptContextAssembler
from magi.context.renderer import PromptContextRenderer
from magi.context.user_profile_service import UserProfileService
from magi.i18n import language_context
from magi.memory.hybrid_retrieval.l2_handler import L2Handler
from magi.memory.hybrid_retrieval.models import L2Conditions, L2SemanticFrame, RetrievalPayload, RetrievalQuery
from magi.memory.l2.assertion_display import FactCompleteness, render_assertion_fact
from magi.memory.l2.corrections.cache_signals import subject_change_signal
from magi.memory.l2.corrections.models import CorrectionKind, CorrectionTargetKind
from magi.memory.retrieval_projection import project_historical_recall
from magi.user_profile.portrait_projection_builder import UserPortraitProjectionBuilder
from magi.user_profile.portrait_projection_repository import UserPortraitProjectionRepository
from magi.user_profile.ports import UserProjectionRepositories
from magi.user_profile.projection_repository import UserProfileProjectionRepository
from magi.memory.l2.retrieval.assertion_targets import hydrate_assertion_targets
from memory.l2.test_preference_exclusions import _open, _read
from memory.l2.test_preference_lifecycle import _claim_response, _ingest_response

_TARGET = "陶笛"
_SOURCE = "text-preference-source"
_SCOPE = {"all_of": [{"dimension": "project", "context_id": "ctx_project_" + "a" * 64}]}


@pytest.fixture
async def text_preference(tmp_path):
    store, adapter = await _open(tmp_path)
    try:
        text = f"我喜欢{_TARGET}"
        await _ingest_response(
            store, adapter, _SOURCE, text,
            _claim_response(target=_TARGET, text_target=True),
        )
        yield store
    finally:
        await store.shutdown()


async def _recall(store, *, context_scope=None):
    result = await L2Handler(store.l2).execute(
        L2Conditions(
            content_query=_TARGET,
            semantic_frame=L2SemanticFrame("affinity", "self", "unknown"),
            predicate_family="preference",
            include_relationships=False,
            include_tom_snapshot=False,
            context_scope=context_scope or {},
        ),
        user_id="u1",
    )
    return result["assertions"]


async def _correct(store, *, request_id="first-correction", value="dislike", **kwargs):
    current = (await store.l2.list_current_assertions(entity_id="user:u1"))[0]
    result = await store.l2.apply_assertion_correction(
        assertion_id=current["assertion_id"],
        request_id=request_id,
        actor_id="user:u1",
        correction_kind=kwargs.pop("correction_kind", CorrectionKind.RECORD_ERROR),
        replacement_value=value,
        **kwargs,
    )
    assert result is not None
    return result


@pytest.mark.asyncio
async def test_manual_correction_target_survives_original_source_forget_and_second_correction(text_preference):
    store = text_preference
    assert len(await _recall(store)) == 1
    first = await _correct(store)
    assert first["correction"]["before"]["target"] == _TARGET
    corrected_id = first["current_assertion"]["assertion_id"]
    rows = await _recall(store)
    assert [(row["assertion_id"], row["trait_value"], row["target"]) for row in rows] == [
        (corrected_id, "dislike", _TARGET)
    ]
    assert not await _read(
        store,
        "SELECT 1 FROM l2_claim_projection_outcomes WHERE target_id = ? AND target_kind = 'assertion'",
        (corrected_id,),
    )

    await store.forget_source_events([_SOURCE])
    assert not await store.l2.list_grounded_claims()
    rows = await _recall(store)
    assert [(row["assertion_id"], row["trait_value"]) for row in rows] == [(corrected_id, "dislike")]

    second = await _correct(store, request_id="second-correction", value="like")
    assert second["correction"]["before"]["target"] == _TARGET
    rows = await _recall(store)
    assert [(row["assertion_id"], row["trait_value"], row["target"]) for row in rows] == [
        (second["current_assertion"]["assertion_id"], "like", _TARGET)
    ]


@pytest.mark.asyncio
async def test_forgetting_correction_source_uses_existing_authority_revert(text_preference):
    store = text_preference
    first = await _correct(store, source_event_id="feedback-source")
    corrected_id = first["current_assertion"]["assertion_id"]
    assert (await _recall(store))[0]["assertion_id"] == corrected_id

    await store.forget_source_events(["feedback-source"])
    rows = await _recall(store)
    assert len(rows) == 1
    assert rows[0]["trait_value"] == "like"
    assert rows[0]["assertion_id"] != corrected_id
    assert rows[0]["target"] == _TARGET
    await store.forget_source_events([_SOURCE])
    assert not await _recall(store)


@pytest.mark.asyncio
async def test_reverting_second_correction_preserves_first_authority_target(text_preference):
    store = text_preference
    first = await _correct(store)
    second = await _correct(store, request_id="second-correction", value="like")
    await store.l2.revert_assertion_correction(
        correction_id=second["correction"]["correction_id"],
        request_id="revert-second",
        actor_id="user:u1",
    )
    rows = await _recall(store)
    assert [(row["assertion_id"], row["trait_value"], row["target"]) for row in rows] == [
        (first["current_assertion"]["assertion_id"], "dislike", _TARGET)
    ]


@pytest.mark.asyncio
async def test_scope_refinement_retains_target_but_requires_matching_scope(text_preference):
    store = text_preference
    result = await _correct(
        store,
        correction_kind=CorrectionKind.SCOPE_REFINEMENT,
        value="like",
        scope=_SCOPE,
    )
    assert not await _recall(store)
    rows = await _recall(store, context_scope=_SCOPE)
    assert [(row["assertion_id"], row["target"]) for row in rows] == [
        (result["current_assertion"]["assertion_id"], _TARGET)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [
    ("entity_id", "user:other"),
    ("slot_key", "slot-other"),
    ("target_entity_id", "concept:other"),
    ("target_entity_type", "other"),
    ("target_scope", "entity_bound"),
    ("trait_name", "preference.other"),
    ("previous_version_id", "assertion-other"),
    ("authority_ref", "correction:other"),
])
async def test_target_snapshot_does_not_cross_changed_assertion_identity(text_preference, field, value):
    store = text_preference
    first = await _correct(store)
    assertion = dict(first["current_assertion"])
    assertion["target"] = "stale literal"
    assertion["target_entity_name"] = "stale name"
    assertion[field] = value
    await hydrate_assertion_targets(
        store.l2.db_path, [assertion], effective_at=time.time(), effective_range=None,
    )
    assert "target" not in assertion
    assert "target_entity_name" not in assertion


def _assembler(store):
    path = store.memory_db_path
    repositories = UserProjectionRepositories(
        profile=UserProfileProjectionRepository(path),
        portrait=UserPortraitProjectionRepository(path),
        subject_change_signal=lambda subject: subject_change_signal(path, subject),
    )
    return PromptContextAssembler(
        user_profile_service=UserProfileService(store, cache_ttl=3600, repositories=repositories)
    )


async def _chat_context(assembler, session):
    context = await assembler.assemble(
        agent_id="chat", agent_type="chat", scenario="chat", task_category="chat",
        user_id="u1", session_id=session, persona_name="Magi", user_message="你好",
    )
    return PromptContextRenderer().render_prompt_layers(context).working_context


@pytest.mark.asyncio
async def test_manual_preference_supersedes_warm_chat_and_new_session_after_forget(text_preference):
    store = text_preference
    with language_context("zh-CN"):
        active = _assembler(store)
        initial = await _chat_context(active, "original")
        assert "用户不喜欢陶笛" not in initial
        await _correct(
            store, correction_kind=CorrectionKind.SITUATION_CHANGED,
            effective_at=time.time(), reason="INTERNAL-NOTE",
        )
        for removed in (False, True):
            if removed:
                await store.forget_source_events([_SOURCE])
            for assembler, session in ((active, "original"), (_assembler(store), "new")):
                current = await _chat_context(assembler, session)
                assert "用户不喜欢陶笛" in current
                assert "用户喜欢陶笛" not in current and "INTERNAL-NOTE" not in current
            envelope = project_historical_recall(
                payload=RetrievalPayload(l2_assertions=await _recall(store)),
                request=RetrievalQuery(query="我对陶笛的看法？", query_mode="exact_fact"),
                canonical_names={"user:u1": "本人"},
            )
            fact, = envelope.findings
            assert (fact["target"], fact["value"]) == (_TARGET, "dislike")
            assert fact["authority_ref"].startswith("correction:")
            assert "INTERNAL-NOTE" not in str(envelope)


async def _displayed_preference(store, assertion_id, value, *, expected_target=_TARGET):
    rows = await store.l2.list_current_assertions(entity_id="user:u1")
    row, = await store.l2.presentation.decorate_assertions(rows)
    assert row["assertion_id"] == assertion_id
    assert row["trait_value"] == value
    assert row["display_status"] == "complete"
    assert expected_target in row["display_text"]
    portrait = await UserPortraitProjectionBuilder(store.l2).build("u1")
    item, = [item for group in portrait.world["groups"] for item in group["items"]
             if item["id"] == assertion_id]
    assert item["text"] == row["display_text"]
    assert item["source_key"] == "user_correction"
    assert item["evidence_basis"] == "user_confirmed" and item["basis_count"] == 0
    assert any(row["display_text"] in line for line in portrait.prompt_summary)
    assert "INTERNAL-NOTE" not in str(portrait)
    return row


@pytest.mark.asyncio
async def test_literal_change_reaches_portrait_query_and_history_with_no_old_source(text_preference):
    store = text_preference
    at = time.time()
    corrected = await _correct(
        store, correction_kind=CorrectionKind.SITUATION_CHANGED, effective_at=at, reason="INTERNAL-NOTE"
    )
    current = corrected["current_assertion"]
    assert corrected["correction"]["before"]["target"] == _TARGET
    row = (await _recall(store))[0]
    assert render_assertion_fact(row).completeness == FactCompleteness.COMPLETE
    for when, value in ((at - 0.001, "like"), (at, "dislike")):
        observed, = await store.l2.list_current_assertions(entity_id="user:u1", effective_at=when)
        assert observed["trait_value"] == value
    for withdrawn in (False, True):
        if withdrawn:
            await store.forget_source_events([_SOURCE])
            assert not await store.l2.list_grounded_claims()
        presented = await _displayed_preference(store, current["assertion_id"], "dislike")
        history = await store.l2.get_assertion_correction_history(slot_key=current["slot_key"])
        versions, corrections = await store.l2.presentation.prepare_correction_history(
            target_kind=CorrectionTargetKind.ASSERTION,
            versions=history["assertions"], corrections=history["corrections"],
        )
        assert versions[-1]["display_text"] == presented["display_text"]
        assert corrections[0]["replacement"]["display_text"] == presented["display_text"]
        if withdrawn:
            assert corrections[0]["before"] is None
            assert corrections[0]["reason"] is None
        else:
            assert _TARGET in corrections[0]["before"]["display_text"]
    second = await _correct(store, request_id="second-correction", value="like")
    await _displayed_preference(store, second["current_assertion"]["assertion_id"], "like")
    history = await store.l2.get_assertion_correction_history(slot_key=current["slot_key"])
    _, corrections = await store.l2.presentation.prepare_correction_history(
        target_kind=CorrectionTargetKind.ASSERTION,
        versions=history["assertions"], corrections=history["corrections"],
    )
    records = {correction["correction_id"]: correction for correction in corrections}
    assert len(records) == 2
    assert all(_TARGET in correction["replacement"]["display_text"] for correction in corrections)
    previous = records[corrected["correction"]["correction_id"]]
    assert previous["before"] is None and not previous["can_revert"]
    assert records[second["correction"]["correction_id"]]["can_revert"]
    await store.l2.revert_assertion_correction(
        correction_id=second["correction"]["correction_id"], request_id="undo", actor_id="user:u1",
    )
    await _displayed_preference(store, current["assertion_id"], "dislike")


@pytest.mark.asyncio
async def test_catalog_target_and_unresolved_object_remain_distinct(tmp_path):
    from memory.l2.test_preference_exclusions import _say

    store, adapter = await _open(tmp_path)
    try:
        await _say(store, adapter, "apple")
        result = await _correct(store)
        current = result["current_assertion"]
        await _displayed_preference(store, current["assertion_id"], "dislike", expected_target="苹果")
        envelope = project_historical_recall(
            payload=RetrievalPayload(l2_assertions=[current]),
            request=RetrievalQuery(query="我对苹果的看法？"),
            canonical_names={current["target_entity_id"]: "苹果", "user:u1": "本人"},
        )
        assert envelope.findings[0]["target"] == "苹果"
        await store.forget_source_events(["apple"])
        await _displayed_preference(store, current["assertion_id"], "dislike", expected_target="苹果")
        async with aiosqlite.connect(store.l2.db_path) as db:
            await db.execute("DELETE FROM entity_catalog WHERE entity_id=?", (current["target_entity_id"],))
            await db.commit()
        row, = await store.l2.presentation.decorate_assertions([{**current, "target": "untrusted"}])
        assert row["display_status"] == "partial"
        assert "untrusted" not in str(row)
        portrait = await UserPortraitProjectionBuilder(store.l2).build("u1")
        assert not portrait.prompt_summary
    finally:
        await store.shutdown()

@pytest.mark.asyncio
async def test_correction_target_search_honors_identity_and_nullable_originals(text_preference):
    store = text_preference
    result = await _correct(store)
    expected = result["current_assertion"]["assertion_id"]
    await store.forget_source_events([_SOURCE])
    async with aiosqlite.connect(store.l2.db_path) as db:
        await db.execute("""
            UPDATE memory_corrections SET before_json = json_set(
                before_json, '$.target_entity_id', NULL, '$.target_entity_type', NULL
            )
        """)
        await db.commit()
    await _displayed_preference(store, expected, "dislike")
    assert await store.l2.count_tom_assertions(query=_TARGET) == 1
    items = await store.l2.list_tom_assertions(query=_TARGET)
    assert [item["assertion_id"] for item in items] == [expected]

    async with aiosqlite.connect(store.l2.db_path) as db:
        await db.execute("""
            UPDATE memory_corrections SET before_json = json_set(before_json, '$.entity_id', 'user:other')
        """)
        await db.commit()
    assert await store.l2.count_tom_assertions(query=_TARGET) == 0
    assert not await store.l2.list_tom_assertions(query=_TARGET)
    row, = await store.l2.presentation.decorate_assertions(items)
    assert row["display_status"] == "partial"
    assert _TARGET not in row["display_text"]
