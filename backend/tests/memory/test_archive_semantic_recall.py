"""Use real SQLite archives and local-only deterministic embeddings across both recall consumers."""
from dataclasses import replace
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_stores import build_memory_store
from _shared.personal_retrieval import personal_port
from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.history_discovery import discover
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.personal_history import PersonalHistory
from magi.memory.tool_context_historical import compact_historical_recall
from magi.memory.unified_store import MemoryStoreTuning
from .test_durable_forgetting import _event

pytestmark = pytest.mark.asyncio
_QUERY = "avian"
_ORIGINAL = "A journal about bluebirds"
_OLD = 1600000000


@pytest.fixture
async def local(tmp_path, monkeypatch):
    service = MemoryEmbeddingService(None)
    emitted = []

    def vector(text):
        return EmbeddingResult("local", 2, [1, 0] if text == _QUERY or "bluebirds" in text else [0, 1],
                               model_identity="test-native")

    def batch(texts):
        emitted.extend(texts)
        return [vector(text) for text in texts]

    async def profile(*, text_builder_version):
        return service.profile_from_result(vector("any"), text_builder_version=text_builder_version)

    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    monkeypatch.setattr(service, "get_active_profile", profile)
    monkeypatch.setattr(service, "_embed_text_local", AsyncMock(side_effect=lambda text, **kwargs: vector(text)))
    monkeypatch.setattr(service, "_embed_texts_local", AsyncMock(side_effect=batch))
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"), l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"), l2_batch_flush_interval_seconds=0, embedding_service=service,
        tuning=MemoryStoreTuning(enable_l1_vectors=True, enable_l2_vectors=False, enable_l3_vectors=False,
                                 enable_l4_vectors=False, enable_l3_llm_summary=False, async_embeddings=False),
    )
    await memory.initialize(start_workers=False)
    try:
        await memory.l1.store(replace(_event("seed", content="Routine", timestamp=time.time()), source="manual_entry"))
        template = await memory.l1.get_event("seed")
        assert template
        await memory.l1.event_repository.soft_delete_events(["seed"], deleted_at=time.time())
        emitted.clear()
        retrieval = HybridRetrievalService(memory, config=RetrievalConfig(
            intent_decider_llm_enabled=False, query_expansion_enabled=False, grounding_filter_enabled=False,
        ))
        yield memory, {**template, "event_id": "old", "content": _ORIGINAL, "timestamp": _OLD}, retrieval, emitted
    finally:
        await memory.shutdown()


def _request(**opts):
    return replace(RetrievalQuery(query=_QUERY, query_mode="exact_fact", user_id="u1", is_local_llm=True), **opts)


async def test_discovery_requires_explicit_archive_and_filters_foreign_and_removed_rows(local):
    memory, old, _, emitted = local
    await memory._archive_l1_events([old, {**old, "user_id": "other", "content": "Hidden", "event_id": "hidden"}],
                                    archived_at=time.time())
    history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    args = dict(query=_QUERY, start=_OLD - 1, end=_OLD + 1)
    assert not (await discover(history, **args))["candidates"]
    assert not emitted
    page = await discover(history, include_archived=True, **args)
    assert page["vectors"] == "available"
    assert [c["event"]["event_id"] for c in page["candidates"]] == ["old"]
    assert "possible" in page["candidates"][0]["reasons"]
    assert set(emitted) == {_ORIGINAL}
    emitted.clear()
    await memory.forget_source_events(["old"])
    assert not (await discover(history, include_archived=True, **args))["candidates"]
    assert not emitted


async def test_chat_returns_weak_archive_lead_with_reopenable_reference(local):
    memory, old, retrieval, emitted = local
    await memory._archive_l1_events(
        [old, {**old, "user_id": "other", "content": "Hidden", "event_id": "hidden"}], archived_at=time.time(),
    )
    port = personal_port(SimpleNamespace(query=retrieval.query, get_canonical_names=AsyncMock(return_value={})))
    data = await port.retrieve(_request(), retrieval_policy="memory_only", source_scope={}, context=None)
    recall = data["recall"]
    assert recall["findings"] and recall["findings"][0]["memory_ref"] == "old"
    assert recall["findings"][0]["evidence_semantics"] == "archive_lead"
    assert set(emitted) == {_ORIGINAL}
    assert recall["insufficient_evidence"] and not recall["answering_hints"]["prefer_direct_findings"]
    assert recall["freshness"] == {"requirement": "retained"} and "fact_guidance" not in recall["answering_hints"]
    assert "possible archive match" in compact_historical_recall(recall, max_items=10, max_text_chars=400)
    opened = await retrieval.query(_request(read_event_id="old"))
    assert opened.l1_events[0]["content"] == _ORIGINAL
    emitted.clear()
    await memory.forget_source_events(["old"])
    gone = await retrieval.query(_request())
    assert "old" not in {row["event_id"] for row in gone.l1_events}
    assert not emitted


