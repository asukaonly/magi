"""Evaluate semantic preference review independently of candidate generation."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import aiofiles
import pytest

from local_recall_model import local_adapter
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.llm_service import L2LLMService
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1Result
from magi.memory.l2.pipeline.claim_grounding import normalize_phase1_claim_contract
from magi.memory.l2.self_report_review import review_self_report_claims

_REPORT = "MAGI_EVAL_PREFERENCE_REPORT"
_CASES = Path(__file__).parent / "fixtures/preference_reviews.jsonl"


def _proposal(case):
    event = L2BatchEvent(event_id="msg", source="chat", content=case["text"])
    window = L2EventWindow(events=[event])
    payload = {"fact_claims": [{
        "subject_ref": "user:self", "subject_type": "user", "object_ref": case["target"], "object_type": "concept",
        "assertion_mode": "asserted", "predicate": case["predicate"], "polarity": case["polarity"],
        "fact_kind": "stable_preference", "temporal_cue": "stable", "evidence_ref": case["ref"],
        "evidence_mode": "direct", "specificity": "concrete", "confidence": 0.99,
    }]}
    normalize_phase1_claim_contract(payload, window, claim_spans=ClaimSpanIndex.build(window, {"msg": "E1"}))
    return window, L2Phase1Result.from_dict(payload)


def _cases():
    return [json.loads(line) for line in _CASES.read_text(encoding="utf-8").splitlines()]


def test_every_labeled_proposal_reaches_review_with_its_original_sentence():
    rows = _cases()
    assert len({case["id"] for case in rows}) == len(rows)
    assert {case["supported"] for case in rows} == {True, False}
    for case in rows:
        window, result = _proposal(case)
        claim, = result.fact_claims
        assert claim.evidence_span.ref == case["ref"]
        assert claim.evidence_span.locate(window.events[0], claim.evidence_text) is not None


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv(_REPORT), reason="Set MAGI_EVAL_PREFERENCE_REPORT for local semantic review")
async def test_local_preference_review(monkeypatch):
    """Report decisions including false positives. Labels never enter the prompt."""
    adapter = local_adapter(
        os.environ["MAGI_EVAL_BASE_URL"], os.environ["MAGI_EVAL_MODEL"],
        os.getenv("MAGI_EVAL_VERIFIER_EFFORT", ""), monkeypatch,
    )
    service = L2LLMService(SimpleNamespace(get=lambda _: adapter))
    try:
        async with aiofiles.open(os.environ[_REPORT], "x", encoding="utf-8") as report:
            for case in _cases():
                window, result = _proposal(case)
                await review_self_report_claims(
                    generate_json=service._generate_json, result=result, event_window=window, context_messages=[],
                )
                assert result.diagnostics["self_report_review"]["reviewed"] == 1
                await report.write(json.dumps({**case, "accepted": bool(result.fact_claims)}, ensure_ascii=False) + "\n")
    finally:
        await adapter._client.close()
