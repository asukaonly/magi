"""Opt-in evaluation of query interpretation before record retrieval."""

import asyncio
import json
import os
from pathlib import Path

import pytest

from magi.llm.provider_bridge import LLMProviderBridge
from magi.memory.hybrid_retrieval.combined_intent_decider import IntentDecider
from magi.memory.hybrid_retrieval.llm_intent import LLMIntentDecider
from magi.memory.hybrid_retrieval.models import IntentDeciderInput
from magi.memory.hybrid_retrieval.rule_intent_decider import RuleBasedIntentDecider
from local_recall_model import local_adapter

_CASES = Path(__file__).parent / "fixtures" / "intent_reviews.jsonl"
_REPORT = "MAGI_EVAL_INTENT_REPORT"


def cases():
    return [json.loads(line) for line in _CASES.read_text(encoding="utf-8").splitlines()]


def test_intent_cases_cover_both_surfaces_and_explicit_windows():
    rows = cases()
    assert len({r["id"] for r in rows}) == len(rows)
    assert {r["purpose"] for r in rows} == {"general", "browse_originals"}
    assert {r["window_days"] for r in rows} >= {0, 7, 14}
    assert all(r["operations"] and r["query"].strip() for r in rows)


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_INTENT_REPORT for local model review")
async def test_local_query_interpretation(monkeypatch):
    model = os.environ["MAGI_EVAL_MODEL"]
    effort = os.getenv("MAGI_EVAL_VERIFIER_EFFORT", "")
    adapter = local_adapter(os.environ["MAGI_EVAL_BASE_URL"], model, effort, monkeypatch)
    router = IntentDecider(
        rule_engine=RuleBasedIntentDecider(),
        llm_decider=LLMIntentDecider(LLMProviderBridge(adapter), timeout_seconds=60),
    )
    results = []
    try:
        for case in cases():
            result = await router.decide(IntentDeciderInput(query=case["query"], purpose=case["purpose"]))
            window = result.time_range
            days = 0.0 if window is None else (
                (window.end - window.start) / 86400 if window.start is not None and window.end is not None else None
            )
            operation = result.recall_shape.operation
            results.append({
                **case, "model": model, "effort": effort, "source": result.source, "failure": result.degraded_reason,
                "operation": operation, "days": days, "correct": result.source == "llm"
                and operation in case["operations"] and days == pytest.approx(case["window_days"]),
            })
    finally:
        await adapter._client.close()
    await asyncio.to_thread(_write_report, results)
    assert any(row["source"] == "llm" for row in results), "No valid model decisions were received."


def _write_report(rows):
    with Path(os.environ[_REPORT]).open("x", encoding="utf-8") as report:
        for row in rows:
            report.write(json.dumps(row, ensure_ascii=False) + "\n")