async def test_lexical_results_past_semantic_budget_remain_reachable_with_bounded_inference(local, monkeypatch):
    memory, old, retrieval, emitted = local
    monkeypatch.setattr("magi.memory.archives.reader._LOCAL_WINDOW", 2)
    await memory._archive_l1_events(
        [{**old, "content": "avian note"}, *[{**old, "event_id": f"distractor-{i}", "content": "Routine"}
                                              for i in range(6)]], archived_at=time.time(),
    )
    result = await retrieval.query(_request())
    assert [r["event_id"] for r in result.l1_events if r.get("archived")] == ["old"]
    assert emitted == ["Routine", "Routine"]
    assert result.trace["archive_coverage"]["next_cursor"]
    assert result.trace["archive_coverage"]["status"] == "partial"


@pytest.mark.parametrize("dated", [True, False])
async def test_nonmatching_archive_window_resumes_within_file_and_checks_governance(local, monkeypatch, dated):
    memory, old, retrieval, emitted = local
    monkeypatch.setattr("magi.memory.archives.reader._LOCAL_WINDOW", 2)
    await memory._archive_l1_events(
        [old, *[{**old, "event_id": f"distractor-{i}", "content": "Routine"} for i in range(4)]],
        archived_at=time.time(),
    )
    query = _request(time_range={"start": _OLD - 1, "end": _OLD + 1} if dated else {})
    for _ in range(2):
        result = await retrieval.query(query)
        assert not any(event.get("archived") for event in result.l1_events)
        report = result.trace["archive_coverage"]
        assert report["status"] == "partial" and report["next_cursor"]
        query = replace(query, archive_cursor=report["next_cursor"])
    last = await retrieval.query(query)
    assert last.trace["archive_coverage"]["status"] == "complete"
    assert [row["event_id"] for row in last.l1_events if row.get("archived")] == ["old"]
    assert emitted.count("Routine") == 4 and emitted.count(_ORIGINAL) == 1
    await memory.forget_source_events(["old"])
    stale = await retrieval.query(query)
    assert stale.trace["archive_coverage"]["status"] == "stale"
    assert not any(event.get("archived") for event in stale.l1_events)


async def test_scope_and_time_filter_before_encoding_and_exact_miss_does_not_replay_day(local):
    memory, old, retrieval, emitted = local
    await memory._archive_l1_events([
        old, {**old, "event_id": "earlier", "timestamp": _OLD - 2},
        {**old, "event_id": "permitted", "content": "Routine"},
    ], archived_at=time.time())
    with bind_retained_scope(RetainedSourceScope(("notes",), lambda event: event["event_id"] != "old")):
        result = await retrieval.query(_request(time_range={"start": _OLD, "end": _OLD}))
    assert result.trace["archive_coverage"]["status"] == "complete"
    assert not result.l1_events and emitted == ["Routine"]


async def test_unavailable_local_encoder_does_not_claim_complete_or_replay_day(local, monkeypatch):
    memory, old, retrieval, _ = local
    await memory._archive_l1_events([old], archived_at=time.time())
    monkeypatch.setattr(memory.l1._embedding_service, "_embed_texts_local", AsyncMock(return_value=[None]))
    result = await retrieval.query(_request(time_range={"start": _OLD - 1, "end": _OLD + 1}))
    report = result.trace["archive_coverage"]
    assert not result.l1_events
    assert report["status"] == "partial" and report["reason"] == "archive_semantic_incomplete"
    assert report["errors"] == 0


async def test_changing_vector_space_invalidates_semantic_continuation(local, monkeypatch):
    memory, old, retrieval, emitted = local
    monkeypatch.setattr("magi.memory.archives.reader._LOCAL_WINDOW", 1)
    await memory._archive_l1_events([old, {**old, "event_id": "second", "content": "Routine"}],
                                    archived_at=time.time())
    first = await retrieval.query(_request())
    token = first.trace["archive_coverage"]["next_cursor"]
    assert token and emitted == ["Routine"]
    monkeypatch.setattr(memory.l1, "retained_vector_identity", AsyncMock(return_value=("changed", 2)))
    last = await retrieval.query(_request(archive_cursor=token))
    assert last.trace["archive_coverage"]["status"] == "stale" and emitted == ["Routine"]
    assert not last.l1_events


