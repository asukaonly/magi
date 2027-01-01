"""Bind factual reply guidance to the records delivered to one consumer."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from .evidence.released import intact_original
from .fact_literals import supported_value_span
from .recall_rendering import aggregate_by_statement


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
    "answer": "Use only the details established by direct records. Preserve their time and scope.",
    "qualify": "State what the records actually say, then the specific uncertainty. Keep any conditions explicit.",
    "clarify": "Explain the ambiguity and ask one question that distinguishes the possibilities. Do not pick one.",
    "abstain": "Say what could not be confirmed from these records. Do not guess or claim it never happened.",
}


@dataclass(frozen=True)
class FactDelivery:
    strategy: str
    facts: list[dict[str, str]]
    missing: list[str]
    usable: bool = False

    def model_hints(self) -> dict[str, Any]:
        """Give the model actionable limits without forwarding arbitrary hint text."""
        limits = dict.fromkeys([*self.missing, *(fact["limitation"] for fact in self.facts)])
        return {
            "strategy": self.strategy, "usable": self.usable,
            "instruction": _ACTIONS[self.strategy],
            "facts": self.facts,
            "missing": self.missing,
            "limits": {key: _LIMITS[key] for key in limits if key},
        }


def verified_reply_original(findings: list[Any]) -> dict[str, Any] | None:
    """Return only a verified answer paired to the highest-ranked original, never a neighbor."""
    def original(row: dict[str, Any], author: str) -> bool:
        ref = row.get("memory_ref")
        return bool(
            row.get("source") == "chat" and row.get("source_layer") == "L1" and row.get("kind") == "event"
            and row.get("status") == "active" and row.get("author_type") == author
            and row.get("correction_status") not in ("later_corrected", "unknown")
            and isinstance(ref, str) and ref.strip() and row.get("feedback_ref") == f"event:{ref}"
            and isinstance(row.get("statement"), str) and row["statement"].strip()
        )

    first = findings[0] if findings else None
    if not isinstance(first, dict) or not original(first, "user"):
        return None
    context = first.get("conversation_context")
    if not isinstance(context, list):
        return None
    matches = [r for r in context if isinstance(r, dict) and r.get("chat_relation") == "same_turn_reply"]
    if len(matches) != 1:
        return None
    reply = matches[0]
    if (not intact_original(first) or not intact_original(reply)
            or not original(reply, "assistant") or reply["memory_ref"] == first["memory_ref"]
            or reply.get("evidence_semantics") != "historical_record"
            or reply.get("attribution") != {
                "role": "assistant", "basis": "assistant_reply", "participation": "current_persona",
            }):
        return None
    return reply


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
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        ref = finding.get("memory_ref")
        if isinstance(ref, str) and ref.strip():
            records[ref] = finding if ref not in records else None

    facts = []
    for fact in candidates:
        if not isinstance(fact, dict):
            continue
        ref, quote = fact.get("memory_ref"), fact.get("quote")
        record = records.get(ref) if isinstance(ref, str) else None
        if not record or not isinstance(quote, str) or not quote.strip():
            continue
        statement = str(record.get("statement") or "").strip()
        if (
            quote not in statement or not intact_original(record, max_text_chars=max_text_chars)
            or record.get("correction_status") == "later_corrected"
            or record.get("status") in {"conflicted", "contradicted"}
        ):
            continue
        support, limit = fact.get("support"), fact.get("limitation")
        if support not in ("direct", "conditional", "contextual") or not isinstance(limit, str):
            continue
        if limit and limit not in _LIMITS:
            continue
        bound = {"memory_ref": ref, "quote": quote, "support": support, "limitation": limit}
        value = fact.get("value")
        if support == "direct" and not limit:
            span = supported_value_span(statement, value, "text") if isinstance(value, str) else None
            if span is None or statement[span[0]:span[1]] != quote:
                continue
            bound["value"] = value
        facts.append(bound)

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
    usable = (
        raw.get("usable") is True and strategy == "answer" and len(facts) == 1
        and "value" in facts[0] and not missing
    )
    return FactDelivery(strategy, facts, missing, usable)


def _reply_page(recall: dict[str, Any], *, max_text_chars: int) -> dict[str, Any]:
    """Deliver only verified pairs. Keep the anchor for search pagination."""
    page = recall.get("findings") or []
    anchors: list[dict[str, Any]] = []
    if (
        recall.get("status") == "found" and recall.get("answerability") == "sufficient"
        and recall.get("insufficient_evidence") is False and not recall.get("fact_limit")
        and "fact_guidance" not in recall["answering_hints"] and verified_reply_original(page)
    ):
        for item in page:
            reply = verified_reply_original([item])
            if reply is None or len(item["statement"]) > max_text_chars or len(reply["statement"]) > min(2000, max_text_chars):
                continue
            anchor = {key: value for key, value in item.items() if key != "timeline"}
            anchors.append({**anchor, "conversation_context": [reply]})
    return {**recall, "summary": "", "structured_results": [], "asset_refs": [], "findings": anchors}


def reviewed_recall_page(
    recall: dict[str, Any], *, max_items: int, max_text_chars: int,
) -> dict[str, Any]:
    """Limit answer context to bound originals without changing the search page."""
    hints = recall.get("answering_hints")
    if isinstance(hints, dict) and hints.get("dialogue_target") == "reply":
        return _reply_page(recall, max_text_chars=max_text_chars)
    if not isinstance(hints, dict) or "fact_guidance" not in hints:
        return recall

    # A duplicate ID cannot become unambiguous through clipping or aggregation.
    page = [item for item in recall.get("findings") or [] if isinstance(item, dict)]
    counts = Counter(item["memory_ref"] for item in page if isinstance(item.get("memory_ref"), str))
    visible = [
        item for item in aggregate_by_statement(page[:max_items])
        if isinstance(item.get("memory_ref"), str) and counts[item["memory_ref"]] == 1
    ]
    guidance = delivered_fact_guidance(recall, visible, max_text_chars=max_text_chars)
    assert guidance is not None
    refs = {fact["memory_ref"] for fact in guidance.facts}
    # Keep full statements and their provenance. A related turn, timeline excerpt
    # or attachment from another event is not evidence for this particular fact.
    findings = [
        {key: value for key, value in item.items() if key not in {"conversation_context", "timeline"}}
        for item in page if isinstance(item.get("memory_ref"), str) and item["memory_ref"] in refs
    ]
    assets = [
        item for item in recall.get("asset_refs") or []
        if isinstance(item, dict) and isinstance(item.get("event_id"), str) and item["event_id"] in refs
    ]
    return {
        **recall, "findings": findings, "asset_refs": assets, "structured_results": [],
        "answering_hints": {**hints, "fact_guidance": guidance.model_hints()},
    }
