"""Exercise bounded historical search and safe continuation through real archives."""

from dataclasses import replace
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.capability_tools import invoke_tool
from magi.memory.archives.progress import ArchiveCursorExpired, ArchiveScan
from magi.memory.archives.reader import ArchiveReader
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService

from .test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def world(tmp_path, monkeypatch):
    # Force a small fallback window to exercise actual continuation boundaries.
    monkeypatch.setattr("magi.memory.archives.reader._RECALL_MAX_FILES", 8)
    monkeypatch.setattr("magi.memory.archives.reader._RECALL_MAX_L1_ROWS", 1024)
    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        now = time.time()
        await store.l1.store(_event("template", content="An unrelated trip", timestamp=now))
        template = await store.l1.get_event("template")
        retrieval = HybridRetrievalService(
            store, config=RetrievalConfig(intent_decider_llm_enabled=False, query_expansion_enabled=False),
        )
        yield store, {**template, "timestamp": now - 105 * 86400}, retrieval
    finally:
        await store.shutdown()


def _query(**options):
    request = RetrievalQuery(query="ferry boarding", query_mode="exact_fact", user_id="u1", is_local_llm=True)
    return replace(request, **options)


async def _batches(store, template, count):
    for index in range(count):
        await store._archive_l1_event({
            **template, "event_id": f"archive-{index}",
            "content": "Night ferry boarding at Juniper Pier." if index == count - 1 else "A park walk.",
        }, archived_at=time.time() - index * 86400)