async def test_governance_change_during_encoding_cannot_release_candidates(local, monkeypatch):
    memory, old, retrieval, emitted = local
    await memory._archive_l1_events([old], archived_at=time.time())
    monkeypatch.setattr(memory.archives, "_operation_epoch", lambda: int(bool(emitted)))
    result = await retrieval.query(_request())
    assert emitted and not result.l1_events
    assert result.trace["archive_coverage"]["status"] == "failed"


async def test_dated_continuation_does_not_repeat_a_full_lexical_scan(local, monkeypatch):
    monkeypatch.setattr("magi.memory.archives.reader._LOCAL_WINDOW", 16)
    memory, old, retrieval, emitted = local
    await memory._archive_l1_events([
        {**old, "event_id": f"row-{index}", "content": f"Routine {index}"} for index in range(220)
    ], archived_at=time.time())
    request = _request(time_range={"start": _OLD - 1, "end": _OLD + 1})
    first = (await retrieval.query(request)).trace["archive_coverage"]
    assert first["scanned_rows"] == 220 and first["next_cursor"]
    second = (await retrieval.query(replace(request, archive_cursor=first["next_cursor"]))).trace["archive_coverage"]
    assert second["scanned_rows"] < 100 and second["next_cursor"]
    assert len(set(emitted)) == len(emitted) == 32


async def test_retirement_preserves_local_vectors_without_reencoding_and_forgetting_reclaims_them(local):
    import sqlite3
    from contextlib import closing

    memory, _, retrieval, emitted = local
    await memory.l1.store(replace(_event("bird", content=_ORIGINAL, timestamp=_OLD), source="manual_entry"))
    history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    before = await discover(history, query=_QUERY, include_archived=True)
    event = (await memory.l1.get_active_events(["bird"]))[0]
    assert event["embedding_chunk_count"] > 0 and before["vectors"] == "available"
    await memory._archive_l1_event(event, archived_at=time.time())
    await memory.l1.mark_deleted("bird")
    emitted.clear()
    after = await discover(history, query=_QUERY, include_archived=True)
    for page in (before, after):
        assert [(r["event"]["event_id"], r["reasons"]) for r in page["candidates"]] == [
            ("bird", ["semantic", "possible"])
        ]
    result = await retrieval.query(_request())
    assert [row["event_id"] for row in result.l1_events] == ["bird"]
    assert not emitted
    path = next(memory._archive_dir.glob("*.db"))
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT event_id FROM retained_vectors").fetchall() == [("bird",)]
    from magi.memory.portability.storage import _sanitize_archive_snapshot, _sqlite_online_backup
    snapshot = path.parent.parent / "snapshot.db"
    _sqlite_online_backup(path, snapshot)
    _sanitize_archive_snapshot(snapshot)
    with closing(sqlite3.connect(snapshot)) as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%retained_vectors'").fetchall()
        assert db.execute("SELECT event_id FROM archived_l1_events").fetchall() == [("bird",)]
    await memory.forget_source_events(["bird"])
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT event_id FROM retained_vectors").fetchall()
    assert not (await discover(history, query=_QUERY, include_archived=True))["candidates"]


async def test_replacement_cannot_reuse_previous_revision_vectors(local):
    memory, _, _, emitted = local
    await memory.l1.store(replace(_event("bird", content=_ORIGINAL, timestamp=_OLD), source="manual_entry"))
    event = await memory.l1.get_event("bird")
    stamp = time.time()
    await memory._archive_l1_event(event, archived_at=stamp)
    await memory.l1.mark_deleted("bird")
    await memory._archive_l1_event({**event, "content": "Routine"}, archived_at=stamp)
    emitted.clear()
    page = await discover(PersonalHistory(memory, user_id="u1", client_id="local-owner"),
                          query=_QUERY, include_archived=True)
    assert not page["candidates"] and emitted == ["Routine"]


