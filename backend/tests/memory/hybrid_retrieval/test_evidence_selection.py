"""Distinct source observations share the first page without losing history."""

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.result_fusion import ResultFusion
from magi.memory.retrieval_projection import project_historical_recall


def _ranked(terms, *, mode="exact_fact", operation="search", question="Find the railway overview"):
    rows = [
        {"evidence_class": "external_observation", "event_id": str(i), "source": "browser", "content": text, "retrieval_score": 1 - i * .001,
         "metadata": {"source_connection_id": owner}, "reranker_backend": "heuristic"}
        for i, (owner, text) in enumerate(terms)
    ]
    payload = RetrievalPayload(l1_events=rows, resolved_mode=mode, trace={"recall_shape": {"operation": operation}})
    result = ResultFusion().apply(payload, question=question, finding_limit=100)
    page = project_historical_recall(payload=result, request=RetrievalQuery(query=question, limit=100))
    return [finding["memory_ref"] for finding in sorted(page.findings, key=lambda f: f["_rank"])]


def test_source_copies_follow_distinct_leads_across_projection():
    rows = [("home", "Station guide (1)"), ("home", "Station  guide (2)"),
            ("home", "Station guide (3)"), ("home", "Station guide for line 34"),
            ("home", "Station guide for line 35"), ("other", "Station guide (1)")]
    assert _ranked(rows) == ["0", "3", "4", "5", "1", "2"]
    rows = [("home", "Station guide")] * 99 + [("home", "Station transfer directions")]
    ids = _ranked(rows)
    assert ids[:2] == ["0", "99"] and len(set(ids)) == 100


@pytest.mark.parametrize("kwargs", [
    {"operation": "count"}, {"operation": "latest_observation"}, {"operation": "enumerate"},
    {"mode": "event_stream"}, {"mode": "temporal_compare"}, {"question": "最近一次的车站记录"},
])
def test_preserves_time_order_and_scope_for_occurrence_queries(kwargs):
    assert _ranked([("me", "Station guide")] * 2 + [("me", "Station ticket")], **kwargs) == ["0", "1", "2"]


def test_semantic_field_support_changes_inclusion_without_claiming_certainty():
    rows = [
        {"evidence_class": "external_observation", "event_id": str(i), "source": "photos", "content": text, "retrieval_score": 1 - i * .05,
         "reranker_backend": "heuristic", "retrieval_trace": {"vector_rank": i+1, "vector_relevance": .05}}
        for i, text in enumerate(["Other objects"] * 6 + ["Cable route passes beneath Cedar Street."])
    ]
    question = "Under which road does the gondola travel?"
    for limit in (100, None):
        result = ResultFusion().apply(
            RetrievalPayload(l1_events=list(rows), resolved_mode="exact_fact"),
            question=question, finding_limit=limit,
        )
        page = project_historical_recall(payload=result, request=RetrievalQuery(query=question, limit=1))
        assert page.findings[0]["memory_ref"] == "6"
        assert page.insufficient_evidence
        assert page.fact_limit == "conditional_fact_support"


def test_place_label_is_supported_in_the_same_record():
    from magi.memory.answer_support import requested_fact

    fact = requested_fact("水彩课在哪个房间？", {})
    assert fact and fact.assess({"content": "水彩课的房间为青松厅。"}) == "direct"


@pytest.mark.parametrize("variant_count,bm25,expected", [(1, 1, "list"), (1, 6, "other"), (0, 1, "other")])
def test_dual_path_match_can_compete_with_an_incidental_field(variant_count, bm25, expected):
    from magi.memory.hybrid_retrieval.evidence_selection import select_fact_leads

    rows = [
        {"event_id": "list", "content": "水彩课准备清单有画纸。", "reranker_backend": "heuristic",
         "retrieval_trace": {"bm25_rank": bm25, "vector_rank": 2, "vector_relevance": .05}},
        {"event_id": "other", "content": "烘焙课的地点为青松厅。", "reranker_backend": "heuristic",
         "retrieval_trace": {"vector_rank": 5, "vector_relevance": .05}},
        {"event_id": "room", "content": "水彩课的房间为玉兰厅。", "reranker_backend": "heuristic"},
    ]
    payload = RetrievalPayload(resolved_mode="exact_fact", trace={"query_expansion_count": variant_count})
    ordered = select_fact_leads(rows, "水彩课在哪个房间？", payload)
    assert ordered[0]["event_id"] == "room"
    assert ordered[1]["event_id"] == expected
    assert payload.trace["l1_support_counts"]["direct"] == 1
