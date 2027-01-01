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
    {"mode": "event_stream"}, {"mode": "temporal_compare"},
])
def test_preserves_time_order_and_scope_for_occurrence_queries(kwargs):
    assert _ranked([("me", "Station guide")] * 2 + [("me", "Station ticket")], **kwargs) == ["0", "1", "2"]


def test_diversity_does_not_promote_a_familiar_field_over_the_ranked_source():
    rows = [
        ("me", "水彩课准备清单有画纸。"), ("me", "烘焙课的地点为青松厅。"), ("me", "水彩课的房间为玉兰厅。"),
    ]
    assert _ranked(rows, question="水彩课在哪个房间？") == ["0", "1", "2"]


def test_title_words_cannot_override_the_record_search_shape():
    rows = [("me", "Station guide")] * 2 + [("me", "Station ticket")]
    assert _ranked(rows, question='Who wrote "The Last Train"?') == ["0", "2", "1"]
