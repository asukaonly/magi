"""Identity decisions must not follow names or stale type prefixes."""

from _shared.memory_events import projected_event
from types import SimpleNamespace

import pytest

from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.models import (
    L2BatchEvent,
    L2EntityResolution,
    L2Phase1Entity,
    L2Phase1FactClaim,
    L2Phase1Result,
)
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.entities.mention_evidence import PendingEntityResolution
from magi.memory.l2.storage.utils import normalize_store_entity_ref


@pytest.fixture
async def pipeline(tmp_path):
    return L2Pipeline(None, entity_catalog=L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False))


async def _resolve_apple(pipeline, *entities):
    return await pipeline.entities.resolve_phase1_entities(
        L2BatchEvent("same-event", "Apple"),
        L2Phase1Result(entities=list(entities)),
        evidence_event_ids=["same-event"],
    )


@pytest.mark.asyncio
async def test_missing_cached_identity_is_not_recreated_from_a_mention(pipeline):
    pipeline.state.remember_resolution(("same-event:0:apple", "organization"), "missing", 0.98)
    await _resolve_apple(pipeline, L2Phase1Entity(surface="Apple", entity_type="organization", confidence=0.98))
    assert await pipeline.state.entity_catalog.list_entities() == []
    assert await pipeline.state.entity_catalog.list_mentions() == []


@pytest.mark.asyncio
async def test_identity_is_opaque_and_current_type_is_catalog_owned(pipeline):
    catalog = pipeline.state.entity_catalog
    stored_id = await catalog.upsert_entity(
        entity_id="other:apple", canonical_name="Apple", entity_type="organization"
    )
    assert stored_id == "other:apple"
    assert normalize_store_entity_ref(stored_id, "organization") == stored_id
    assert await pipeline.values.entity_type_from_id(stored_id) == "organization"
    resolved = await _resolve_apple(
        pipeline,
        L2Phase1Entity(surface="Apple", entity_type="brand", resolved_id=stored_id, is_new=False),
        L2Phase1Entity(surface="Apple", entity_type="organization", resolved_id="invented:id", is_new=False),
    )
    assert [item.resolved_entity_id for item in resolved] == [stored_id, None]
    assert resolved[0].entity_type == "organization"
    mentions = await catalog.list_mentions()
    assert [row["entity_type"] for row in mentions if row["resolved_entity_id"] == stored_id] == ["organization"]
    assert len(await catalog.list_entities()) == 1


@pytest.mark.asyncio
async def test_candidate_recall_keeps_cross_type_homonyms(pipeline):
    catalog = pipeline.state.entity_catalog
    for kind in ("organization", "group", "brand"):
        await catalog.upsert_entity(
            entity_id=f"{kind}:apple", canonical_name="Apple", entity_type=kind
        )
    candidates = await catalog.find_resolution_candidates("Apple", entity_type="group")
    assert {row["entity_type"] for row in candidates} == {"organization", "group", "brand"}
    assert "apple" not in await pipeline.entity_evidence.build_catalog_name_index()


@pytest.mark.asyncio
async def test_concrete_match_is_applied_but_uncertainty_does_not_create(pipeline):
    await pipeline.state.entity_catalog.upsert_entity(
        entity_id="organization:apple", canonical_name="Apple", entity_type="organization"
    )
    candidate = PendingEntityResolution(
        entity=L2Phase1Entity(surface="Apple", entity_type="organization", confidence=0.95),
        mention_text="Apple",
        normalized_surface="Apple",
        entity_type="organization",
        mention_confidence=0.95,
        llm_mention_key="0",
    )
    await pipeline.entities._apply_phase1_llm_resolution(
        candidate,
        L2EntityResolution(decision="match", matched_entity_id="organization:apple", confidence=0.95),
        projection_leases=(),
    )
    assert candidate.resolved_entity_id == "organization:apple"
    candidate.resolved_entity_id = None
    await pipeline.entities._apply_phase1_llm_resolution(
        candidate, L2EntityResolution(), projection_leases=()
    )
    assert candidate.resolved_entity_id is None
    assert len(await pipeline.state.entity_catalog.list_entities(limit=None)) == 1


@pytest.mark.asyncio
async def test_software_name_does_not_reuse_company(pipeline):
    await pipeline.state.entity_catalog.upsert_entity(
        entity_id="organization:apple", canonical_name="Apple", entity_type="organization"
    )
    resolved, = await _resolve_apple(
        pipeline, L2Phase1Entity(surface="Apple", entity_type="software", confidence=0.95),
    )
    assert resolved.resolved_entity_id and resolved.resolved_entity_id != "organization:apple"
    assert len(await pipeline.state.entity_catalog.list_entities(limit=None)) == 2


@pytest.mark.asyncio
async def test_episode_hints_use_current_type_and_deduplicate(pipeline):
    catalog = pipeline.state.entity_catalog
    await catalog.upsert_entity(
        entity_id="other:city", canonical_name="Shanghai", entity_type="place"
    )
    await catalog.upsert_entity(
        entity_id="place:old-topic", canonical_name="Architecture", entity_type="topic"
    )
    assert await pipeline.entity_evidence.derive_place_and_topic_hints(
        ["other:city", "other:city", "place:old-topic"]
    ) == (["other:city"], ["place:old-topic"])
    assert await pipeline.entity_evidence.derive_place_and_topic_hints([]) == ([], [])


