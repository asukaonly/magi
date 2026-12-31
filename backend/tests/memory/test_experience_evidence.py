"""Check author attribution and full authorization independent of result size."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
from magi.memory.retrieval_projection_findings import _project_experiences
from magi.memory.tool_context_layers import compact_experiences
from magi.memory.tool_context_rendering import _render_experiences


def test_correction_survives_tool_window_without_narrative_confidence():
    items = [dict(user_label="京都", magi_interpretation="开心旅游", user_note="去出差",
                  narrative_score=0.92, source_event_ids=["e"])]
    finding = _project_experiences(items)[0]
    assert "去出差" in finding["statement"] and "开心旅游" not in str(finding)
    assert "confidence" not in finding and finding["ranking"]["narrative_score"] == 0.92
    text = _render_experiences(compact_experiences(items, max_items=1, max_text_chars=40))
    assert "去出差" in text and "开心旅游" not in text


@pytest.mark.asyncio
async def test_full_governance_checks_every_leaf_even_beyond_page(runtime_paths_with_schema):
    events = {str(i): dict(event_id=str(i), account="A", user_id="u",
                           source="manual", event_type="note", timestamp=1, l1_retrieval_scope="fact_authoritative") for i in range(501)}
    memory = SimpleNamespace(
        memory_db_path=str(runtime_paths_with_schema.memory_db_path),
        l1=SimpleNamespace(fetch_events=AsyncMock(side_effect=lambda ids: [events[k] for k in ids])),
    )
    payload = RetrievalPayload(l1_events=list(events.values())[:5], l3_reflections=[{"source_event_ids":list(events)}])
    request = RetrievalQuery(query="demo", user_id="u", is_local_llm=True)
    scope = RetainedSourceScope(("A",), lambda row: row["account"]=="A")
    visible = await scope.restrict_verified(payload, memory=memory, request=request)
    assert visible.l3_reflections == payload.l3_reflections and len(visible.l1_events) == 5
    events["500"]["account"] = "B"
    assert not (await scope.restrict_verified(payload, memory=memory, request=request)).l3_reflections


@pytest.fixture
async def experience_memory(tmp_path):
    from memory.test_durable_forgetting import _build_memory

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        yield memory
    finally:
        await memory.shutdown()


async def _confirmed(memory, ids, *, note="This was a business trip"):
    from magi.memory.l2.experiences.curation_drafts import DraftStore

    store = DraftStore(memory.l2.db_path, "u1")
    times = {key: 100 + i for i, key in enumerate(ids)}
    draft = await store.create_draft("create", {}, times)
    await store.edit(draft, (await store.read_draft(draft))["revision"], {
        "title": "Kyoto", "user_note": note, "user_cover_asset_ref": "private-cover",
    }, times)
    return await store.confirm(draft, (await store.read_draft(draft))["revision"], "confirm", times)


@pytest.mark.asyncio
async def test_cloud_recall_preserves_only_bound_experience_identity(experience_memory, monkeypatch):
    from uuid import UUID, uuid4

    from magi.memory.l2.experiences.curation_drafts import DraftStore
    from magi.memory.hybrid_retrieval.models import RetrievalConfig
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from memory.test_durable_forgetting import _event

    # The middle digits of this generated UUID match the payment-card filter.
    issued = UUID("50dbe7fe-2366-4289-9031-933236d380bd")
    identifiers = iter((uuid4(), issued))
    monkeypatch.setattr("magi.memory.l2.experiences.curation_drafts.uuid4", lambda: next(identifiers))
    await experience_memory.l1.store(_event("journey", content="Kyoto"))
    key = await _confirmed(experience_memory, ["journey"])
    assert key == str(issued)
    request = RetrievalQuery(query="Kyoto", query_mode="experience_recall", user_id="u1", is_local_llm=False)
    service = HybridRetrievalService(experience_memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    payload = await service.query(request)
    [experience] = payload.l2_experiences
    assert experience["experience_id"] == key
    assert experience["user_note"] == "This was a business trip"

    store = DraftStore(experience_memory.l2.db_path, "u1")
    await store.annotate(key, (await store.read(key))["annotation_revision"], {"user_note": key})
    assert not (await service.query(request)).l2_experiences


@pytest.mark.parametrize("bound", [True, False])
def test_cloud_identity_is_scoped_to_an_authorized_canonical_field(bound):
    from magi.memory.hybrid_retrieval.model_egress import apply_llm_egress_privacy, resolved_references

    key = "50dbe7fe-2366-4289-9031-933236d380bd"
    masked = "50dbe7fe-[REDACTED_CARD]d380bd"
    assertion = "assert_211dbe291e0b4251854081556e9b125c"
    masked_assertion = "assert_211dbe291e0b[REDACTED_CARD]e9b125c"
    payload = RetrievalPayload(
        l2_assertions=[
            {"assertion_id": assertion, "trait_value": assertion, "metadata": {"assertion_id": assertion}},
            {"assertion_id": assertion + "-extra"},
        ],
        l2_experiences=[
            {"experience_id": key, "user_note": key, "other": {"experience_id": key}},
            {"experience_id": key + "-untrusted"},
        ],
        l1_events=[{"event_id": "event", "metadata_json": {"experience_id": key}}],
        trace={"experience_id": key},
    )
    references = resolved_references(payload) if bound else frozenset()
    payload.l2_assertions.append({"assertion_id": assertion[:-1] + "a"})
    result = apply_llm_egress_privacy(
        request=RetrievalQuery(query="Kyoto", is_local_llm=False),
        payload=payload, references=references,
    )
    assert result.l2_assertions == [
        {"assertion_id": assertion if bound else masked_assertion, "trait_value": masked_assertion,
         "metadata": {"assertion_id": masked_assertion}},
        {"assertion_id": masked_assertion + "-extra"},
        {"assertion_id": masked_assertion[:-1] + "a"},
    ]
    assert result.l2_experiences == [
        {"experience_id": key if bound else masked, "user_note": masked, "other": {"experience_id": masked}},
        {"experience_id": masked + "-untrusted"},
    ]
    assert result.l1_events[0]["metadata_json"]["experience_id"] == masked
    assert result.trace["experience_id"] == masked
    assert result.trace["egress_privacy"]["redacted"] is True


@pytest.mark.asyncio
async def test_scoped_chat_rechecks_all_501_members_and_old_field_dependencies(experience_memory):
    from dataclasses import replace

    import aiosqlite

    from magi.memory.experience_evidence import authorize_experiences
    from magi.memory.hybrid_retrieval.retained_scope import bind_retained_scope
    from memory.test_durable_forgetting import _event

    memory = experience_memory
    ids = [f"r{i:03}" for i in range(501)]
    for i, key in enumerate(ids):
        await memory.l1.store(replace(
            _event(key, timestamp=100 + i, content="Kyoto"), source="browser",
            metadata_json={"source_connection_id": "B" if i == 500 else "A"},
        ))
    key = await _confirmed(memory, ids)
    request = RetrievalQuery(query_mode="experience_recall", query="Kyoto", user_id="u1", is_local_llm=True)
    payload = RetrievalPayload(l1_events=await memory.l1.fetch_events(ids[:1]))
    scoped = RetainedSourceScope(("A",), lambda row: row["metadata_json"]["source_connection_id"] == "A")
    with bind_retained_scope(scoped):
        assert not await authorize_experiences(memory, payload, request)
    with bind_retained_scope(RetainedSourceScope(("A", "B"), lambda _: True)):
        payload.l2_experiences = await authorize_experiences(memory, payload, request)
    assert len(payload.l2_experiences[0]["source_event_ids"]) == 501
    assert "private-cover" not in str(payload.l2_experiences)
    visible = await scoped.restrict_verified(payload, memory=memory, request=request)
    assert len(visible.l1_events) == 1 and not visible.l2_experiences

    async with aiosqlite.connect(memory.memory_db_path) as db:
        await db.execute("UPDATE experience_members SET role='excluded' WHERE member_id='r500'")
        await db.execute("UPDATE experiences SET source_event_count=500,structure_revision=structure_revision+1")
        await db.execute("INSERT INTO experience_dependencies VALUES(?,'user_label','r500')", (key,))
        await db.commit()
        assert not (await scoped.restrict_verified(payload, memory=memory, request=request)).l2_experiences
        await db.execute("DELETE FROM experience_dependencies")
        await db.commit()
        refreshed = await scoped.restrict_verified(payload, memory=memory, request=request)
        assert refreshed.l2_experiences[0]["source_event_ids"] == ids[:-1]
        await db.execute("UPDATE experiences SET status='hidden'")
        await db.commit()
        assert not (await scoped.restrict_verified(payload, memory=memory, request=request)).l2_experiences


@pytest.mark.asyncio
async def test_recall_reloads_current_note_before_manifest_and_blocks_withdrawn_originals(experience_memory):
    from dataclasses import replace

    import aiosqlite

    from magi.memory.experience_evidence import authorize_experiences
    from magi.memory.hybrid_retrieval.service_postprocessing import HybridRetrievalPostProcessingMixin
    from memory.test_durable_forgetting import _event

    memory = experience_memory
    await memory.l1.store(replace(_event("a"), metadata_json={"exclude_from_llm": True}))
    key = await _confirmed(memory, ["a"])
    request = RetrievalQuery(query="Kyoto", query_mode="experience_recall", user_id="u1", is_local_llm=True)
    payload = RetrievalPayload(l2_experiences=[{"experience_id": key, "magi_interpretation": "A fun holiday"}])
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await db.execute("UPDATE experiences SET magi_interpretation='A fun holiday',narrative_score=0.92")
        await db.execute("INSERT INTO experience_dependencies VALUES(?,'review','a')", (key,))
        await db.commit()
    payload.l2_experiences = await authorize_experiences(memory, payload, request)
    item = payload.l2_experiences[0]
    assert item["user_note"] == "This was a business trip" and "A fun holiday" not in str(item)
    assert not await authorize_experiences(memory, payload, replace(request, user_id="other"))
    assert not await authorize_experiences(memory, payload, replace(request, is_local_llm=False))
    host = SimpleNamespace(
        _memory=memory, _llm_provider_bridge=None, _manifest_selector=SimpleNamespace(select=AsyncMock()),
        _config=SimpleNamespace(manifest_selector_enabled=True),
    )
    await HybridRetrievalPostProcessingMixin._select_manifest_if_enabled(host, payload, request=request, host=host)
    host._manifest_selector.select.assert_not_awaited()
    assert payload.trace["manifest_selector"] == "skipped_recipient_privacy"
    await memory.l1.mark_deleted("a")
    assert not await authorize_experiences(memory, payload, request)


@pytest.mark.asyncio
async def test_rejected_or_corrected_generated_review_cannot_reappear(experience_memory):
    import aiosqlite

    from magi.memory.experience_evidence import authorize_experiences
    from memory.test_durable_forgetting import _event

    memory = experience_memory
    await memory.l1.store(_event("a"))
    key = await _confirmed(memory, ["a"], note="")
    request = RetrievalQuery(query="Kyoto", query_mode="experience_recall", user_id="u1", is_local_llm=True)
    payload = RetrievalPayload(l2_experiences=[{"experience_id": key}])
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await db.execute("UPDATE experiences SET magi_interpretation='Trip',narrative_score=0.92")
        await db.commit()
        assert (await authorize_experiences(memory, payload, request))[0]["magi_interpretation"] is None
        await db.execute("INSERT INTO experience_dependencies VALUES(?,'review','a')", (key,))
        await db.commit()
        payload.l2_experiences = await authorize_experiences(memory, payload, request)
        assert payload.l2_experiences[0]["magi_interpretation"] == "Trip"
        await db.execute("UPDATE experiences SET review_rejected=1,decision_revision=decision_revision+1")
        await db.commit()
        assert (await authorize_experiences(memory, payload, request))[0]["magi_interpretation"] is None
        await db.execute("""INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES('fix','request','u1','assertion','target','slot','finger','record_error','{}','new',1)""")
        await db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
            VALUES('fix','a','assertion',1)""")
        await db.commit()
        assert not await authorize_experiences(memory, payload, request)
