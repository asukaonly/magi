"""Scoped aggregate reads through negotiated and base event sessions."""

from dataclasses import replace
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.archives import reader
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.recall_shape import FacetFilter, RecallShape
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.l1.ports import FACET_PAGE_SIZE
from magi.memory.l1.storage import source_facets
from magi.memory.structured_recall import facets
from magi_plugin_sdk.storage import StorageOpen
from memory.l1.test_provider_search import ObservedProvider
from memory.test_durable_forgetting import _build_memory
from memory.structured_recall.test_retained_facets import _source_event


@pytest.fixture
async def owner(tmp_path):
    memory = _build_memory(tmp_path)
    provider = ObservedProvider(SimpleNamespace(l1_memory_db_path=tmp_path / "l1.db"))
    opened = await provider.open(StorageOpen(domain="memory_events", center_id="home", mode="runtime"))
    memory.l1.event_repository = EventRepositoryProxy(provider, opened)
    try:
        await memory.initialize(start_workers=False)
        yield memory, provider, opened
    finally:
        await memory.shutdown()
        await provider.shutdown()


async def _insert(memory, key, count, *, connection="selected", private=False):
    event = _source_event(key, 1, count, private=private)
    metadata = {**event.metadata_json, "source_connection_id": connection}
    await memory.l1.store(replace(event, timestamp=100, metadata_json=metadata))


