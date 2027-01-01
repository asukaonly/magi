from dataclasses import asdict

import pytest

from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.tool_context_historical import compact_historical_recall


def test_projection_marks_plain_recall_as_non_exhaustive() -> None:
    projected = project_historical_recall(
        payload=RetrievalPayload(
            l1_events=[
                {
                    "event_id": "evt-1",
                    "evidence_class": "external_observation",
                    "content": "照片记录：拍摄了 3 张照片。",
                    "source": "photo_library_apple_photos",
                    "timestamp": 1_702_000_000.0,
                }
            ]
        ),
        request=RetrievalQuery(query="我拍过几次照片", query_mode="cross_session"),
    )

    assert projected.coverage["kind"] == "sample"
    assert projected.coverage["can_claim_total"] is False

    formatted = compact_historical_recall(asdict(projected), max_items=6, max_text_chars=500)
    assert "representative, not exhaustive" in formatted
    assert "patterns directly supported" in formatted
    assert "observations from the returned records" in formatted
    assert "overall habits, preferences, diversity, frequency, or totals" in formatted
    assert "returned findings directly establish" in formatted
    assert "report the findings concretely" in formatted


def test_projection_preserves_structured_exhaustive_coverage() -> None:
    projected = project_historical_recall(
        payload=RetrievalPayload(
            structured_results=[
                {
                    "domain": "photo",
                    "operation": "count",
                    "title": "Photo recall stats",
                    "coverage": {
                        "kind": "exhaustive",
                        "can_claim_total": True,
                        "total_count": 2,
                        "returned_count": 2,
                        "omitted_count": 0,
                    },
                    "summary": {"scope_label": "location: Tokyo", "metric_label": "photos", "metric_total": 5},
                    "items": [],
                }
            ]
        ),
        request=RetrievalQuery(query="我拍过几次照片", query_mode="cross_session"),
    )

    assert projected.coverage["kind"] == "exhaustive"
    assert projected.coverage["can_claim_total"] is True

    formatted = compact_historical_recall(asdict(projected), max_items=6, max_text_chars=500)
    assert "coverage=exhaustive" in formatted
    assert "Total photos: 5" in formatted
    assert "Counted scope: location: Tokyo" in formatted
    assert "Total photos: 2" not in formatted
    assert "sessions" not in projected.summary


@pytest.mark.parametrize("failure", ["missing_coverage", "top_level_incomplete", "undelivered", "missing_measure"])
def test_record_count_cannot_supply_or_restore_a_withheld_quantity(failure: str) -> None:
    result = {
        "domain": "photo",
        "operation": "count",
        "summary": {"scope_label": "location: Tokyo", "metric_label": "photos", "metric_total": 19},
        "coverage": {"kind": "exhaustive", "can_claim_total": True, "total_count": 1},
        "items": [],
    }
    if failure == "missing_coverage":
        del result["coverage"]
    if failure == "missing_measure":
        del result["summary"]["metric_total"]
    projected = project_historical_recall(
        payload=RetrievalPayload(
            structured_results=[result],
            trace={"assertion_semantic_incomplete": failure == "top_level_incomplete"},
        ),
        request=RetrievalQuery(query="How many photos in Tokyo?"),
    )
    formatted = compact_historical_recall(
        asdict(projected), max_items=0 if failure == "undelivered" else 6,
        max_text_chars=500, max_encoded_chars=4000,
    )
    if failure == "undelivered":
        assert '"structured_results": 1' in formatted
    assert "Total photos" not in formatted
    assert "19 photos" not in formatted
    if failure != "undelivered":
        assert "Partial evidence only" in formatted


def test_event_stream_is_rendered_as_historical_record_not_current_fact() -> None:
    projected = project_historical_recall(
        payload=RetrievalPayload(
            l1_events=[
                {
                    "event_id": "evt-old-location",
                    "evidence_class": "user_self_report",
                    "content": "I live in Hangzhou.",
                    "timestamp": 1_702_000_000.0,
                    "correction_status": "later_corrected",
                }
            ]
        ),
        request=RetrievalQuery(query="Where was I living?", query_mode="event_stream"),
    )

    assert projected.summary == "当时记录：I live in Hangzhou."
    assert projected.findings[0]["evidence_semantics"] == "historical_record"
    assert projected.findings[0]["correction_status"] == "later_corrected"
    formatted = compact_historical_recall(
        asdict(projected),
        max_items=6,
        max_text_chars=500,
    )
    assert "historical record; not a current fact" in formatted
    assert "later corrected; do not repeat as fact" in formatted


def test_compaction_renders_generic_structured_totals() -> None:
    projected = project_historical_recall(
        payload=RetrievalPayload(
            structured_results=[
                {
                    "domain": "browser",
                    "operation": "count",
                    "title": "Browser recall stats",
                    "coverage": {
                        "kind": "exhaustive",
                        "can_claim_total": True,
                        "total_count": 2,
                        "returned_count": 2,
                        "omitted_count": 0,
                    },
                    "summary": {
                        "scope_label": "domain: example.com",
                        "metric_label": "visits",
                        "metric_total": 5,
                    },
                    "items": [
                        {
                            "event_id": "evt-browser-1",
                            "timestamp": 1_710_000_000.0,
                            "content": "Visited Example docs.",
                            "metric_value": 3,
                        }
                    ],
                }
            ]
        ),
        request=RetrievalQuery(query="example.com 浏览过几次", query_mode="cross_session"),
    )

    formatted = compact_historical_recall(asdict(projected), max_items=6, max_text_chars=500)

    assert "Structured Browser Result" in formatted
    assert "Counted scope: domain: example.com" in formatted
    assert "Events:" not in formatted
    assert "Total visits: 5" in formatted
