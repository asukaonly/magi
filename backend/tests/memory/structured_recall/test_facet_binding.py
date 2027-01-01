"""A source total needs the requested field and its original value."""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from types import SimpleNamespace

import pytest
from memory.test_durable_forgetting import _build_memory

from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.recall_shape import parse_recall_shape
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.tool_context_historical import compact_historical_recall

from memory.structured_recall.test_generic_structured_recall import _event


@pytest.fixture
async def memory(tmp_path):
    store = _build_memory(tmp_path)
    await store.initialize(start_workers=False)
    try:
        yield store
    finally:
        await store.shutdown()


def _observation(key: str, field: str, value: str, *counts: float):
    domain = field.split(".")[0]
    metric = {"music": "play_count", "photo": "count", "browser": "visit_count"}[domain]
    return _event(
        key, source="library", content="Library observation", timestamp=time.time(),
        metadata_json={"source_facets": [
            {"name": field, "text": value},
            *({"name": f"{domain}.{metric}", "numeric": count} for count in counts),
        ]},
    )


def _shape(domain: str, by: str, value: str):
    return {"domain_hint": domain, "operation": "count", "filter": {"by": by, "value": value}}


@pytest.mark.asyncio
async def test_totals_are_independent_of_top_hits_and_recheck_original_facets(memory):
    for event in [
        _observation("track", "music.track", "Home", 2),
        _observation("alias", "music.track_alias", "Home", 3),
        _observation("artist", "music.artist", "Home", 7),
        _observation("album", "music.album", "Home", 11),
        _observation("dash", "browser.domain", "a-b.com", 13),
        _observation("dot", "browser.domain", "a.b.com", 17),
        _observation("other", "photo.primary_location", "杭州", 19),
        _observation("term", "photo.retrieval_term", "东京", 23),
        _observation("tokyo", "photo.location_alias", "东京", 29),
    ]:
        await memory.l1.store(event)

    service = HybridRetrievalService(memory)
    unrelated = [await memory.l1.get_event(key) for key in ("other", "track", "dot")]
    for domain, by, text, query, ids, total in (
        ("music", "artist", "Home", "歌手 Home 一共听了多少次？", {"artist"}, 7),
        ("music", "album", "Home", "Plays of the album Home?", {"album"}, 11),
        ("music", "track", "Home", "Plays of the song Home?", {"track", "alias"}, 5),
        ("browser", "domain", "A-b.com", "Visitas a A-b.com", {"dash"}, 13),
        ("browser", "domain", "www.a.b.com", "Visits to www.a.b.com", {"dot"}, 17),
        ("photo", "location", "东京", "东京的照片有多少？", {"tokyo"}, 29),
    ):
        for hits in ([], unrelated):
            request = RetrievalQuery(query=query, user_id="user-1", is_local_llm=True)
            shape = parse_recall_shape(_shape(domain, by, text))
            assert parse_recall_shape(shape.to_dict()) == shape
            payload = await service._apply_structured_recall(
                request=request, recall_shape=shape, payload=RetrievalPayload(l1_events=hits),
            )
            result, = payload.structured_results
            assert result["coverage"]["can_claim_total"]
            assert {item["event_id"] for item in result["items"]} == ids
            assert result["summary"]["metric_total"] == total
            recall = project_historical_recall(payload=payload, request=request)
            rendered = compact_historical_recall(asdict(recall), max_items=2, max_text_chars=500)
            assert f"{by}: {text}" in rendered
            unit = {"photo": "photos", "browser": "visits", "music": "plays"}[domain]
            assert f"Total {unit}: {total}" in rendered


@pytest.mark.asyncio
async def test_missing_or_unbound_targets_cannot_borrow_a_result(memory):
    for event in [
        _observation("visit", "browser.domain", "example.com", 5),
        _observation("place", "photo.primary_location", "Tiankongzhicheng", 3),
        _observation("hint", "photo.retrieval_term", "天空之城", 3),
    ]:
        await memory.l1.store(event)
    service = HybridRetrievalService(memory)
    hits = [await memory.l1.get_event(key) for key in ("visit", "place")]
    target = _shape("browser", "domain", "example.com")
    for query, raw in (
        ("Visits to example.com", {"domain_hint": "browser", "operation": "count"}),
        ("Visits to other.com", target),
        ("Visits to notexample.com", target),
        ("Visits to example.com/news", target),
        ("Visits to example.com", _shape("browser", "artist", "example.com")),
        ("Visits to example.com", {**target, "filter": {"by": [], "value": "example.com"}}),
        ("Visits to example.com", {**target, "filter": {**target["filter"], "exclude": True}}),
        ("Visits to example.com", {**target, "freshness": "current"}),
        ("天空之城的照片有几张", _shape("photo", "location", "天空之城")),
    ):
        request = RetrievalQuery(query=query, user_id="user-1", is_local_llm=True)
        payload = await service._apply_structured_recall(
            request=request, recall_shape=parse_recall_shape(raw), payload=RetrievalPayload(l1_events=hits),
        )
        assert not payload.structured_results
        projected = project_historical_recall(payload=payload, request=request)
        assert not projected.coverage["can_claim_total"]
        assert projected.answering_hints["must_not_claim_absence"]


@pytest.mark.asyncio
async def test_unresolvable_time_never_broadens_a_count_to_all_history(memory):
    async def interpret(**_):
        return json.dumps({
            "query_mode": "event_stream", "recall_shape": _shape("browser", "domain", "example.com"),
            "query_temporal": {"kind": "rolling_window", "raw_expression": "last 20 days", "unit": "day", "count": 20},
        })

    await memory.l1.store(_observation("visit", "browser.domain", "example.com", 3))
    service = HybridRetrievalService(
        memory,
        config=RetrievalConfig(query_expansion_enabled=False), llm_provider_bridge=SimpleNamespace(chat=interpret),
    )
    payload = await service.query(RetrievalQuery(
        query="Visits to example.com last week?", user_id="user-1", is_local_llm=True,
    ))
    assert payload.trace["intent_source"] == "llm"
    assert not payload.structured_results


@pytest.mark.asyncio
async def test_conflicting_fractional_or_negative_counts_are_not_totals(memory):
    service = HybridRetrievalService(memory)
    for key, counts in (("conflict", (2, 9)), ("negative", (-1,)), ("fraction", (2.5,))):
        site = f"{key}.org"
        await memory.l1.store(_observation(key, "browser.domain", site, *counts))
        payload = await service._apply_structured_recall(
            request=RetrievalQuery(query=f"Visits to {site}", user_id="user-1", is_local_llm=True),
            recall_shape=parse_recall_shape(_shape("browser", "domain", site)),
            payload=RetrievalPayload(),
        )
        result, = payload.structured_results
        assert result["summary"]["metric_total"] is None
        assert not result["coverage"]["can_claim_total"]
        assert result["items"][0]["metric_value"] is None