async def _recall(memory, **kwargs):
    request = RetrievalQuery(
        query="Visits to example.com", user_id="u1", source_filters=["custom_reader"],
        is_local_llm=False, limit=100, **kwargs,
    )
    scope = RetainedSourceScope(
        ("selected",), lambda row: row["metadata_json"].get("source_connection_id") == "selected",
    )
    with bind_retained_scope(scope):
        return await HybridRetrievalService(memory)._apply_structured_recall(
            request=request, payload=RetrievalPayload(),
            recall_shape=RecallShape(domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com")),
        )


@pytest.mark.asyncio
async def test_unrelated_accounts_do_not_hide_tied_active_or_retained_matches(owner, monkeypatch):
    memory, provider, opened = owner
    await _insert(memory, "a0", 1, connection="unrelated")
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.executescript("""
            WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<5000)
            INSERT INTO fact_events(event_id, timestamp, created_at, event_type, source, user_id,
                memory_domain, content, author_type, content_type, l1_retrieval_scope, metadata_json)
            SELECT printf('a%05d', n), timestamp, created_at, event_type, source, user_id,
                memory_domain, content, author_type, content_type, l1_retrieval_scope, metadata_json
            FROM seq, fact_events WHERE event_id='a0';
            INSERT INTO l1_source_facets(event_id, source, facet_name, normalized_text_value)
            SELECT e.event_id, e.source, f.facet_name, f.normalized_text_value
            FROM fact_events e CROSS JOIN l1_source_facets f
            WHERE e.event_id!='a0' AND f.event_id='a0' AND f.facet_name='browser.domain';
        """)
    await _insert(memory, "b-private", 80, private=True)
    await _insert(memory, "c-corrected", 40)
    await _insert(memory, "z-active", 3)
    monkeypatch.setattr(memory.l2, "active_correction_evidence_event_ids",
                        AsyncMock(side_effect=lambda ids: set(ids) & {"c-corrected"}))
    template = await memory.l1.get_event("z-active")
    await memory._archive_l1_event({**template, "event_id": "archived", "timestamp": 90}, archived_at=200)
    provider.calls.clear()
    payload = await _recall(memory)
    result, = payload.structured_results
    assert result["coverage"]["can_claim_total"]
    assert [(row["event_id"], row["metric_value"]) for row in result["items"]] == [
        ("archived", 3), ("z-active", 3),
    ]
    assert result["summary"]["metric_total"] == 6
    assert payload.trace["structured_recall_correction_governance_dropped_count"] == 1
    calls = [call for call in provider.calls if call.operation == "scan_source_facets"]
    assert len(calls) == 20
    assert not calls[0].arguments["query"]["after"] and calls[-1].arguments["query"]["after"]

    # The base contract can certify an exhausted page, never a truncated prefix.
    memory.l1.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    provider.calls.clear()
    fallback = await _recall(memory)
    partial, = fallback.structured_results
    assert [row["event_id"] for row in partial["items"]] == ["archived"]
    assert partial["coverage"]["reason"] == "facet_window_limit"
    assert not partial["coverage"]["can_claim_total"] and partial["summary"]["metric_total"] is None
    base, = [call for call in provider.calls if call.operation == "find_events_by_source_facets"]
    assert base.arguments["limit"] == FACET_PAGE_SIZE + 1


@pytest.mark.asyncio
async def test_explicit_dates_ignore_unrelated_archive_headers(owner, monkeypatch):
    memory, _, _ = owner
    await _insert(memory, "current", 2)
    template = await memory.l1.get_event("current")
    for key, ts in (("match", 60), ("newer", 120)):
        await memory._archive_l1_event({**template, "event_id": key, "timestamp": ts}, archived_at=200)
    monkeypatch.setattr(reader, "_RECALL_MAX_L1_ROWS", 1)
    exact = await _recall(memory, time_range={"start": 60, "end": 60})
    result, = exact.structured_results
    assert result["summary"]["metric_total"] == 2
    assert [item["event_id"] for item in result["items"]] == ["match"]
    assert exact.trace["structured_archive_coverage"]["status"] == "complete"
    unbounded = await _recall(memory)
    assert not unbounded.structured_results[0]["coverage"]["can_claim_total"]
    assert unbounded.trace["structured_archive_coverage"]["budget_exhausted"]


@pytest.mark.asyncio
async def test_page_and_aggregate_byte_limits_never_publish_a_truncated_total(owner, monkeypatch):
    memory, provider, _ = owner
    for key in ("a", "b", "c"):
        await _insert(memory, key, 2)
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        size, = db.execute("""
            SELECT MAX(length(CAST(content AS BLOB))+length(CAST(metadata_json AS BLOB))) FROM fact_events
        """).fetchone()
    monkeypatch.setattr(source_facets, "DEFAULT_BUDGET", replace(source_facets.DEFAULT_BUDGET, max_batch_bytes=size))
    provider.calls.clear()
    assert (await _recall(memory)).structured_results[0]["summary"]["metric_total"] == 6
    assert sum(call.operation == "scan_source_facets" for call in provider.calls) == 3
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("UPDATE fact_events SET content = content || 'oversized payload' WHERE event_id='b'")
    partial, = (await _recall(memory)).structured_results
    assert [row["event_id"] for row in partial["items"]] == ["a", "c"]
    assert partial["coverage"]["reason"] == "facet_record_oversized"
    assert partial["summary"]["metric_total"] is None
    monkeypatch.setattr(facets, "DEFAULT_BUDGET", replace(facets.DEFAULT_BUDGET, max_batch_bytes=1))
    empty = await _recall(memory)
    assert not empty.structured_results
    assert empty.trace["structured_recall_incomplete"] == "facet_window_limit"


@pytest.mark.asyncio
async def test_advances_through_aliases_and_facet_names_without_counting_twice(owner, monkeypatch):
    memory, provider, _ = owner
    for key in ("a", "b", "c", "d"):
        await _insert(memory, key, 2)
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("DELETE FROM l1_source_facets WHERE facet_name='browser.domain'")
        db.executemany("""
            INSERT INTO l1_source_facets(event_id, source, facet_name, normalized_text_value)
            VALUES(?, 'custom_reader', ?, ?)
        """, (
            ("a", "first", "a"), ("b", "first", "a"), ("a", "first", "b"),
            ("c", "first", "b"), ("d", "second", "a"),
        ))
    monkeypatch.setattr(source_facets, "FACET_PAGE_SIZE", 1)
    provider.calls.clear()
    events, reason = await facets.read_facets(
        memory.l1, request=RetrievalQuery(query="query", user_id="u1", is_local_llm=True),
        names=["second", "first"], aliases={"b", "a"}, event_id_blocklist=None, archives=None, trace={},
    )
    assert not reason
    assert [event["event_id"] for event in events] == ["a", "b", "c", "d"]
    assert sum(call.operation == "scan_source_facets" for call in provider.calls) == 5
