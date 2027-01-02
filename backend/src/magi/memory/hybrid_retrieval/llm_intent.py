"""LLM refinement contract for hybrid retrieval intent decisions."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Set
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from ...config.models import ThinkingDepth
from magi.llm.error_classifier import LLMErrorKind, classify_exception
from magi.llm.output_limit import OutputLimitReached

from .assertion_query import assertion_query_catalog
from .evidence_routing import classes_from_focus
from .mode_registry import VALID_MODES
from .recall_shape import DialogueTarget, RecallShape, dialogue_target, parse_recall_shape
from .query_temporal import QueryTemporalJudgment
from .l2_intent import _parse_semantic_frame, enrich_l2_conditions
from .model_egress import prepare_model_prompt
from .models import (
    IntentDeciderInput,
    IntentDecision,
    IntentFailureReason,
    L2Conditions,
    L2SemanticFrame,
)

EvidenceFocus = Literal["declared", "observed", "both"]
_VALID_EVIDENCE_FOCI: frozenset[str] = frozenset(("declared", "observed", "both"))

logger = logging.getLogger(__name__)

_LLM_SYSTEM_PROMPT = """\
Describe the requested memory lookup in JSON. Respect negations, conditions, query_mode_hint, titles and comparisons.

query_mode: event_stream (records), exact_fact (specific answer), current_state (latest known state), episode_recall (past event), experience_recall (personal experience), temporal_compare (compare periods), summary (synthesis), strategy (reusable guidance), activity_summary (activity over time), cross_session (across chats), or null.
recall_shape: {"domain_hint":"photo|browser|music|mail|calendar|notes|unknown","operation":"search|existence|count|enumerate|aggregate|latest_observation","filter":{"by":"location|domain|track|artist|album","value":"verbatim name"} or null,"time_basis":"recorded|planned_for"}.
Use one filter only if it defines the entire scope besides time (photo location, browser domain, music track, artist or album). Null for multiple conditions, exclusions, paths, comparisons, unclear roles or unnamed values.
Use latest_observation with retained exact_fact for ONE latest record or reading, no implicit time window. Lists use enumerate, totals count, calculations aggregate. Identify the source to read, not a quoted operation, topic or write destination. Use unknown for ordinary recall. Inside recall_shape, freshness=current only for live changes or present mailbox labels/thread state, otherwise retained. provider_hint/account_hint only if explicit. search_query: short literal phrase in the user's language without vendor operators. required_fields: content, labels (unread), thread (replies), attachments (metadata), attachment_content (read attachment).
Use planned_for with exact_fact only for WHEN the user's stated plans were meant to happen. A plan mentioned in chat alone has domain_hint=unknown. Use recorded for when something was said or happened, source/calendar lookups, suggestions or uncertain scope. Include the requested date in query_temporal.
Optional recall_shape.dialogue: {"target":"exchange|reply","request":"verbatim request outside quotes","topic":"verbatim identifying detail"}. Only to retrieve what the user asked or said to this assistant (exchange) or what this assistant replied (reply). Omit topic for an unspecified previous message. Omit dialogue for facts, activities or plans even if learned in chat, translations, hypothetical or rejected requests, and correspondence with others.

content_query: concise same-language phrase preserving names, titles and both comparison candidates. expanded_queries: 0–2 faithful variants. relation_intent: English first-hop relation, e.g. "works with", or null. hop2_target_type: person|place|media|software|topic only via an intermediate identity ("my colleague's boss"). evidence_focus for self: declared for stated facts/preferences, observed for behavior, both for mixed, otherwise null.

semantic_frame: {"query_family":"affinity|relationship|profile|activity|lookup","subject_scope":"self|explicit|multi|none","subject_mentions":[],"object_mentions":[],"relation_direction":"unknown|outgoing|incoming|both","relation_shape":"single_fact|shared_fact|between_people|comparison|two_hop|unknown","answer_kind":"creator|place|topic|person|software|media|unknown","assertion_query":{"predicates":["registered name"],"value_scope":"any|constrained"},"constraints":[{"scope":"target|interaction","facet":"platform|located_in|category","raw_value":"literal name"}]}.
Mentions: explicit literal names only, never IDs or unknown answers. In "A's opinion of B", A is subject and B object. Common facts use multi/shared_fact. Self needs no name. A creator on a platform or venue in a city has a target constraint, unlike an action there.
Keep assertion_query inside semantic_frame for requested fact slots only. "Where does Lin live?" asks for residence, not name. Preferences use affinity with LIKES, DISLIKES or INTERESTED_IN as requested. Use any only if every current value of those slots would answer; music preferences constrain LIKES.

