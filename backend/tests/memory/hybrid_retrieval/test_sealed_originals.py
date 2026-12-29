"""Exercise search and prompt authorization including changed seal snapshots."""

from dataclasses import replace

import pytest

from _shared.album import album as album
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
from magi.memory.hybrid_retrieval.seal_scope import exclude_sealed, verify_l2
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.personal_history import PersonalHistory
from magi.memory.recall_events import govern_summary_evidence, govern_recall_events
from magi.memory.seal_store import SealStore
from magi.memory.sealed_originals import snapshot
from magi.memory.source_read_governance import SourceReadGovernance
from memory.test_durable_forgetting import _event

REQUEST = RetrievalQuery(
    query="coffee",
    user_id=CANONICAL_LOCAL_USER,
    is_local_llm=True,
    include_conversation=True,
    query_mode="event_stream",
)


@pytest.fixture
def store(album):
    _, memory = album
    return SealStore(PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner"))


async def test_sealing_prevents_search_preview_exact_read_and_neighbor_expansion(album, store):
    _, memory = album
    await memory.l1.store(
        replace(
            _event(
                "reply",
                turn_id="turn-first",
                author_type="assistant",
                message_id="echo",
                content="coffee echoed",
            ),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    service = HybridRetrievalService(
        memory, config=RetrievalConfig(intent_decider_llm_enabled=False)
    )
    direct = replace(REQUEST, read_event_id="first")
    assert (await service.query(direct)).l1_events
    assert "first" in [row["event_id"] for row in (await service.query(REQUEST)).l1_events]
    key = await store.seal("first")
    for item in (
        await service.query(REQUEST),
        await service.query(direct),
        await service.preview(replace(REQUEST, query_mode=None)),
        await service.query(replace(REQUEST, read_event_id="reply")),
    ):
        assert "a cup of coffee" not in str(item)
        assert "coffee echoed" not in str(item)
    other = await service.query(replace(REQUEST, read_event_id="second"))
    assert [row["event_id"] for row in other.l1_events] == ["second"]
    assert "coffee echoed" not in str(other) and "a cup of coffee" not in str(other)
    await store.release(key)
    assert (await service.query(direct)).l1_events


async def test_seals_exclude_entire_summary_or_claim_and_preserve_unrelated_lineage(album, store):
    _, memory = album
    await store.seal("first")
    mixed = {"source_event_ids": ["first", "second"], "content": "blocked"}
    other = {"source_event_ids": ["second"], "content": "still eligible"}
    assert await govern_summary_evidence(
        memory, [mixed, other], REQUEST, USER_VISIBLE_L1_RETRIEVAL_SCOPES
    ) == [other]
    rows = await memory.l1.fetch_events(["first", "second"])
    safe = await govern_recall_events(memory, rows, REQUEST, time_range={}, historical=True)
    assert [r["event_id"] for r in safe] == ["second"]
    seals = await snapshot(memory)
    scope = exclude_sealed(seals, None)
    assert scope.verify_derivatives
    result = await verify_l2(
        scope,
        {
            "assertions": [mixed, other, {"evidence_events": ["first"]}, {"content": "unknown"}],
            "episodes": [dict(other, source_event_count=3)],
            "state_facts": [{"content": "unknown"}],
        },
        memory=memory,
        request=REQUEST,
    )
    assert (
        result["assertions"] == [other] and not result["episodes"] and "unknown" not in str(result)
    )
    narrower = exclude_sealed(
        seals, RetainedSourceScope(("selected",), lambda row: row["event_id"] == "first")
    )
    assert (
        not narrower.verify_derivatives
        and not narrower.restrict(RetrievalPayload(l1_events=rows)).l1_events
    )


async def test_concurrent_seal_invalidates_answer_and_live_source_read(album, store, monkeypatch):
    _, memory = album
    service = HybridRetrievalService(
        memory, config=RetrievalConfig(intent_decider_llm_enabled=False)
    )
    source = SourceReadGovernance(memory)
    boundary = await source.capture()

    async def racing(request):
        await store.seal("first")
        return RetrievalPayload(l1_events=[{"event_id": "first", "content": "stale"}])

    monkeypatch.setattr(service, "_query", racing)
    result = await service.query(REQUEST)
    assert not result.l1_events and result.trace["visibility_changed"]
    assert not await source.unchanged(boundary)
    boundary = await source.capture()
    assert not await source.visible(
        boundary,
        source_type="chat",
        source_item_id="message-first",
        occurred_at=1720000000,
        event_ids=["first"],
        historical=True,
    )
