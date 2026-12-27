"""Bind model-selected factual details to retained originals and the released page."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .answer_support import FactLimit, FactSupport, fact_parts, is_fact_question, original_sentences, requested_fact
from .evidence.recall import requests_conversation

if TYPE_CHECKING:
    from .hybrid_retrieval.models import RetrievalQuery

_LIST = re.compile(r"最新|最早|第一次|最后一次|所有|每次|每一|几次|多少次|列出|\b(?:latest|earliest|every|all|enumerate|list|how often|history of)\b", re.I)
_RELATIONS = {
    "direct": ("direct", ""),
    "possible": ("conditional", "identity_uncertain"),
    "plan": ("contextual", "outcome_unconfirmed"),
    "context": ("contextual", "detail_missing"),
    "ambiguous": ("contextual", "conflicting_records"),
}
_OUTCOME = re.compile(
    r"实际|最终|真的去了|亲自|参加了|到场|出席|去了哪|买了|取到了|"
    r"\b(?:actually|ended up|attended|went to|did (?:i|we) (?:buy|attend|visit|pay|collect|use))\b", re.I,
)
_PLAN = re.compile(
    r"预约|日历|预定|预订|计划|拟定|安排|如果|原定|待确认|"
    r"\b(?:appointment|planned|scheduled|would|if|intended|booking|reservation|tentative)\b", re.I,
)


def review_question(request: RetrievalQuery, trace: dict[str, Any]) -> str | None:
    """Keep the user's question for verification even if a tool rewrites the search."""
    shape = trace.get("recall_shape") or {}
    if (
        not request.for_finding_projection or request.read_event_id or request.include_conversation
        or shape.get("operation", "search") != "search" or shape.get("desired_coverage") == "exhaustive"
        or shape.get("freshness") == "current" or trace.get("indexical_resolved")
        or requests_conversation(request.query)
    ):
        return None
    original = (request.exclude_user_text or "").strip()
    query = original if is_fact_question(original) else request.query.strip()
    if len(query) > 512 or not is_fact_question(query) or requests_conversation(query) or _LIST.search(query):
        return None
    return query


def bind_details(
    response: dict[str, Any], events: list[dict[str, Any]], *, content_cap: int,
) -> dict[str, Any]:
    """Keep offsets and fixed labels only. A short literal must identify one complete sentence."""
    claims, complete = response.get("support"), response.get("complete")
    if not isinstance(claims, list) or len(claims) > 6 or type(complete) is not bool:
        return {}
    details: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    for position, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        index, value, relation = claim.get("idx"), claim.get("value"), claim.get("relation")
        if type(index) is not int or not 1 <= index <= len(events):
            continue
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 240:
            continue
        if not isinstance(relation, str) or relation not in _RELATIONS:
            continue
        event = events[index - 1]
        key, text = event.get("event_id"), str(event.get("content") or "")
        if not isinstance(key, str) or not key or len(text) > content_cap:
            continue
        value = value.strip()
        matches = [(a, b) for a, b in original_sentences(text) if value in text[a:b]]
        if len(matches) != 1:
            continue
        start, end = matches[0]
        if end - start > 480:
            continue
        offset = text.index(value, start, end)
        if text.find(value, offset + 1, end) >= 0:
            continue
        key_span = (key, offset, offset + len(value))
        if key_span in seen:
            continue
        seen.add(key_span)
        detail = {
            "position": position,
            "ref": key, "sentence": [start, end], "value": [offset, offset + len(value)], "relation": relation,
        }
        details.append(detail)
    return {"details": details, "complete": complete and bool(details) and len(details) == len(claims)}


def _visible_fact(
    detail: dict[str, Any], item: dict[str, Any], event: dict[str, Any],
    question: str, requirement: FactSupport | None,
) -> dict[str, str] | None:
    ref = item.get("memory_ref")
    if (
        not isinstance(ref, str) or not ref
        or item.get("kind") != "event" or item.get("status") in {"conflicted", "contradicted"}
        or event.get("correction_status") == "later_corrected" or item.get("correction_status") == "later_corrected"
        or item.get("truncated") or (requirement and requirement.named_ids is not None and ref not in requirement.named_ids)
    ):
        return None
    text = str(event.get("content") or "")
    start, end = detail["sentence"]
    a, b = detail["value"]
    quote = text[start:end]
    if (start, end) not in original_sentences(text) or not start <= a < b <= end:
        return None
    if not quote or quote not in str(item.get("statement") or ""):
        return None
    support, limit = _RELATIONS[detail["relation"]]
    if _OUTCOME.search(question) and ("calendar" in str(event.get("source") or "").lower() or _PLAN.search(quote)):
        support, limit = _RELATIONS["plan"]
    elif detail["relation"] in ("direct", "ambiguous") and requirement:
        issue = requirement.check_detail(quote, text[a:b])
        if issue:
            support, limit = _RELATIONS[issue]
    return {"memory_ref": ref, "quote": quote, "support": support, "limitation": limit}