@pytest.mark.asyncio
async def test_two_new_homonyms_in_one_event_never_share_an_allocated_id(pipeline):
    mentions = await _resolve_apple(
        pipeline, *(L2Phase1Entity(surface="Apple", entity_type=kind, confidence=0.95)
                    for kind in ("food", "organization", "organization")),
    )
    assert len({item.resolved_entity_id for item in mentions if item.resolved_entity_id}) == 3
    assert {row["entity_type"] for row in await pipeline.state.entity_catalog.list_entities()} == {
        "food",
        "organization",
    }


@pytest.mark.asyncio
async def test_same_type_homonyms_have_separate_local_resolution_cache_entries(
    pipeline, monkeypatch
):
    from magi.events.events import EventTypes

    pipeline.state.entity_resolution_cache = {}
    for entity_id in ("organization:apple-tech", "organization:apple-records"):
        await pipeline.state.entity_catalog.upsert_entity(
            entity_id=entity_id, canonical_name="Apple", entity_type="organization"
        )
    batches = []

    async def resolve(*, items, **kwargs):
        batches.append([item.mention_key for item in items])
        return {
            str(i): L2EntityResolution(decision="match", matched_entity_id=entity_id, confidence=0.95)
            for i, entity_id in enumerate(("organization:apple-tech", "organization:apple-records"))
        }

    pipeline.state.llm_service = SimpleNamespace(resolve_entities_batch=resolve)
    event = projected_event(
        event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user', content='Apple and Apple',
        event_id='same-event',
    )

    def fresh_result():
        return L2Phase1Result(
            entities=[
                L2Phase1Entity(surface="Apple", entity_type="organization", confidence=0.95)
                for _ in range(2)
            ]
        )

    first = await pipeline.entities.resolve_phase1_entities(
        event, fresh_result(), evidence_event_ids=["same-event"]
    )
    second = await pipeline.entities.resolve_phase1_entities(
        event, fresh_result(), evidence_event_ids=["same-event"]
    )
    assert [item.resolved_entity_id for item in first] == [
        "organization:apple-tech",
        "organization:apple-records",
    ]
    assert [item.resolved_entity_id for item in second] == [
        item.resolved_entity_id for item in first
    ]
    assert batches == [["0", "1"]]


@pytest.mark.asyncio
async def test_multi_event_batch_passes_mention_event_context_to_llm_resolution(pipeline):
    await pipeline.state.entity_catalog.upsert_entity(
        entity_id="place:kanazawa", canonical_name="金泽", entity_type="place"
    )
    captured_contexts: list[str] = []

    async def resolve(*, items, **kwargs):
        captured_contexts.extend(item.mention.context_text for item in items)
        return {
            item.mention_key: L2EntityResolution(
                decision="match", matched_entity_id="place:kanazawa", confidence=0.95
            )
            for item in items
        }

    pipeline.state.llm_service = SimpleNamespace(resolve_entities_batch=resolve)
    early_event = L2BatchEvent("evt-early", "今天去金泽玩了一圈")
    late_event = L2BatchEvent("evt-late", "晚饭准备吃点清淡的")

    resolved = await pipeline.entities.resolve_phase1_entities(
        late_event,
        L2Phase1Result(
            entities=[L2Phase1Entity(surface="金泽", entity_type="place", confidence=0.95)]
        ),
        evidence_event_ids=[early_event.event_id, late_event.event_id],
        evidence_events=[early_event, late_event],
    )

    assert captured_contexts == ["今天去金泽玩了一圈"]
    assert [item.resolved_entity_id for item in resolved] == ["place:kanazawa"]


@pytest.mark.asyncio
async def test_unambiguous_new_entity_allocates_without_competing_candidates(pipeline):
    event = L2BatchEvent("evt-kenrokuen", "去了兼六园，挺好看的")
    resolved = await pipeline.entities.resolve_phase1_entities(
        event,
        L2Phase1Result(
            entities=[
                L2Phase1Entity(
                    surface="兼六园",
                    entity_type="place",
                    is_new=False,
                    confidence=0.95,
                )
            ]
        ),
        evidence_event_ids=[event.event_id],
        evidence_events=[event],
    )
    assert len(resolved) == 1
    assert resolved[0].resolved_entity_id is not None
    assert len(await pipeline.state.entity_catalog.list_entities(limit=None)) == 1


@pytest.mark.asyncio
async def test_claim_referenced_entity_uses_lower_allocation_floor_than_standalone(pipeline):
    event = L2BatchEvent("evt-hw", "我家里用的是 cx4121，顺便提到了一个随便说说的名词")
    resolved = await pipeline.entities.resolve_phase1_entities(
        event,
        L2Phase1Result(
            entities=[
                L2Phase1Entity(surface="cx4121", entity_type="hardware", confidence=0.72),
                L2Phase1Entity(surface="随便说说的名词", entity_type="concept", confidence=0.72),
            ],
            fact_claims=[
                L2Phase1FactClaim(
                    subject_ref="user:self",
                    predicate="OWNS",
                    object_ref="cx4121",
                    object_type="hardware",
                    evidence_text="我家里用的是 cx4121",
                    supporting_event_ids=[event.event_id],
                )
            ],
        ),
        evidence_event_ids=[event.event_id],
        evidence_events=[event],
    )
    by_surface = {item.mention_text: item.resolved_entity_id for item in resolved}
    assert by_surface["cx4121"] is not None
    assert by_surface["随便说说的名词"] is None