async def test_indexed_older_neighbor_competes_with_active_and_archived_literal_matches(local, monkeypatch):
    memory, _, retrieval, emitted = local
    monkeypatch.setattr("magi.memory.archives.reader._LOCAL_WINDOW", 1)
    await memory.l1.store(replace(_event("active", content="avian migration", timestamp=time.time()), source="manual_entry"))
    for i, content in enumerate((_ORIGINAL, "Routine", "avian display")):
        key = f"retained-{i}"
        await memory.l1.store(replace(_event(key, content=content, timestamp=_OLD + i), source="manual_entry"))
        await memory._archive_l1_event(await memory.l1.get_event(key), archived_at=time.time() + i * 86400)
        await memory.l1.mark_deleted(key)
    emitted.clear()
    result = await retrieval.query(_request())
    assert {"active", "retained-0", "retained-2"}.issubset(row["event_id"] for row in result.l1_events)
    assert result.trace["archive_coverage"]["status"] == "complete"
    assert not emitted


async def test_a_full_literal_window_cannot_evict_every_independent_semantic_lead(local):
    memory, old, retrieval, emitted = local
    await memory._archive_l1_events([
        old,
        *[{**old, "event_id": f"hit-{i}", "content": f"avian display {i}", "timestamp": _OLD + i + 1}
          for i in range(30)],
    ], archived_at=time.time())
    payload = await retrieval.query(_request(limit=5))
    rows = [row for row in payload.l1_events if row.get("archived")]
    assert any(row["event_id"] == "old" and row["retrieval_source"] == "archive_lead" for row in rows)
    assert any(row["event_id"].startswith("hit-") for row in rows)
    assert len(rows) <= 5
    assert _ORIGINAL in emitted


async def test_same_history_keeps_lexical_and_semantic_results_across_placements(local):
    memory, _, retrieval, emitted = local
    history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for index in range(48):
        content = _ORIGINAL if index == 0 else f"Routine errand {index}"
        if index in {1, 24, 47}:
            content = f"avian exhibition {index}"
        await memory.l1.store(replace(
            _event(f"placement-{index}", content=content, timestamp=_OLD + index), source="manual_entry",
        ))
    emitted.clear()
    expected = {"placement-0", "placement-1", "placement-24", "placement-47"}

    port = personal_port(SimpleNamespace(query=retrieval.query, get_canonical_names=AsyncMock(return_value={})))

    async def snapshot(archived_count):
        page = await discover(history, query=_QUERY, include_archived=True, limit=10)
        assert (page["coverage"], page["vectors"]) == ("complete", "available")
        ranked = [(item["event"]["event_id"], item["reasons"]) for item in page["candidates"]]
        assert {key for key, _ in ranked} == expected
        for projection in (False, True):
            chat = await retrieval.query(_request(limit=4, for_finding_projection=projection))
            rows = {row["event_id"]: row for row in chat.l1_events}
            assert expected <= rows.keys()
            lead = rows["placement-0"]
            assert lead["retrieval_trace"]["vector_rank"] == 1
            if archived_count == 1:
                assert "vector_relevance" not in lead["retrieval_trace"]
            else:
                assert lead["retrieval_trace"]["vector_relevance"] == pytest.approx(1.)
            if archived_count:
                assert lead["retrieval_source"] == "archive_lead"
        data = await port.retrieve(_request(limit=4), retrieval_policy="memory_only", source_scope={}, context=None)
        findings = {row["memory_ref"]: row for row in data["recall"]["findings"]}
        assert set(findings) == expected
        if archived_count:
            assert findings["placement-0"]["evidence_semantics"] == "archive_lead"
        return ranked

    original = await snapshot(0)
    for offset, end in ((0, 1), (1, 24), (24, 48)):
        ids = [f"placement-{i}" for i in range(offset, end)]
        rows = await memory.l1.get_active_events(ids)
        assert len(rows) == len(ids)
        await memory._archive_l1_events(rows, archived_at=_OLD + (offset + 1) * 86400)
        await memory.l1.event_repository.soft_delete_events(ids, deleted_at=time.time())
        assert await snapshot(end) == original
    assert emitted == []