@dataclass(frozen=True, slots=True)
class FactAssessment:
    """One bound page supplies both the execution limit and the answer guidance."""

    strategy: str
    facts: list[dict[str, str]]
    missing: list[str]
    limit: FactLimit | None

    def hints(self) -> dict[str, Any]:
        return {"strategy": self.strategy, "facts": self.facts, "missing": self.missing}


def assess_fact_page(
    query: str, trace: dict[str, Any], findings: list[dict[str, Any]], *,
    events: list[dict[str, Any]], order: bool = False,
) -> FactAssessment | None:
    """Rebind after filtering and pagination. A partial answer retains independent facts."""
    review = trace.get("fact_verification") or {}
    if "details" not in review or any(item.get("kind") == "source_record" for item in findings):
        return None
    parts = fact_parts(query)
    multiple = len(parts) > 1 and all(is_fact_question(part) for part in parts)
    requirements = [requested_fact(part, trace) for part in parts] if multiple else [requested_fact(query, trace)]
    by_id = {event["event_id"]: event for event in events if event.get("event_id")}
    visible = {item["memory_ref"]: item for item in findings if item.get("memory_ref")}
    facts = []
    selected: dict[tuple[str, str], set[str]] = {}
    for detail in review["details"]:
        ref = detail["ref"]
        if ref in visible and ref in by_id:
            requirement = requirements[min(detail["position"], len(requirements) - 1)]
            fact = _visible_fact(detail, visible[ref], by_id[ref], query, requirement)
            if fact:
                facts.append(fact)
                start, end = detail["value"]
                literal = str(by_id[ref]["content"])[start:end]
                selected.setdefault((ref, fact["quote"]), set()).add(literal)
    # A single requested property cannot take two incompatible direct values.
    # Preserve both originals for clarification without privileging rank.
    if not multiple and requirements[0] and (requirements[0].field or requirements[0].attribute):
        direct = [fact for fact in facts if fact["support"] == "direct"]
        literals = {
            value for fact in direct for value in selected[(fact["memory_ref"], fact["quote"])]
        }
        if len(literals) > 1 and len({fact["quote"] for fact in direct}) > 1:
            for fact in direct:
                fact.update(support="contextual", limitation="conflicting_records")
    facts = [fact for i, fact in enumerate(facts) if fact not in facts[:i]]
    # The literal is a reading aid. It must never turn two words from a
    # single sentence into two independent pieces of supporting evidence.
    for fact in facts:
        values = selected[(fact["memory_ref"], fact["quote"])]
        if fact["support"] == "direct" and not fact["limitation"] and len(values) == 1:
            fact["value"] = next(iter(values))
    supported = len(facts)
    refs = [fact["memory_ref"] for fact in facts]
    if order and refs:
        findings.sort(key=lambda item: refs.index(item["memory_ref"]) if item.get("memory_ref") in refs else len(refs))
        for i, item in enumerate(findings):
            if "_rank" in item:
                item["_rank"] = i
    gaps = list(dict.fromkeys(fact["limitation"] for fact in facts if fact["limitation"]))
    if not facts:
        return FactAssessment("abstain", [], ["no_reliable_evidence"], FactLimit.ATTRIBUTE)
    if (supported < len(review["details"]) or (multiple and supported < len(parts))
            or (not review.get("complete") and not gaps)):
        gaps.append("other_requested_detail")
    # An ambiguity label alone is not a reason to interrupt a task. Require
    # opposing literals on distinct originals for a single unresolved detail.
    if (
        not multiple and gaps == ["conflicting_records"] and len(facts) == len(set(refs)) > 1
        and all(len(values) == 1 for values in selected.values())
        and len({value for values in selected.values() for value in values}) > 1
    ):
        for fact in facts:
            fact.update(support="contextual", limitation="conflicting_records")
            fact.pop("value", None)
        return FactAssessment("clarify", facts, gaps, FactLimit.CONFLICT)
    if "conflicting_records" in gaps or ("identity_uncertain" in gaps and len(set(refs)) > 1):
        strategy = "clarify"
    else:
        strategy = "qualify" if gaps else "answer"
    return FactAssessment(strategy, facts, gaps, FactLimit.CONDITIONAL if gaps else None)
