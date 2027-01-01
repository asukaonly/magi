"""Inspect the messages received by each configured adapter without using the network."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.llm.provider_bridge import LLMProviderBridge
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.recall_shape import FacetFilter, RecallShape
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.structured_recall import expand_structured_recall

LOCAL = "http://127.0.0.1:11434/v1"
REMOTE = "https://model.example.test/v1"
PRIVATE = "Canary private rehearsal"
TOKEN = "sk-live-canary1234567890"


def _receiver(endpoint):
    adapter = SimpleNamespace(
        base_url=endpoint,
        provider_name="test",
        model_name="test-model",
        chat=AsyncMock(return_value='{"keep":[1,2],"why":"relevant"}'),
    )
    return LLMProviderBridge(adapter), adapter.chat


def _service(bridge):
    store = SimpleNamespace(l0=None, l1=None, l2=None, l3=None, l4=None)
    return HybridRetrievalService(
        store,
        config=RetrievalConfig(grounding_filter_min_candidates=2),
        llm_provider_bridge=bridge,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_local,aux_endpoint", [(True, REMOTE), (False, LOCAL), (True, LOCAL)])
async def test_grounding_uses_recipient_endpoint_and_preserves_final_chat_policy(
    chat_local, aux_endpoint
):
    aux_bridge, aux_received = _receiver(aux_endpoint)
    service = _service(aux_bridge)
    request = RetrievalQuery(query="When was rehearsal?", is_local_llm=chat_local)
    payload = RetrievalPayload(
        l1_events=[
            {"event_id": "safe", "content": "Public rehearsal"},
            {
                "event_id": "private",
                "content": PRIVATE,
                "metadata_json": {"exclude_from_llm": True},
            },
        ]
    )
    result = await service._finalize_query_result(
        request=request,
        recall_shape=RecallShape(),
        payload=payload,
    )
    answer_bridge, answer_received = _receiver(LOCAL if chat_local else REMOTE)
    await answer_bridge.chat(
        system_prompt="Answer using recalled details",
        messages=[{"role": "user", "content": str(result.l1_events)}],
    )
    assert (PRIVATE in str(aux_received.await_args_list)) is (aux_endpoint == LOCAL)
    assert (PRIVATE in str(answer_received.await_args)) is chat_local
    assert "Public rehearsal" in str(answer_received.await_args)
    if aux_endpoint == LOCAL:
        aux_received.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [REMOTE, LOCAL, None])
async def test_grounding_sanitizes_eligible_relationship_and_query_on_actual_adapter(endpoint):
    bridge, received = _receiver(endpoint)
    service = _service(bridge)
    request = RetrievalQuery(query=f"Who used {TOKEN}?", is_local_llm=True)
    payload = RetrievalPayload(
        l1_events=[{"event_id": "e", "content": "Public rehearsal"}],
        l2_relationships=[{"natural_summary": f"Rehearsal leader used {TOKEN}"}],
    )
    result = await service._finalize_query_result(
        request=request,
        recall_shape=RecallShape(),
        payload=payload,
    )
    received.assert_awaited_once()
    body = json.loads(received.await_args.kwargs["messages"][-1]["content"])
    assert (TOKEN in body["query"]) is (endpoint == LOCAL)
    assert (TOKEN in body["candidates"][1]["statement"]) is (endpoint == LOCAL)
    assert TOKEN in result.l2_relationships[0]["natural_summary"]


@pytest.mark.asyncio
@pytest.mark.parametrize("local", [False, True])
async def test_structured_counts_and_details_obey_destination(local):
    facets = [{"name": "browser.domain", "text": "example.com"}, {"name": "browser.visit_count", "numeric": 1}]
    rows = [
        {
            "event_id": "a",
            "source": "chrome_history",
            "l1_retrieval_scope": "fact_authoritative",
            "content": "Public rehearsal",
            "timestamp": 1,
            "metadata_json": {"source_facets": facets},
        },
        {
            "event_id": "b",
            "source": "chrome_history",
            "l1_retrieval_scope": "fact_authoritative",
            "content": PRIVATE,
            "timestamp": 2,
            "metadata_json": {"exclude_from_llm": True, "source_facets": facets},
        },
    ]
    store = SimpleNamespace(find_events_by_source_facets=AsyncMock(return_value=rows))
    result = await expand_structured_recall(
        l1_store=store,
        request=RetrievalQuery(query="example.com", is_local_llm=local),
        recall_shape=RecallShape(
            domain_hint="browser", operation="count", desired_coverage="exhaustive", filter=FacetFilter("domain", "example.com")
        ),
        payload=RetrievalPayload(),
    )
    assert result["coverage"]["total_count"] == (2 if local else 1)
    assert (PRIVATE in str(result)) is local


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [LOCAL, REMOTE])
async def test_manifest_and_assertion_candidates_use_their_adapter(endpoint):
    from magi.memory.hybrid_retrieval.assertion_semantic import AssertionSemanticSelector
    from magi.memory.hybrid_retrieval.manifest_selector import ManifestSelector
    from magi.memory.hybrid_retrieval.models import AssertionQuery

    bridge, received = _receiver(endpoint)
    payload = RetrievalPayload(
        l1_events=[
            {
                "event_id": "private",
                "content": PRIVATE,
                "metadata_json": {"exclude_from_llm": True},
            },
        ]
    )
    received.return_value = '{"selected":[0]}'
    await ManifestSelector(RetrievalConfig()).select(payload, query="Rehearsal?", llm_bridge=bridge)
    assert (PRIVATE in str(received.await_args_list)) is (endpoint == LOCAL)
    assert payload.l1_events[0]["content"] == PRIVATE

    received.reset_mock()
    received.return_value = '{"keep":[0]}'
    row = {
        "assertion_id": "p",
        "trait_name": "preference.affinity",
        "trait_value": "like",
        "target": TOKEN,
    }
    selector = AssertionSemanticSelector(
        bridge,
        selection=AssertionQuery(predicates=["LIKES"], value_scope="constrained"),
        timeout=1.0,
    )
    selector.consider([row], [row])
    selected = await selector.select(query="What do I like?", limit=1, trace={})
    received.assert_awaited_once()
    assert (TOKEN in str(received.await_args)) is (endpoint == LOCAL)
    assert selected[0]["target"] == TOKEN


@pytest.mark.asyncio
async def test_cloud_manifest_masks_values_before_shortening_them():
    from magi.memory.hybrid_retrieval.manifest_selector import ManifestSelector

    bridge, received = _receiver(REMOTE)
    received.return_value = '{"selected":[0]}'
    payload = RetrievalPayload(
        l2_relationships=[
            {
                "subject_name": "A",
                "predicate": "USES",
                "object_name": "x" * 23 + " " + TOKEN,
            }
        ]
    )
    selector = ManifestSelector(RetrievalConfig(manifest_selector_candidate_max_chars=50))
    await selector.select(payload, query="Which instrument?", llm_bridge=bridge)
    received.assert_awaited_once()
    assert "sk-live-" not in str(received.await_args)
    assert TOKEN in str(payload.l2_relationships)


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [LOCAL, REMOTE])
async def test_intent_and_expansion_use_their_adapter(endpoint):
    from magi.memory.hybrid_retrieval.llm_intent import LLMIntentDecider
    from magi.memory.hybrid_retrieval.models import IntentDeciderInput
    from magi.memory.hybrid_retrieval.query_expander import QueryExpander

    bridge, received = _receiver(endpoint)
    query = f"Which rehearsal used {TOKEN}?"
    received.return_value = "{}"
    await LLMIntentDecider(bridge).evaluate(IntentDeciderInput(query=query))
    received.return_value = '{"queries":[]}'
    await QueryExpander(bridge).expand(query)
    assert received.await_count == 2
    for call in received.await_args_list:
        assert (TOKEN in call.kwargs["messages"][-1]["content"]) is (endpoint == LOCAL)


@pytest.mark.asyncio
@pytest.mark.parametrize("restricted", [False, True])
async def test_cross_layer_cloud_ranker_checks_summary_originals_for_its_own_endpoint(
    restricted, runtime_paths_with_schema,
):
    from magi.memory.hybrid_retrieval.manifest_selector import ManifestSelector
    from magi.memory.hybrid_retrieval.service_postprocessing import (
        HybridRetrievalPostProcessingMixin,
    )

    bridge, received = _receiver(REMOTE)
    received.return_value = '{"selected":[0]}'
    config = RetrievalConfig(manifest_selector_enabled=True)
    original = {
        "event_id": "e",
        "user_id": "owner",
        "l1_retrieval_scope": "fact_authoritative",
        "content": "rehearsal", "source": "manual", "event_type": "note", "timestamp": 1,
        "metadata_json": {"exclude_from_llm": restricted},
    }
    host = SimpleNamespace(
        _config=config,
        _llm_provider_bridge=bridge,
        _manifest_selector=ManifestSelector(config),
        _memory=SimpleNamespace(
            l1=SimpleNamespace(fetch_events=AsyncMock(return_value=[original])),
            memory_db_path=str(runtime_paths_with_schema.memory_db_path),
        ),
    )
    summary = {"summary_id": "s", "content": PRIVATE, "source_event_ids": ["e"]}
    result = await HybridRetrievalPostProcessingMixin()._select_manifest_if_enabled(
        RetrievalPayload(l3_reflections=[summary]),
        request=RetrievalQuery(query="When?", user_id="owner", is_local_llm=True),
        host=host,
    )
    assert (PRIVATE in str(received.await_args_list)) is not restricted
    assert result.l3_reflections == [summary]


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_local", [False, True])
async def test_final_answer_rechecks_private_derived_rows_even_when_ranking_is_skipped(chat_local):
    service = _service(None)
    request = RetrievalQuery(query="Which rehearsal?", is_local_llm=chat_local)
    payload = RetrievalPayload(
        l2_assertions=[{"target": PRIVATE, "metadata": {"exclude_from_llm": True}}],
        l0_workbench=[{"content": TOKEN}],
    )
    result = await service._finalize_query_result(
        request=request, recall_shape=RecallShape(), payload=payload
    )
    assert (PRIVATE in str(result.l2_assertions)) is chat_local
    assert (TOKEN in str(result.l0_workbench)) is chat_local


def test_cloud_preserves_governed_context_references_only_in_owned_fields():
    from magi.memory.context_scope import context_id_for_builtin

    # This real SHA-256 contains a 19-digit run that passes the Luhn check.
    context_id = context_id_for_builtin("project", "rehearsal 677")
    source_scope = {"all_of": [{"dimension": "project", "context_id": context_id}]}
    masked = context_id.replace("3107302490470401165", "[REDACTED_CARD]")
    unexpected_id = context_id.replace("db3", "ab3")
    unbound_scope = {"all_of": [{"dimension": "project", "context_id": unexpected_id}]}
    malformed_scope = {**source_scope, "label": TOKEN}
    payload = RetrievalPayload(
        trace={"context_scope": source_scope, "query": context_id},
        l1_events=[{"event_id": "original", "metadata_json": {"scope": source_scope}}],
        l2_assertions=[
            {"scope": source_scope, "trait_value": context_id},
            {"scope": unbound_scope},
            {"scope": malformed_scope},
        ],
        l2_relationships=[{"scope": source_scope}],
    )
    request = RetrievalQuery(query="", context_scope=source_scope, is_local_llm=False)
    result = HybridRetrievalService._apply_llm_egress_privacy(request=request, payload=payload)
    assert result.trace["context_scope"] == source_scope
    assert result.l2_assertions[0]["scope"] == source_scope
    assert result.l2_relationships[0]["scope"] == source_scope
    assert result.trace["query"] == masked
    assert result.l2_assertions[0]["trait_value"] == masked
    assert result.l1_events[0]["metadata_json"]["scope"]["all_of"][0]["context_id"] == masked
    assert unexpected_id not in str(result.l2_assertions[1])
    assert TOKEN not in str(result.l2_assertions[2])
