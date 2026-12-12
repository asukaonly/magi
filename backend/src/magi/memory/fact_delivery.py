"""Bind factual reply guidance to the records delivered to one consumer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


_LIMITS = {
    "identity_uncertain": "The person or event may be different.",
    "outcome_unconfirmed": "A plan, request or possibility does not prove it happened.",
    "detail_missing": "The requested detail is unconfirmed.",
    "conflicting_records": "The accounts disagree. Do not choose one.",
    "historical_only": "Describe the past only, preserving dates and later corrections.",
    "other_requested_detail": "Part of the question remains unanswered.",
    "no_reliable_evidence": "No reliable evidence for the requested fact was found.",
    "undelivered_evidence": "Evidence is missing or clipped. Read the original before relying on it.",
}

_ACTIONS = {
    "answer": "Answer only the details established by direct records. Preserve their time and scope.",
    "qualify": "State what the records actually say, then the specific uncertainty. Keep any conditions explicit.",
    "clarify": "Explain the ambiguity and ask one question that distinguishes the possibilities. Do not pick one.",
    "abstain": "Say what could not be confirmed from these records. Do not guess or claim it never happened.",
}


@dataclass(frozen=True)
class FactDelivery:
    strategy: str
    facts: list[dict[str, str]]
    missing: list[str]

    def model_hints(self) -> dict[str, Any]:
        """Give the model actionable limits without forwarding arbitrary hint text."""
        limits = dict.fromkeys([*self.missing, *(fact["limitation"] for fact in self.facts)])
        return {
            "strategy": self.strategy,
            "instruction": _ACTIONS[self.strategy],
            "facts": self.facts,
            "missing": self.missing,
            "limits": {key: _LIMITS[key] for key in limits if key},
        }


def delivered_fact_guidance(
    recall: dict[str, Any], findings: list[dict[str, Any]], *, max_text_chars: int | None = None,
) -> FactDelivery | None:
    """Recheck identity and exact quotes after selection, aggregation and text limits."""
    hints = recall.get("answering_hints")
    if not isinstance(hints, dict) or "fact_guidance" not in hints:
        return None
    unavailable = FactDelivery("abstain", [], ["undelivered_evidence"])
    raw = hints["fact_guidance"]
    if not isinstance(raw, dict) or not isinstance(raw.get("strategy"), str) or raw["strategy"] not in _ACTIONS:
        return unavailable
    candidates, missing = raw.get("facts"), raw.get("missing")
    if not isinstance(candidates, list) or not isinstance(missing, list):
        return unavailable
    if any(not isinstance(code, str) or code not in _LIMITS for code in missing):
        return unavailable

    records: dict[str, dict[str, Any] | None] = {}
    for record in findings:
        if not isinstance(record, dict):
            continue
        ref = record.get("memory_ref")
        if isinstance(ref, str) and ref.strip():
            records[ref] = record if ref not in records else None

    facts = []
    for fact in candidates:
        if not isinstance(fact, dict):
            continue
        ref, quote = fact.get("memory_ref"), fact.get("quote")
        record = records.get(ref) if isinstance(ref, str) else None
        if not record or not isinstance(quote, str) or not quote.strip():
            continue
        statement = str(record.get("statement") or "").strip()
        read = record.get("read") or {}
        if (
            quote not in statement or record.get("correction_status") == "later_corrected"
            or record.get("truncated") or not isinstance(read, dict)
            or (max_text_chars is not None and len(statement) > max_text_chars)
            or read.get("offset") or read.get("next_offset") is not None
        ):
            continue
        support, limit = fact.get("support"), fact.get("limitation")
        if support not in ("direct", "conditional", "contextual") or not isinstance(limit, str):
            continue
        if limit and limit not in _LIMITS:
            continue
        facts.append({"memory_ref": ref, "quote": quote, "support": support, "limitation": limit})

    strategy = raw["strategy"]
    if len(facts) < len(candidates):
        if not facts:
            return unavailable
        missing = [*missing, "undelivered_evidence"]
    if strategy == "answer" and (
        missing or not any(fact["support"] == "direct" and not fact["limitation"] for fact in facts)
        or recall.get("status") != "found" or recall.get("insufficient_evidence") is not False
        or recall.get("answerability") != "sufficient"
    ):
        strategy = "qualify"
    if strategy == "qualify" and not facts:
        strategy = "abstain"
    if strategy == "abstain":
        facts = []
    return FactDelivery(strategy, facts, missing)