async def test_rebuild_repairs_only_missing_local_projections_after_portable_restore(local):
    import sqlite3
    from contextlib import closing
    from magi.memory.portability.storage import _sanitize_archive_snapshot

    memory, old, retrieval, emitted = local
    stamp = time.time()
    await memory._archive_l1_event(old, archived_at=stamp)
    path = next(memory._archive_dir.glob("*.db"))
    report = AsyncMock()
    assert await memory.l1.rebuild_embeddings(progress_callback=report) == 1
    report.assert_awaited_with(1)
    assert emitted == [_ORIGINAL]
    assert await memory.l1.rebuild_embeddings() == 1
    assert emitted == [_ORIGINAL]
    _sanitize_archive_snapshot(path)
    assert await memory.l1.rebuild_embeddings() == 1
    assert emitted == [_ORIGINAL, _ORIGINAL]
    emitted.clear()
    result = await retrieval.query(_request())
    assert [row["event_id"] for row in result.l1_events] == ["old"]
    assert not emitted
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT event_id FROM retained_vectors").fetchall() == [("old",)]
    await memory.forget_source_events(["old"])
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT event_id FROM retained_vectors").fetchall()
    assert await memory.l1.rebuild_embeddings() == 0
    assert not emitted


async def test_rebuild_skips_shadowed_withdrawn_and_audit_rows_before_encoding(local):
    memory, old, _, emitted = local
    stamp = time.time()
    await memory._archive_l1_events([
        old, {**old, "event_id": "audit", "l1_retrieval_scope": "audit_only"},
        {**old, "event_id": "withdrawn"}, {**old, "event_id": "shadowed"},
    ], archived_at=stamp - 86400)
    await memory._archive_l1_event({**old, "content": "newest"}, archived_at=stamp)
    await memory.l1.store(replace(_event("shadowed", content="active", timestamp=_OLD), source="manual_entry"))
    await memory.forget_source_events(["withdrawn"])
    await memory._archive_l1_event({**old, "event_id": "withdrawn"}, archived_at=stamp)
    emitted.clear()
    assert await memory.l1.rebuild_embeddings() == 2
    assert emitted == ["active", "newest"]


async def test_rebuild_does_not_publish_after_same_stamp_original_replacement(local, monkeypatch):
    memory, old, _, emitted = local
    stamp = time.time()
    await memory._archive_l1_event(old, archived_at=stamp)
    service = memory.l1._embedding_service
    original = service.embed_local_documents

    async def replace_during_encoding(texts):
        result = await original(texts)
        await memory._archive_l1_event({**old, "content": "replacement"}, archived_at=stamp)
        return result

    monkeypatch.setattr(service, "embed_local_documents", replace_during_encoding)
    with pytest.raises(RuntimeError, match="Retained original changed"):
        await memory.l1.rebuild_embeddings()
    monkeypatch.setattr(service, "embed_local_documents", original)
    assert await memory.l1.rebuild_embeddings() == 1
    assert emitted == [_ORIGINAL, "replacement"]


async def test_rebuild_refuses_remote_incomplete_or_stale_local_encodings(local, monkeypatch):
    memory, old, _, emitted = local
    await memory._archive_l1_event(old, archived_at=time.time())
    service = memory.l1._embedding_service
    remote = AsyncMock()
    monkeypatch.setattr(service, "_embed_texts_remote", remote)
    with monkeypatch.context() as patch:
        patch.setattr(service, "get_active_profile", AsyncMock(return_value=None))
        assert await memory.l1.rebuild_embeddings() == 0
        assert not emitted
    with monkeypatch.context() as patch:
        patch.setattr(service, "embed_local_documents", AsyncMock(return_value=[]))
        with pytest.raises(RuntimeError, match="Incomplete retained vector"):
            await memory.l1.rebuild_embeddings()
    with monkeypatch.context() as patch:
        patch.setattr(
            "magi.memory.l1.embeddings.archive_rebuild.get_embedding_execution_generation",
            iter([0, 1]).__next__,
        )
        with pytest.raises(RuntimeError, match="Retained vector profile changed"):
            await memory.l1.rebuild_embeddings()
    assert await memory.l1.rebuild_embeddings() == 1
    assert emitted == [_ORIGINAL, _ORIGINAL]
    remote.assert_not_awaited()


async def test_rebuild_resumes_after_cancellation_without_reencoding_completed_pages(local):
    import asyncio

    memory, old, _, emitted = local
    await memory._archive_l1_events([
        {**old, "event_id": str(i), "content": f"record {i}"} for i in range(35)
    ], archived_at=time.time())

    async def stop(processed):
        assert processed == 32
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await memory.l1.rebuild_embeddings(progress_callback=stop)
    assert len(emitted) == 32
    assert await memory.l1.rebuild_embeddings() == 35
    assert len(emitted) == len(set(emitted)) == 35
