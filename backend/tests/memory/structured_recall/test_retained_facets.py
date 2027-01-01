"""Structured aggregates include retained observations only after governance."""

from __future__ import annotations

import time

import pytest

from magi.memory.archives.progress import ArchiveScan
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.asyncio
async def test_aggregate_observer_sees_authorized_active_shadow_free_matches_only(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        now = time.time()
        await store.l1.store(_event("active", content="A page", timestamp=now))
        template = await store.l1.get_event("active")
        for key in ("active", "excluded", "first", "second"):
            await store._archive_l1_event(
                {**template, "event_id": key, "timestamp": now - 100 * 86400},
                archived_at=now,
            )
        seen = []
        result = await store.archives.search(
            layer="l1", limit=1,
            accept_l1=lambda row: row["event_id"] != "excluded",
            scan=ArchiveScan(
                scope=b"facet-test", bounded=True, active_states=store.l1.get_raw_event_active_states,
                observe_l1=lambda record: seen.append(record.record_id),
            ),
        )
        assert sorted(seen) == ["first", "second"]
        assert not result.partial and len(result.items) == 1 and result.total == 2
    finally:
        await store.shutdown()


def _source_event(key, days, count, *, source="custom_reader", owner="u1", private=False):

    from magi.awareness.source_projection import build_source_projection
    from magi.events.domain_payloads import SourceEventEmitted, TaskContext
    from magi.memory.source_event_projection import build_source_memory_event
    from magi_plugin_sdk.sources import ActivityFacet, SourceActivity, SourceNarration, SourceOutput, SourceRecall

    ts = time.time() - days * 86400
    output = SourceOutput(
        source_type=source, source_item_id=key, occurred_at=ts, captured_at=ts,
        activity=SourceActivity(
            source=ActivityFacet(code=source, i18n_key="source", fallback="Reader"),
            action=ActivityFacet(code="read", i18n_key="action", fallback="Read"),
        ),
        narration=SourceNarration(title="Document", body=f"Page {key}"),
        domain_payload={"source_facets": [
            {"name": "browser.domain", "text": "example.com"},
            {"name": "browser.visit_count", "numeric": count},
        ], "exclude_from_llm": private},
        recall=SourceRecall(detail_fields=("domain",)), provenance={"domain": "example.com"},
    )
    projection = build_source_projection(
        output, plugin_id="reader", source_id=source, source_label="Reader", action_label="Read",
    )
    return build_source_memory_event(SourceEventEmitted(
        source_name=source, source_id=source, output_dict=output.to_dict(), payload={},
        context=TaskContext(session_id=None, turn_id=None, task_id=None, user_id=owner),
        projection_dict=projection.to_dict(), owner_user_id=owner, idempotency_key=key,
        memory_event_type="SOURCE_EVENT",
    ), event_id=key)


_QUERY = "How many browser visits to example.com in the last 180 days?"


def _chat(payload):
    from dataclasses import asdict

    from magi.memory.hybrid_retrieval.models import RetrievalQuery
    from magi.memory.retrieval_projection import project_historical_recall
    from magi.memory.tool_context_historical import compact_historical_recall

    projected = project_historical_recall(
        payload=payload,
        request=RetrievalQuery(query=_QUERY, query_mode="cross_session"),
    )
    return compact_historical_recall(asdict(projected), max_items=6, max_text_chars=500)


@pytest.mark.asyncio
async def test_retained_source_fields_reach_chat_after_cleanup(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalQuery
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.l3.models import L3Candidate

    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        events = (
            _source_event("old", 100, 3),
            _source_event("recent", 1, 2),
            _source_event("other_user", 100, 7, owner="other"),
            _source_event("different_source", 100, 11, source="another_reader"),
            _source_event("private", 100, 13, private=True),
            _source_event("outside", 222, 17),
        )
        for event in events:
            await store.l1.store(event)
        await store.l3.upsert_candidate(candidate=L3Candidate(
            summary_type="temporal", summary_category="day", content="Reading",
            source_event_ids=[event.event_id for event in events],
        ))
        assert (await store.cleanup_l1_data())["archived_events"] == 5
        assert await store.l1.get_active_event("old") is None
        import json
        from types import SimpleNamespace

        async def interpret(**kwargs):
            assert kwargs["event_context"]["request_kind"] == "memory:hybrid_retrieval_intent"
            return json.dumps({
                "query_mode": "event_stream", "content_query": "example.com",
                "recall_shape": {"operation": "count", "domain_hint": "browser",
                                 "filter": {"by": "domain", "value": "example.com"}},
                "query_temporal": {"kind": "rolling_window", "raw_expression": "last 180 days", "unit": "day", "count": 180},
            })

        service = HybridRetrievalService(
            store, config=RetrievalConfig(query_expansion_enabled=False, grounding_filter_enabled=False),
            llm_provider_bridge=SimpleNamespace(chat=interpret),
        )

        async def recall(local=False):
            return await service.query(RetrievalQuery(
                query=_QUERY, user_id="u1", source_filters=["custom_reader"], is_local_llm=local,
            ))

        payload = await recall()
        assert payload.trace["structured_archive_coverage"]["status"] == "complete"
        result, = payload.structured_results
        assert result["summary"]["metric_total"] == 5
        assert [(row["event_id"], row.get("archived", False)) for row in result["items"]] == [
            ("old", True), ("recent", False),
        ]
        assert "Total visits: 5" in _chat(payload)
        assert (await recall(True)).structured_results[0]["summary"]["metric_total"] == 18

        with monkeypatch.context() as patch:
            patch.setattr(store.l2, "active_correction_evidence_event_ids",
                          AsyncMock(side_effect=lambda ids: {"old"} & set(ids)))
            assert (await recall()).structured_results[0]["summary"]["metric_total"] == 2
        await store.forget_source_event("old")
        assert (await recall()).structured_results[0]["summary"]["metric_total"] == 2
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["complete", "limited", "failed", "timeout"])
async def test_retained_list_obeys_scan_progress_and_discards_stale_rows(tmp_path, monkeypatch, outcome):
    from magi.memory.archives.progress import ArchiveCursorExpired, ArchiveScanTimeout
    from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
    from magi.memory.hybrid_retrieval.recall_shape import FacetFilter, RecallShape
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.retrieval_projection import project_historical_recall

    store = _build_memory(tmp_path)
    await store.initialize()
    try:
        await store.l1.store(_source_event("recent", 1, 2))
        template = await store.l1.get_event("recent")
        for i in range(3):
            await store._archive_l1_event(
                {**template, "event_id": f"old-{i}", "timestamp": time.time() - 100 * 86400},
                archived_at=time.time(),
            )
        read = store.archives.search

        async def search(**kwargs):
            result = await read(**kwargs)
            if outcome == "failed":
                raise ArchiveCursorExpired
            if outcome == "timeout":
                raise ArchiveScanTimeout
            if outcome == "limited":
                return result.model_copy(update={"partial": True})
            return result

        monkeypatch.setattr(store.archives, "search", search)
        service = HybridRetrievalService(store)
        request = RetrievalQuery(query="List all visits to example.com", user_id="u1", is_local_llm=True)
        shape = RecallShape(domain_hint="browser", operation="enumerate", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com"))

        async def recall():
            return await service._apply_structured_recall(
                request=request, recall_shape=shape, payload=RetrievalPayload(),
            )

        payload = await recall()
        result, = payload.structured_results
        items = {row["event_id"] for row in result["items"]}
        assert items == ({"recent"} if outcome in {"failed", "timeout"} else {"recent", "old-0", "old-1", "old-2"})
        assert result["summary"]["metric_total"] == (8 if outcome == "complete" else None)
        assert result["coverage"]["can_claim_total"] is (outcome == "complete")
        assert ("Total visits" in _chat(payload)) is (outcome == "complete")

        request.time_range = {"end": time.time() - 5 * 86400}
        payload = await recall()
        if outcome in {"failed", "timeout"}:
            assert not payload.structured_results
            projection = project_historical_recall(payload=payload, request=request)
            assert projection.status == "ambiguous"
            assert projection.answering_hints["must_not_claim_absence"]
        else:
            assert len(payload.structured_results[0]["items"]) == 3
    finally:
        await store.shutdown()