@pytest.mark.asyncio
@pytest.mark.parametrize("files", [1, 8, 9, 30])
async def test_multiple_windows_surface_the_105_day_original_without_claiming_an_early_miss(world, files):
    store, template, retrieval = world
    await _batches(store, template, files)
    cursor = None
    for page in range((files + 7) // 8):
        result = await retrieval.query(_query(archive_cursor=cursor))
        report = result.trace["archive_coverage"]
        assert report["total_candidate_files"] == files
        assert report["scanned_files"] == report["scanned_rows"] == min(8, files - 8 * page)
        assert report["oldest_scanned_ts"] > template["timestamp"]
        cursor = report["next_cursor"]
        if (page + 1) * 8 < files:
            assert cursor and report["budget_exhausted"] and report["status"] == "partial"
            assert not any(item.get("archived") for item in result.l1_events)
        else:
            assert cursor is None and not report["budget_exhausted"] and report["status"] == "complete"
            assert [item["event_id"] for item in result.l1_events if item.get("archived")] == [f"archive-{files - 1}"]
    when = template["timestamp"]
    dated = await retrieval.query(_query(time_range={"start": when - 60, "end": when + 60}))
    assert any(item["event_id"] == f"archive-{files - 1}" for item in dated.l1_events)
    original = await retrieval.query(_query(read_event_id=f"archive-{files - 1}"))
    assert "Juniper Pier" in original.l1_events[0]["content"]


@pytest.mark.asyncio
async def test_chat_tool_continues_beyond_first_archive_window_with_model_visible_token(world):
    from _shared.personal_retrieval import personal_port
    from magi.core.tool_capabilities import ToolCapabilities
    from magi.memory.hybrid_retrieval import build_query
    from magi.memory.tool_context_historical import compact_historical_recall
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool
    from magi.core.tool_context import ToolExecutionContext

    store, template, retrieval = world
    await _batches(store, template, 9)
    port = SimpleNamespace(build_query=build_query, query=retrieval.query, get_canonical_names=AsyncMock(return_value={}))
    context = ToolExecutionContext(
        agent_id="test", env_vars={"user_id": "u1"},
        capabilities=ToolCapabilities(memory_query=port, personal_retrieval=personal_port(port)),
    )
    tool = MemoryQueryTool()
    params = {"query": "ferry boarding", "query_mode": "exact_fact"}
    first = await invoke_tool(tool, params, context)
    assert first.success
    recall = first.data["recall"]
    token = recall["pagination"]["next_archive_cursor"]
    assert recall["answering_hints"]["must_not_claim_absence"]
    assert "next_cursor" not in recall["coverage"]["archive_coverage"]
    model_text = compact_historical_recall(recall, max_items=5, max_text_chars=500, max_encoded_chars=4096)
    assert token in model_text and "next_archive_cursor" in model_text
    second = await invoke_tool(tool, {**params, "archive_cursor": token}, context)
    assert second.success
    resumed = second.data["recall"]
    assert "next_archive_cursor" not in resumed["pagination"]
    assert resumed["coverage"]["archive_coverage"]["status"] == "complete"
    assert any(item.get("memory_ref") == "archive-8" for item in resumed["findings"])
    stale = await invoke_tool(tool, {**params, "query": "other", "archive_cursor": token}, context)
    assert stale.data["recall"]["coverage"]["archive_coverage"]["status"] == "stale"


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", [1024, 1025])
async def test_row_limit_resumes_inside_one_file_without_repeating_a_row(world, rows):
    store, template, retrieval = world
    await store._archive_l1_events([
        {**template, "event_id": f"row-{i}", "content": "ferry boarding" if i == 0 else "walk"}
        for i in range(rows)
    ], archived_at=time.time())
    first = await retrieval.query(_query())
    progress = first.trace["archive_coverage"]
    assert progress["scanned_rows"] == 1024
    if rows == 1024:
        assert not progress["budget_exhausted"] and not progress["next_cursor"]
        assert first.l1_events[0]["event_id"] == "row-0"
    else:
        assert progress["next_cursor"]
        second = await retrieval.query(_query(archive_cursor=progress["next_cursor"]))
        assert second.trace["archive_coverage"]["scanned_rows"] == 1
        assert second.trace["archive_coverage"]["status"] == "complete"
        assert second.l1_events[0]["event_id"] == "row-0"


@pytest.mark.asyncio
async def test_cursor_rechecks_query_principal_model_files_and_process(world):
    store, template, retrieval = world
    await _batches(store, template, 9)
    first = await retrieval.query(_query())
    cursor = first.trace["archive_coverage"]["next_cursor"]
    assert cursor
    for options in (
        {"query": "other"}, {"user_id": "other"}, {"session_id": "private"},
        {"include_conversation": True}, {"is_local_llm": False}, {"source_filters": ["other"]},
    ):
        stale = await retrieval.query(_query(archive_cursor=cursor, **options))
        assert stale.trace["archive_coverage"]["status"] == "stale"
        assert not any(item.get("archived") for item in stale.l1_events)

    restarted = ArchiveReader(archive_dir=store._archive_dir, memory_db_path=store.memory_db_path)
    with pytest.raises(ArchiveCursorExpired):
        await restarted.search(scan=ArchiveScan(b"", True, cursor))
    await store.forget_source_events(["archive-8"])
    revoked = await retrieval.query(_query(archive_cursor=cursor))
    assert revoked.trace["archive_coverage"]["status"] == "stale"
    assert not any(item.get("archived") for item in revoked.l1_events)


@pytest.mark.asyncio
async def test_newer_nonmatching_revision_masks_older_copy_across_pages(world, monkeypatch):
    from magi.memory.archives import reader

    store, template, retrieval = world
    monkeypatch.setattr(reader, "_RECALL_MAX_FILES", 1)
    await _batches(store, template, 2)
    await store._archive_l1_event({**template, "event_id": "archive-1", "content": "replacement"}, archived_at=time.time())
    first = await retrieval.query(_query())
    cursor = first.trace["archive_coverage"]["next_cursor"]
    assert cursor
    second = await retrieval.query(_query(archive_cursor=cursor))
    assert second.trace["archive_coverage"]["status"] == "complete"
    assert not any(item.get("archived") for item in second.l1_events)


@pytest.mark.asyncio
async def test_unreadable_or_failed_archive_is_visible_without_disclosing_paths(world, monkeypatch):
    store, template, retrieval = world
    await _batches(store, template, 1)
    path = next(store._archive_dir.glob("*.db"))
    path.write_bytes(b"not a database")
    broken = await retrieval.query(_query())
    report = broken.trace["archive_coverage"]
    assert report["status"] == "failed" and report["reason"] == "archive_read_failed"
    assert report["errors"] == 1 and report["next_cursor"] is None
    assert str(path) not in str(report)

    async def failed(**kwargs):
        raise OSError(f"cannot open private path {path}")

    monkeypatch.setattr(store.archives, "search", failed)
    failed_read = await retrieval.query(_query())
    assert failed_read.trace["archive_coverage"]["status"] == "failed"
    assert str(path) not in str(failed_read.trace)


@pytest.mark.asyncio
async def test_active_lookup_request_cannot_prevent_cold_lookup(world):
    store, template, retrieval = world
    await _batches(store, template, 1)
    await store.l1.store(_event("question", timestamp=time.time(), content="请查一下我记录里的 ferry boarding"))
    for query in ("ferry boarding", "ferry"):
        result = await retrieval.query(_query(query=query))
        assert result.trace["archive_coverage"]["status"] == "complete"
        assert {item["event_id"] for item in result.l1_events} == {"question", "archive-0"}


@pytest.mark.asyncio
async def test_page_continues_via_public_search_and_labels_questions(world, monkeypatch):
    from fastapi import FastAPI
    import httpx

    from magi.api.routers.memory import dependencies, memory_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    store, template, retrieval = world
    await _batches(store, template, 9)
    await store.l1.store(_event("question", timestamp=time.time(), content="请查一下我记录里的 ferry boarding"))
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: store)
    monkeypatch.setattr(dependencies, "_resolve_hybrid_retrieval_service", lambda: retrieval)
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        args = {"user_id": "u1", "query": "ferry boarding", "query_mode": "exact_fact"}
        client.headers["x-magi-client-id"] = "local-owner"
        url = "/api/memory/search"
        response = await client.post(url, json=args)
        assert response.status_code == 200
        candidate, = response.json()["l1_events"]
        assert candidate["event_id"] == "question"
        assert candidate["l1_retrieval_scope"] == "review_required"
        cursor = response.json()["trace"]["archive_coverage"]["next_cursor"]
        assert cursor
        second = await client.post(url, json={**args, "archive_cursor": cursor})
        assert second.status_code == 200
        assert {event["event_id"] for event in second.json()["l1_events"]} == {"archive-8", "question"}
        assert second.json()["trace"]["archive_coverage"]["status"] == "complete"
        dialogue = await client.post(url, json={**args, "include_conversation": True})
        assert any(
            event["event_id"] == "question" and event["l1_retrieval_scope"] == "review_required"
            for event in dialogue.json()["l1_events"]
        )
        for invalid in ({"include_conversation": "true"}, {"archive_cursor": "../private"}):
            assert (await client.post(url, json={**args, **invalid})).status_code == 422


