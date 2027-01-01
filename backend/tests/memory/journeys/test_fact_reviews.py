"""Separate literal binding from the model's interpretation of synthetic records."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from magi.llm.provider_bridge import LLMProviderBridge
from magi.memory.fact_guidance import assess_fact_page
from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from local_recall_model import local_adapter

_CASES = Path(__file__).parent / "fixtures" / "fact_reviews.jsonl"
_REPORT = "MAGI_EVAL_FACT_REPORT"


def cases():
    return [json.loads(line) for line in _CASES.read_text(encoding="utf-8").splitlines()]


def test_positive_negative_and_ambiguous_cases_are_independent():
    rows = cases()
    assert len({row["id"] for row in rows}) == len({(row["query"], row["record"]) for row in rows}) == len(rows)
    assert all(any(row["values"] == label for row in rows) for label in (None, []))
    assert any(row["values"] for row in rows)
    assert all(value in row["record"] for row in rows for value in row["values"] or [])


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_FACT_REPORT for local model review")
async def test_local_semantic_review(monkeypatch):
    """Report every case, including malformed responses and cases requiring human review."""
    effort = os.getenv("MAGI_EVAL_VERIFIER_EFFORT", "")
    adapter = local_adapter(os.environ["MAGI_EVAL_BASE_URL"], os.environ["MAGI_EVAL_MODEL"], effort, monkeypatch)
    received = 0
    verifier = GroundingFilter(llm_bridge=LLMProviderBridge(adapter), timeout_seconds=60)
    try:
        rows = []
        for case in cases():
            text = case["record"]
            event = {"event_id": "original", "source": "notes", "content": text}
            trace = {"linked_subject_event_ids": ["original"], "named_fact_subject_event_ids": ["original"]} if case.get("alias") else {}
            result = await verifier.apply(
                RetrievalPayload(l1_events=[event], trace=trace),
                RetrievalQuery(query=case["query"], for_finding_projection=True),
            )
            page = [{"kind": "event", "memory_ref": "original", "statement": text}]
            review = assess_fact_page(result.trace, page, events=result.l1_events)
            received += int(review is not None)
            rows.append(json.dumps({
                "effort": effort,
                "id": case["id"], "expected": case["values"], "model": os.environ["MAGI_EVAL_MODEL"],
                "review": review.hints() if review else None,
            }, ensure_ascii=False) + "\n")
    finally:
        await adapter._client.close()
    await asyncio.to_thread(_write_report, "".join(rows))
    assert received, "No valid review was received. Check the local provider and reasoning configuration."


def _write_report(content: str) -> None:
    with Path(os.environ[_REPORT]).open("x", encoding="utf-8") as report:
        report.write(content)