query_temporal: {"kind":"none"} if unbounded (including names, generic recency, exclusions or comparisons), null if unclear or unrepresentable. Cite the user's whole restriction verbatim in raw_expression, never a translation.
The length of an activity or appointment does not bound the search. An elapsed search interval ending now is {kind:"rolling_window",raw_expression,unit:minute|hour|day|week,count:positive integer}. Convert the entire duration into one integral amount. One and a half hours is 90 minutes. N days is N×24 hours.
Use {kind:"calendar",raw_expression,mode:during|as_of|since|before|after,expression} for a named civil period. A relative_period offset selects ONE calendar period at that distance, not a duration. Omit boundary for during, otherwise include boundary:start|end. Calendar operands:
{kind:"absolute",unit:day|month|year,year,month for day/month,day for day}; {kind:"relative_period",unit:day|week|month|year,offset}; {kind:"weekday",week_offset,weekday:0..6} (Mon=0); {kind:"month_window",year OR year_offset,start_month,month_count}. Use whole civil periods for relative_period; no rolling months, disjoint periods, timestamps or invented timezones. The host owns the clock and caller ranges.
Omit unneeded fields. Return one JSON object only."""
_LLM_SYSTEM_PROMPT += "\nRegistered assertion predicates (predicate: fact slot):\n" + json.dumps(
    assertion_query_catalog(), ensure_ascii=False, sort_keys=True,
)


_BROWSE_HINT = """\
Purpose: browse_originals. A search term or title alone asks for matching records. Preserve explicit questions."""


@dataclass(frozen=True, slots=True)
class IntentFallback:
    """Use the rule plan. A policy skip carries no model failure."""

    reason: IntentFailureReason | None


@dataclass
class LLMRefinement:
    """Query-only interpretation. Source permissions and layer plans belong to the host."""

    query_mode: str | None = None
    recall_shape: RecallShape = field(default_factory=RecallShape)
    dialogue: DialogueTarget | None = None
    query_temporal: QueryTemporalJudgment | None = None
    content_query: str = ""
    expanded_queries: list[str] = field(default_factory=list)
    relation_intent: Optional[str] = None
    hop2_target_type: Optional[str] = None
    evidence_focus: Optional[EvidenceFocus] = None
    semantic_frame: Optional[L2SemanticFrame] = None


def _response_dict(raw: str) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("LLM intent decider returned invalid JSON")
        return None
    return data if isinstance(data, dict) else None


def _parse_expanded_queries(
    value: Any,
    *,
    content_query: str,
    max_expansions: int = 2,
) -> list[str]:
    if not isinstance(value, list):
        return []
    seen = {content_query.strip().lower()} if content_query.strip() else set()
    expanded: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned or len(cleaned) > 160:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        expanded.append(cleaned)
        if len(expanded) >= max_expansions:
            break
    return expanded


def _parse_valid_string(value: Any, valid_values: Set[str]) -> Optional[str]:
    return str(value) if isinstance(value, str) and value in valid_values else None


def _parse_optional_string(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    normalized = str(value).strip()
    return normalized or None


def _parse_evidence_focus(value: Any) -> Optional[EvidenceFocus]:
    if isinstance(value, str) and value in _VALID_EVIDENCE_FOCI:
        return value  # type: ignore[return-value]
    return None


class LLMIntentDecider:
    """LLM-based retrieval refinement.

    The existing query-only model request supplies typed semantic intent. The
    host preserves caller constraints, builds plans, and owns all execution.
    """

    def __init__(self, provider_bridge: Any, *, timeout_seconds: float = 3.0):
        self._bridge = provider_bridge
        self._timeout = timeout_seconds

    async def evaluate(self, inp: IntentDeciderInput) -> LLMRefinement | IntentFallback:
        """Request a query-only refinement and report unusable calls without their content."""
        prompt_lines = [f"user query: {inp.query}"]
        if inp.purpose == "browse_originals":
            prompt_lines.append(_BROWSE_HINT)
        if inp.query_mode_hint:
            prompt_lines.append(f"query_mode_hint: {inp.query_mode_hint}")
        if inp.source_filters:
            prompt_lines.append(
                f"source_filters_hint: {json.dumps(inp.source_filters, ensure_ascii=False)}"
            )
        if inp.domain_filters:
            prompt_lines.append(
                f"domain_filters_hint: {json.dumps(inp.domain_filters, ensure_ascii=False)}"
            )
        user_prompt = prepare_model_prompt(self._bridge, "\n".join(prompt_lines))
        if user_prompt is None:
            return IntentFallback(None)
        t0 = time.monotonic()
        try:
            raw = await self._bridge.chat(
                system_prompt=_LLM_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_prompt}],
                max_tokens=768,
                temperature=0.3,
                thinking_depth=ThinkingDepth.NONE,
                json_mode=True,
                cache_system=True,
                timeout_seconds=self._timeout,
                event_context={
                    "request_kind": "memory:hybrid_retrieval_intent",
                    "agent_id": "memory:hybrid_retrieval",
                    "prompt_cache_scope": "magi-retrieval-intent-v1",
                },
            )
            result = self._parse_response(raw, query=inp.query) or IntentFallback("invalid_output")
        except OutputLimitReached:
            result = IntentFallback("output_limit")
        except Exception as exc:
            timed_out = classify_exception(exc).kind == LLMErrorKind.TIMEOUT
            result = IntentFallback("timeout" if timed_out else "error")
        logger.log(
            logging.WARNING if isinstance(result, IntentFallback) else logging.INFO,
            "LLM intent decider status=%s purpose=%s elapsed_ms=%.1f timeout=%s prompt_len=%d",
            result.reason if isinstance(result, IntentFallback) else "success", inp.purpose,
            (time.monotonic() - t0) * 1000, self._timeout, len(user_prompt),
        )
        return result

    @staticmethod
    def _parse_response(raw: str, *, query: str) -> LLMRefinement | None:
        data = _response_dict(raw)
        if not data:
            return None
        content_query = _parse_optional_string(data.get("content_query")) or ""
        refinement = LLMRefinement(
            query_mode=_parse_valid_string(data.get("query_mode"), VALID_MODES),
            dialogue=dialogue_target(data.get("recall_shape"), query),
            recall_shape=parse_recall_shape(data.get("recall_shape")),
            query_temporal=QueryTemporalJudgment.from_dict(data.get("query_temporal")),
            content_query=content_query,
            expanded_queries=_parse_expanded_queries(data.get("expanded_queries"), content_query=content_query),
            relation_intent=_parse_optional_string(data.get("relation_intent")),
            hop2_target_type=_parse_optional_string(data.get("hop2_target_type")),
            evidence_focus=_parse_evidence_focus(data.get("evidence_focus")),
            semantic_frame=_parse_semantic_frame(data.get("semantic_frame")),
        )
        return refinement if refinement != LLMRefinement() else None

    def apply(
        self,
        *,
        rule_decision: IntentDecision,
        refinement: LLMRefinement,
    ) -> IntentDecision:
        """Apply search wording and typed L2 roles without changing host scope."""
        for plan in rule_decision.plans:
            conditions = plan.conditions
            if refinement.content_query:
                if isinstance(conditions, L2Conditions) and not conditions.original_query:
                    conditions.original_query = conditions.content_query
                conditions.content_query = refinement.content_query
            if isinstance(conditions, L2Conditions):
                conditions.relation_intent = refinement.relation_intent
                conditions.hop2_target_type = refinement.hop2_target_type
                conditions.semantic_frame = refinement.semantic_frame
                enrich_l2_conditions(conditions)
                _apply_l2_evidence_refinement(conditions, refinement)

        rule_decision.dialogue = refinement.dialogue
        # A transcript cannot be a provider operation or an assertion.
        rule_decision.recall_shape = RecallShape() if refinement.dialogue else refinement.recall_shape
        rule_decision.expanded_queries = list(refinement.expanded_queries)
        rule_decision.source = "llm"
        return rule_decision


def _apply_l2_evidence_refinement(conditions: L2Conditions, refinement: LLMRefinement) -> None:
    if conditions.allowed_evidence_classes is not None:
        return
    focused = classes_from_focus(refinement.evidence_focus)
    if focused is not None:
        conditions.allowed_evidence_classes = focused
        conditions.evidence_focus_source = "llm"
        return
