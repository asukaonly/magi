"""Proof of owner-history projection parity at the actual storage boundary."""
from __future__ import annotations

from dataclasses import replace
import sqlite3
from types import SimpleNamespace

import pytest

from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory import history_scan
from magi.memory.history_discovery import discover
from magi.memory.history_scan import HistoryScan
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.storage import event_history
from magi.memory.personal_history import PersonalHistory
from magi_plugin_sdk.storage import StorageOpen
from memory.test_durable_forgetting import _build_memory
from .test_provider_search import ObservedProvider, _event


@pytest.fixture
async def owner(tmp_path):
    memory = _build_memory(tmp_path)
    provider = ObservedProvider(SimpleNamespace(l1_memory_db_path=tmp_path / "l1.db"))
    opened = await provider.open(StorageOpen(domain="memory_events", center_id="home", mode="runtime"))
    memory.l1.event_repository = EventRepositoryProxy(provider, opened)
    try:
        await memory.initialize(start_workers=False)
        yield PersonalHistory(memory, user_id="me", client_id="paired"), provider, opened
    finally:
        await memory.shutdown()
        await provider.shutdown()


async def _scan(history, **options):
    query = EventHistoryQuery("me", watermark=0, start=10, end=11, **options)
    scan = HistoryScan(history, query, False, None)
    await scan.pin()
    return scan


async def test_projection_preserves_nullable_fields_and_joined_chunk_counts(owner):
    history, provider, _ = owner
    store = history.memory.l1
    await store.store(_event("without", "A plain note", metadata_json=None))
    await store.store(_event("with", "秋の京都", importance_score=0.85, metadata_json={"title": "嵐山"}))
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("DELETE FROM l1_event_embedding_state WHERE event_id IN ('with', 'without')")
        db.execute("""INSERT INTO l1_event_embedding_state(event_id, embedding_chunk_count, updated_at)
                      VALUES('with', 3, 10)""")
        db.execute("UPDATE fact_events SET metadata_json=NULL WHERE event_id='without'")

    scan = await _scan(history)
    projected = {row["event_id"]: row async for page in scan._active() for row in page}
    assert projected["without"]["embedding_chunk_count"] == 0
    assert projected["without"]["metadata_json"] is None
    assert projected["with"]["embedding_chunk_count"] == 3
    assert projected["with"]["metadata_json"]["title"] == "嵐山"
    for original in await store.query_event_history(scan.scope):
        row = projected[original["event_id"]]
        assert row == {key: original[key] for key in row}


