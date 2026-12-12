"""A product search pages governed findings, independently of raw event size."""

from magi.llm.window_budget import estimate_context_tokens
from magi.memory.answering.window import ANCHOR_EXCEEDS_WINDOW
from magi.memory.hybrid_retrieval.finding_window import fit_finding_page
from magi.memory.hybrid_retrieval.models import RetrievalPayload
from magi.memory.hybrid_retrieval.result_fusion import ResultFusion


def test_unprojected_diagnostics_do_not_consume_the_page():
    events = [
        {"event_id": str(i), "content": "short event", "metadata_json": "x" * 20000,
         "retrieval_trace": {"explanation": "x" * 12000}, "retrieval_score": i}
        for i in range(110)
    ]
    fusion = ResultFusion()
    payload = fusion.apply(RetrievalPayload(l1_events=events), finding_limit=100, question="Where?")
    fusion.fit_window(payload, "Where?")
    assert len(payload.l1_events) == 100
    assert payload.l1_events[0] is events[-1]
    page = [{"memory_ref": e["event_id"], "statement": e["content"]} for e in payload.l1_events[:5]]
    assert fit_finding_page(page, payload, "Where?") == page
    assert payload.trace["finding_input_capacity"] == 3072


def test_packed_page_stops_before_overflow_and_never_skips_the_next_candidate():
    payload = RetrievalPayload(trace={"finding_input_capacity": 160})
    findings = [{"statement": value} for value in ["small", "大" * 800, "tiny"]]
    assert fit_finding_page(findings, payload, "Where?") == findings[:1]
    assert payload.trace["finding_window"]["estimated_tokens"] <= 160
    assert estimate_context_tokens({"question": "Where?", "findings": findings[:1]}) <= 160
    assert fit_finding_page(findings[1:], payload, "Where?") == []
    assert payload.trace[ANCHOR_EXCEEDS_WINDOW]