@pytest.mark.asyncio
async def test_replaying_a_position_does_not_suppress_same_file_or_revive_older_revisions(world, monkeypatch):
    from magi.memory.archives import reader

    store, template, retrieval = world
    monkeypatch.setattr(reader, "_RECALL_MAX_L1_ROWS", 1)
    now = time.time()
    for index, key in enumerate(("replaced", "visible", "replaced")):
        await store._archive_l1_event(
            {**template, "event_id": key, "content": "gone" if index == 2 else "ferry boarding"},
            archived_at=now - 86400 if not index else now,
        )
    first = (await retrieval.query(_query())).trace["archive_coverage"]
    assert first["next_cursor"]
    for _ in range(2):
        middle = await retrieval.query(_query(archive_cursor=first["next_cursor"]))
        assert [e["event_id"] for e in middle.l1_events if e.get("archived")] == ["visible"]
        last = await retrieval.query(_query(archive_cursor=middle.trace["archive_coverage"]["next_cursor"]))
        assert not [e for e in last.l1_events if e.get("archived")]
        assert last.trace["archive_coverage"]["status"] == "complete"


@pytest.mark.asyncio
async def test_chat_keeps_a_verified_active_hit_if_the_archive_has_no_time_left(world):
    from _shared.personal_retrieval import personal_port

    store, template, retrieval = world
    await store.l1.store(replace(
        _event("recent", content="Night ferry boarding at the dock."), source="manual_entry",
    ))
    await _batches(store, template, 1)
    port = personal_port(SimpleNamespace(query=retrieval.query, get_canonical_names=AsyncMock(return_value={})))
    result = await port.retrieve(_query(fallback_deadline=0.), retrieval_policy="memory_only", source_scope={}, context=None)
    recall = result["recall"]
    assert [row["memory_ref"] for row in recall["findings"]] == ["recent"]
    report = recall["coverage"]["archive_coverage"]
    assert report["status"] == "partial" and report["budget_exhausted"]
    assert not recall["coverage"]["can_claim_total"]
    assert recall["answering_hints"]["must_not_claim_absence"]
    assert "next_archive_cursor" not in recall["pagination"]
    retry = await port.retrieve(_query(), retrieval_policy="memory_only", source_scope={}, context=None)
    assert {row["memory_ref"] for row in retry["recall"]["findings"]} == {"recent", "archive-0"}


@pytest.mark.asyncio
async def test_callers_checkpoint_can_resume_under_a_fresh_deadline(world, monkeypatch):
    from functools import partial

    from magi.memory.retrieval_budget import ReadMeter, RetrievalBudget

    store, template, retrieval = world
    await _batches(store, template, 2)
    # Force a checkpoint after the first batch without sleeping in the test.
    with monkeypatch.context() as scoped:
        scoped.setattr(
            "magi.memory.archives.reader.ReadMeter",
            partial(ReadMeter, budget=RetrievalBudget(checkpoint_seconds=120.)),
        )
        page = await retrieval.query(_query(fallback_deadline=time.monotonic() + 60))
    progress = page.trace["archive_coverage"]
    assert progress["next_cursor"] and progress["scanned_rows"] == 1
    later = await retrieval.query(_query(
        archive_cursor=progress["next_cursor"], fallback_deadline=time.monotonic() + 90,
    ))
    assert later.trace["archive_coverage"]["status"] == "complete"
    assert [row["event_id"] for row in later.l1_events if row.get("archived")] == ["archive-1"]
