"""Bind semantic judgments to the originals on a particular recall page."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from .evidence.recall import requests_conversation
from .fact_literals import literal_span

if TYPE_CHECKING:
    from .hybrid_retrieval.models import RetrievalQuery

CONDITIONAL_GUIDANCE = (
    "If a record is a plausible match, quote its relevant detail and name the source as a possibility. "
    "Say what remains uncertain and ask whether this is the intended event. Do not assert the match."
)


class FactLimit(str, Enum):
    """Limits on a host assertion, independent of ranking and search coverage."""

    UNREVIEWED = "unreviewed_fact"
    SUBJECT = "unconfirmed_fact_subject"
    ATTRIBUTE = "unconfirmed_fact_attribute"
    CONDITIONAL = "conditional_fact_support"
    CONFLICT = "conflicting_fact_values"

    def project(self, hints: dict[str, Any]) -> str:
        """Expose one position on the released page, without promoting a search hit."""
        hints.update(can_claim_total=False, must_not_claim_absence=True)
        hints.pop("subject_evidence_unconfirmed", None)
        if self is FactLimit.UNREVIEWED:
            hints.pop("prefer_direct_findings", None)
            return ""
        hints["prefer_direct_findings"] = False
        if self is FactLimit.SUBJECT:
            hints["subject_evidence_unconfirmed"] = True
            return "The records do not establish a fact about the requested subject."
        if self is FactLimit.CONFLICT:
            return "The originals give competing values. Ask which record applies before using either value."
        if self is FactLimit.CONDITIONAL:
            return CONDITIONAL_GUIDANCE
        return "The records do not establish the requested detail."


_RELATIONS = {
    "direct": ("direct", ""),
    "possible": ("conditional", "identity_uncertain"),
    "plan": ("contextual", "outcome_unconfirmed"),
    "context": ("contextual", "detail_missing"),
    "ambiguous": ("contextual", "conflicting_records"),
}


def needs_fact_review(request: RetrievalQuery, trace: dict[str, Any]) -> bool:
    """Limit semantic review to bounded searches for retained originals."""
    shape = trace.get("recall_shape") or {}
    return (
        request.for_finding_projection and not request.read_event_id and not request.include_conversation
        and shape.get("operation", "search") == "search" and shape.get("desired_coverage") != "exhaustive"
        and shape.get("freshness") != "current" and not trace.get("indexical_resolved")
        and not trace.get("planned_for_day") and not requests_conversation(request.query)
        and not (request.exclude_user_text and requests_conversation(request.exclude_user_text))
    )


def review_question(request: RetrievalQuery, trace: dict[str, Any]) -> str | None:
    """Use the entire bounded task, even when the search itself uses keywords."""
    query = (request.exclude_user_text or request.query).strip()
    return query if 0 < len(query) <= 512 and needs_fact_review(request, trace) else None


def _revision(event: dict[str, Any]) -> str:
    return sha256(str(event.get("content") or "").encode()).hexdigest()


def bind_details(
    response: dict[str, Any], events: list[dict[str, Any]], *, content_cap: int,
) -> dict[str, Any]:
    """Keep references, ranges and classifications only. Invalid claims cannot complete a review."""
    claims, complete, usable = response.get("support"), response.get("complete"), response.get("usable")
    if not isinstance(claims, list) or len(claims) > 6 or type(complete) is not bool or type(usable) is not bool:
        return {}
    details: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    slots: set[int] = set()
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        index, slot, relation = claim.get("idx"), claim.get("slot"), claim.get("relation")
        value, kind = claim.get("value"), claim.get("format")
        if type(index) is not int or not 1 <= index <= len(events) or type(slot) is not int or not 1 <= slot <= 6:
            continue
        if not isinstance(relation, str) or relation not in _RELATIONS:
            continue
        if not isinstance(value, str) or not isinstance(kind, str):
            continue
        event = events[index - 1]
        key, text = event.get("event_id"), event.get("content")
        if not isinstance(key, str) or not key or not isinstance(text, str) or len(text) > content_cap:
            continue
        span = literal_span(text, value, kind)
        if span is None:
            continue
        start, end, a, b = span
        if (key, a, b) in seen:
            continue
        slots.add(slot)
        seen.add((key, a, b))
        details.append({
            "slot": slot, "ref": key, "revision": _revision(event),
            "sentence": [start, end], "value": [a, b], "relation": relation,
        })
    complete = complete and bool(details) and len(details) == len(claims) and slots == set(range(1, len(slots) + 1))
    return {
        "details": details, "complete": complete,
        "usable": complete and usable and len(details) == 1 and details[0]["relation"] == "direct"
        and all(len(str(row.get("content") or "")) <= content_cap for row in events),
    }


@dataclass(frozen=True, slots=True)
class FactAssessment:
    """One bound page supplies both the execution limit and the answer guidance."""

    strategy: str
    facts: list[dict[str, str]]
    missing: list[str]
    limit: FactLimit | None
    usable: bool = False

    def hints(self) -> dict[str, Any]:
        return {"strategy": self.strategy, "facts": self.facts, "missing": self.missing, "usable": self.usable}


def assess_recall(
    request: RetrievalQuery, trace: dict[str, Any], findings: list[dict[str, Any]], *,
    events: list[dict[str, Any]], order: bool = False,
) -> FactAssessment | None:
    """Apply one evidence policy before paging and after the final release."""
    if not findings or not needs_fact_review(request, trace):
        return None
    assessment = assess_fact_page(trace, findings, events=events, order=order)
    if assessment or any(row.get("kind") != "event" for row in findings):
        return assessment
    by_id = {row["event_id"]: row for row in events if row.get("event_id")}
    if all(
        any(source.get("correction_status") in ("later_corrected", "unknown")
            or source.get("status") in ("conflicted", "contradicted")
            for source in (row, by_id.get(row.get("memory_ref"), {})))
        for row in findings
    ):
        return FactAssessment("abstain", [], ["historical_only"], FactLimit.ATTRIBUTE)
    return FactAssessment("unreviewed", [], [], FactLimit.UNREVIEWED)


def assess_fact_page(
    trace: dict[str, Any], findings: list[dict[str, Any]], *,
    events: list[dict[str, Any]], order: bool = False,
) -> FactAssessment | None:
    """Rebind after filtering and pagination. Keep distinct requested details independent."""
    review = trace.get("fact_verification") or {}
    if "details" not in review or any(item.get("kind") == "source_record" for item in findings):
        return None
    named = trace.get("named_fact_subject_event_ids")
    by_id = {event["event_id"]: event for event in events if event.get("event_id")}
    visible = {item["memory_ref"]: item for item in findings if item.get("memory_ref")}
    event_counts = Counter(event.get("event_id") for event in events)
    page_counts = Counter(item.get("memory_ref") for item in findings)
    facts: list[dict[str, str]] = []
    alternatives: dict[int, list[dict[str, str]]] = defaultdict(list)
    for detail in review["details"]:
        ref = detail["ref"]
        if event_counts[ref] != 1 or page_counts[ref] != 1 or (named is not None and ref not in named):
            continue
        item, event = visible[ref], by_id[ref]
        if (
            item.get("kind") != "event" or item.get("truncated") or detail["revision"] != _revision(event)
            or any(row.get("status") in {"conflicted", "contradicted"}
                   or row.get("correction_status") in {"later_corrected", "unknown"} for row in (event, item))
        ):
            continue
        text = event["content"]
        start, end = detail["sentence"]
        a, b = detail["value"]
        if text.strip() != item.get("statement") or not 0 <= start <= a < b <= end <= len(text):
            continue
        support, limit = _RELATIONS[detail["relation"]]
        fact = {"memory_ref": ref, "quote": text[start:end], "support": support, "limitation": limit}
        if detail["relation"] in {"direct", "ambiguous"}:
            fact["value"] = text[a:b]
            alternatives[detail["slot"]].append(fact)
        facts.append(fact)
    if not facts:
        return FactAssessment("abstain", [], ["no_reliable_evidence"], FactLimit.ATTRIBUTE)

    conflict = False
    for candidates in alternatives.values():
        if len({f["value"] for f in candidates}) > 1:
            for fact in candidates:
                fact.update(support="contextual", limitation="conflicting_records")
            conflict = len({f["memory_ref"] for f in candidates}) == len(candidates) == len(review["details"])
    for fact in facts:
        if fact["limitation"]:
            fact.pop("value", None)
    if order:
        refs = [fact["memory_ref"] for fact in facts]
        findings.sort(key=lambda item: refs.index(item["memory_ref"]) if item.get("memory_ref") in refs else len(refs))
        for i, item in enumerate(findings):
            if "_rank" in item:
                item["_rank"] = i
    gaps = list(dict.fromkeys(fact["limitation"] for fact in facts if fact["limitation"]))
    if len(facts) < len(review["details"]) or (not review.get("complete") and not gaps):
        gaps.append("other_requested_detail")
    if conflict:
        return FactAssessment("clarify", facts, gaps, FactLimit.CONFLICT)
    if gaps:
        clarify = "conflicting_records" in gaps or ("identity_uncertain" in gaps and len({f["memory_ref"] for f in facts}) > 1)
        return FactAssessment("clarify" if clarify else "qualify", facts, gaps, FactLimit.CONDITIONAL)
    return FactAssessment("answer", facts, [], None, review["usable"])
