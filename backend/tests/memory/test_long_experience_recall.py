"""Long-lived experience retrieval must not depend on recency or the visible evidence page."""
from dataclasses import replace

import aiosqlite
import pytest

from magi.memory.experience_evidence import authorize_experiences
from magi.memory.hybrid_retrieval.grounding import L2GroundingPlan
from magi.memory.hybrid_retrieval.l2_subdomain_retrievers import retrieve_experiences
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from memory.test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def library(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        events = {
            "source": "Kyoto ceramics", "second": "Kyoto transport",
            "named": "Lunch at noon", "other": "Other activity", "restricted": "Private record",
        }
        for index, (key, content) in enumerate(events.items()):
            await memory.l1.store(replace(
                _event(key, timestamp=100 + index, content=content), source="browser",
                metadata_json={"local_only": key == "restricted"},
            ))
        items = [
            ("reverse", "First day", 100, ["source"]),
            ("title", "Kiyomizu ceremony", 102, ["named"]),
            ("both", "Kyoto", 101, ["second"]),
            ("mixed", "Kyoto", 104, ["source", "restricted"]),
            *[(f"new-{i}", f"New {i}", 1000 + i, ["other"]) for i in range(201)],
        ]
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.executemany(
                """INSERT INTO experiences(
                experience_id, status, owner_id, user_label, time_start, time_end, source_event_count, created_at, updated_at
                ) VALUES(?, 'active','u1', ?, ?, ?, ?, 1, 1)""",
                [(key, label, ts, ts, len(ids)) for key, label, ts, ids in items],
            )
            await db.executemany(
                """INSERT INTO experience_members(experience_id, member_type, member_id, occurred_at, added_at)
                    VALUES(?, 'event', ?, ?, 1)""",
                [(key, ref, ts) for key, _, ts, ids in items for ref in ids],
            )
            await db.commit()
        yield memory, HybridRetrievalService(memory, config=RetrievalConfig(
            intent_decider_llm_enabled=False, manifest_selector_enabled=False,
        ))
    finally:
        await memory.shutdown()


def _query(text):
    return RetrievalQuery(query=text, user_id="u1", query_mode="experience_recall", is_local_llm=False)


@pytest.mark.asyncio
async def test_old_title_without_l1_match_survives_recency_and_scope(library):
    memory, service = library
    result = await retrieve_experiences(L2GroundingPlan(content_query="ceremony"), memory.l2, owner="u1", limit=1)
    assert [row["experience_id"] for row in result] == ["title"]
    query = _query("Kiyomizu")
    for scope in (None, RetainedSourceScope(("browser",), lambda row: row["source"] == "browser")):
        with bind_retained_scope(scope):
            result = await service.query(query)
            assert not result.l1_events
            assert [item["experience_id"] for item in result.l2_experiences] == ["title"]
            assert not (await service.query(replace(query, time_range={"start": 500}))).l2_experiences
            assert not (await service.query(replace(query, source_filters=["music"]))).l2_experiences
    assert not (await service.query(replace(query, user_id="other"))).l2_experiences


@pytest.mark.asyncio
async def test_reverse_lookup_unions_with_existing_title_and_checks_every_member(library):
    memory, service = library
    query = _query("Kyoto")
    for mode in ("episode_recall", "experience_recall"):
        result = await service.query(replace(query, query_mode=mode))
        assert [item["experience_id"] for item in result.l2_experiences] == ["both", "reverse"]
    selected = await service.query(replace(query, limit=1))
    assert [item["experience_id"] for item in selected.l2_experiences] == ["both"]
    rows = await memory.l1.fetch_events(["source", "second"])
    payload = RetrievalPayload(l1_events=rows, l2_experiences=[{"experience_id": "both"}])
    local = replace(query, is_local_llm=True)
    found = await authorize_experiences(memory, payload, local)
    assert {item["experience_id"] for item in found} == {"both", "mixed", "reverse"}
    scoped = RetainedSourceScope(("permitted",), lambda row: row["event_id"] != "restricted")
    with bind_retained_scope(scoped):
        assert [item["experience_id"] for item in await authorize_experiences(memory, payload, local)] == [
            "both", "reverse",
        ]
        # A final recheck may only shrink the selector's surviving set.
        final = await authorize_experiences(memory, payload, local, expand=False)
        assert [item["experience_id"] for item in final] == ["both"]
        payload.l2_experiences = []
        assert not await authorize_experiences(memory, payload, local, expand=False)