async def test_discovery_rechecks_full_metadata_owner_range_and_corrections_before_release(owner):
    history, provider, opened = owner
    store = history.memory.l1
    event = _event(
        "target", "Kyoto train schedule", source_item_id="item", idempotency_key="v1",
        turn_id="turn", metadata_json={
            "source_connection_id": "phone", "activity_snapshot": {"title": "Kyoto Express train"},
            "projection": {"recall": {"kind": "object", "key": "train"}},
        },
    )
    await store.store(event)
    await store.store(_event("anchor", "Kyoto train route"))
    await store.store(_event("other", "Kyoto", user_id="other"))
    await store.store(_event("end", "Kyoto", timestamp=11))
    await store.store(_event("private", "Kyoto", metadata_json={
        "source_connection_id": "phone", "activity_snapshot": {"privacy_labels": ["local_only"]},
    }))
    await store.store(_event("misattributed", "Kyoto", metadata_json={
        "source_connection_id": "phone", "memory_owner_user_id": "other",
    }))
    await store.store(_event("other-connection", "Kyoto", metadata_json={"source_connection_id": "laptop"}))
    await store.store(_event("corrected", "Kyoto train schedule"))
    with sqlite3.connect(history.memory.memory_db_path) as db:
        db.execute("""INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES('fix','request','me','assertion','target','slot','finger','record_error','{}','replacement',1)""")
        db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
            VALUES('fix','corrected','assertion',1)""")

    scan = await _scan(history, source_connection_id="phone")
    rows = [row async for page in scan.batches() for row in page]
    assert [row["event_id"] for row in rows] == ["target", "anchor"]
    full = {row["event_id"]: row for row in await store.query_event_history(scan.scope)}
    for row in rows:
        original = full[row["event_id"]]
        for key, value in row.items():
            if key not in {"correction_status", "correction_event_id"}:
                assert value == original[key]
    assert rows[0]["metadata_json"]["projection"] == event.metadata_json["projection"]
    assert rows[0]["idempotency_key"] == "v1" and rows[0]["turn_id"] == "turn"

    for options in ({"query": "Kyoto"}, {"anchor_event_id": "anchor"}):
        kwargs = dict(start=10, end=11, source_connection_id="phone", **options)
        store.event_repository = EventRepositoryProxy(provider, opened)
        provider.calls.clear()
        actual = await discover(history, **kwargs)
        operations = [call.operation for call in provider.calls]
        assert "scan_event_history" in operations and "query_event_history" not in operations
        assert actual["coverage"] == "complete"
        expected = {"target"} if "anchor_event_id" in options else {"target", "anchor"}
        assert {item["event"]["event_id"] for item in actual["candidates"]} == expected
        store.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
        assert await discover(history, **kwargs) == actual


async def test_discovery_keyset_covers_equal_timestamps_and_excludes_late_writes(owner):
    history, provider, _ = owner
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        db.execute("""
            WITH RECURSIVE ids(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM ids WHERE i < 2003)
            INSERT INTO fact_events(
                event_id, timestamp, created_at, event_type, source, user_id, memory_domain,
                content, author_type, content_type, l1_retrieval_scope
            )
            SELECT printf('e%04d', i), 10, 1, 'note', 'journal', 'me', 1, 'text', 1, 1, 2 FROM ids
        """)
    scan = await _scan(history)
    await history.memory.l1.store(_event("e0002a"))
    provider.calls.clear()
    pages = [rows async for rows in scan._active()]
    assert [len(rows) for rows in pages] == [1000, 1000, 3]
    assert [row["event_id"] for rows in pages for row in rows] == [f"e{i:04d}" for i in range(2003, 0, -1)]
    assert [call.operation for call in provider.calls] == ["scan_event_history"] * 3
    await scan.verify()


async def test_batch_and_provider_byte_limits_advance_without_dropping_oversized_records(owner, monkeypatch):
    history, provider, _ = owner
    for key in ("a", "b", "c", "d"):
        await history.memory.l1.store(_event(key, "星" * 100 if key == "b" else "small"))
    scan = await _scan(history)
    with sqlite3.connect(provider.paths.l1_memory_db_path) as db:
        ceiling = db.execute("""
            SELECT SUM(length(CAST(content AS BLOB)) + length(CAST(metadata_json AS BLOB)))
            FROM fact_events WHERE event_id IN ('c','d')
        """).fetchone()[0]
    monkeypatch.setattr(event_history, "_HISTORY_TEXT_BYTES", ceiling)
    pages = [rows async for rows in scan._active()]
    assert [len(rows) for rows in pages] == [2, 1, 1]
    assert pages[1][0]["content"] == "星" * 100
    monkeypatch.setattr(history_scan, "DEFAULT_BUDGET", replace(history_scan.DEFAULT_BUDGET, max_batch_bytes=50))
    batches = [rows async for rows in scan.batches()]
    assert [len(rows) for rows in batches] == [1, 1, 1, 1]
    assert [rows[0]["event_id"] for rows in batches] == ["d", "c", "b", "a"]
    assert not scan.partial

    provider.calls.clear()
    with bind_retained_scope(RetainedSourceScope(("author",), lambda row: row["author_type"] == "user")):
        assert len([row async for page in scan.batches() for row in page]) == 4
    assert [call.operation for call in provider.calls] == ["query_event_history"]


async def test_sqlite_literal_history_matches_retained_unicode_substrings_across_fields(owner):
    history, _, _ = owner
    store = history.memory.l1
    await store.store(_event("body", "Uferschloss Straße"))
    await store.store(_event("title", "guide", metadata_json={"activity_snapshot": {"title": "Straße"}}))
    await store.store(_event("fallback", "guide", metadata_json={
        "activity_snapshot": {"title": ""}, "title": "Straße",
    }))
    await store.store(_event("after", "Straße", timestamp=11))
    await store.store(_event("other", "Strasse", user_id="other"))
    ids = ["title", "fallback", "body"]

    async def literals():
        for word in ("straße", "STRASSE", "STRASS", "raß"):
            page = await history.find(query=word, start=10, end=11, include_archived=True)
            assert page["coverage"] == "complete"
            assert [row["event_id"] for row in page["events"]] == ids

    await literals()
    scan = await _scan(history, text="STRASS")
    assert [row["event_id"] async for page in scan.batches() for row in page] == ids
    assert {key for key, _ in await store.bm25_search("guide", scope=scan.scope)} == {"title", "fallback"}
    await history.memory._archive_l1_events([await store.get_event(key) for key in ids], archived_at=1700000000)
    for key in ids:
        await store.mark_deleted(key)
    await literals()


async def test_service_reports_base_lexical_gap_without_leaking_into_next_request(owner):
    from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService

    history, provider, opened = owner
    store = history.memory.l1
    await store.store(_event("visible", "persimmon"))
    await store.store(_event("other", "persimmon in autumn"))
    store.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    service = HybridRetrievalService(history.memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    request = RetrievalQuery(
        query="persimmon autumn", query_mode="event_stream", user_id="me",
        include_conversation=True, is_local_llm=True,
    )
    with bind_retained_scope(RetainedSourceScope(("visible",), lambda row: row["event_id"] == "visible")):
        partial = await service.query(request)
        assert partial.trace["l1_lexical_coverage"] == {
            "status": "partial", "reasons": ["lexical_phase_unavailable"],
        }
        assert not partial.l1_events

        store.event_repository = EventRepositoryProxy(provider, opened)
        complete = await service.query(request)
        assert "l1_lexical_coverage" not in complete.trace
        assert [row["event_id"] for row in complete.l1_events] == ["visible"]
