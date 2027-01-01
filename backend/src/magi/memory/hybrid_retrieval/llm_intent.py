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
Return one JSON object describing the requested memory lookup. It never chooses layers or permissions. Respect negations, conditions, caller query_mode_hint, quoted titles and comparisons.

query_mode: event_stream (records), exact_fact (specific answer), current_state (present state), episode_recall (past event), experience_recall (experience), temporal_compare (compare periods), summary (synthesis), strategy (reusable guidance), activity_summary (activity over time), cross_session (across chats), or null.
recall_shape: {"domain_hint":"photo|browser|music|mail|calendar|notes|unknown","operation":"search|existence|count|enumerate|aggregate|latest_observation","filter":{"by":"location|domain|track|artist|album","value":"verbatim name"} or null,"time_basis":"recorded|planned_for"}.
For exhaustive requests use a single filter only if it fully defines the request besides time (photo location, browser domain, music track, artist or album). Use null for multiple conditions, exclusions, page paths, comparisons, unclear roles or unnamed values. Always include top-level query_temporal, using {"kind":"none"} for no restriction.
Use latest_observation for one most recent recorded event or value, including the last reading. Use retained exact_fact without an implicit time window. Use enumerate for lists, count for counts and aggregate for calculations. Comparisons, titles and the newest of several requested items do not ask for a single latest value. Mark freshness=current only for live changes or present mailbox labels/thread state; historical content is retained. domain_hint identifies the source of evidence the user wants to read. Use unknown for ordinary recall, topics and output destinations. A source to write to is not a source to search. provider_hint/account_hint only when explicit. search_query is a short literal phrase in the user's language, without vendor operators. required_fields: content, labels (unread), thread (replies), attachments (metadata), attachment_content (read attachment). Quoting a source/operation does not request it. Coverage is a request, never proof.
Inside recall_shape always give time_basis=recorded|planned_for. Use planned_for with exact_fact when the requested date is WHEN the user's own stated plans were meant to happen, even if they mentioned them earlier. A plan mentioned in conversation alone has domain_hint=unknown. Use recorded for when something was said or happened, source-only/calendar lookups, suggestions, or uncertain scope. Keep the requested date in query_temporal.
Optional recall_shape.dialogue: {"target":"exchange|reply","request":"verbatim words asking for the transcript","topic":"verbatim identifying detail"}. Only for retrieving what the user asked or said to this assistant (exchange), or what this assistant replied to the user (reply). Copy request from outside quotes. Omit topic for a generic reference to an unspecified previous message. Omit dialogue for ordinary facts, activities or plans even if learned in chat, translations, hypothetical or rejected requests, and correspondence with others.

content_query: concise same-language retrieval phrase. Keep names, quoted titles and both comparison candidates. expanded_queries: 0–2 faithful variants. relation_intent: English first-hop relation phrase, e.g. "works with", or null. hop2_target_type: person|place|media|software|topic ONLY when an intermediate identity must be resolved, including exact facts ("my colleague's boss"). evidence_focus for self: declared for stated facts/preferences, observed for recorded behavior, both for mixed; otherwise null.

semantic_frame is the sole source of entity roles. Fields:
query_family=affinity|relationship|profile|activity|lookup; subject_scope=self|explicit|multi|none; subject_mode=self|single|multi|none; relation_direction=unknown|outgoing|incoming|both; relation_shape=single_fact|shared_fact|between_people|comparison|two_hop|unknown; answer_kind=creator|place|topic|person|software|media|unknown.
subject_mentions, object_mentions, entity_mentions: lists of literal names, no guesses. "A's opinion of B" puts A in subjects, B in objects; common facts use multi/shared_fact; direct self questions use self. Unknown answer targets are not named subjects. constraints: list of {scope:target|interaction, facet:platform|located_in|category, raw_value:string}; preserve whether the target or the interaction is constrained.
assertion_query inside semantic_frame: {predicates:[registered names],value_scope:any|constrained} or null. Select the requested answer slot, never a known subject identifier. "Where does Lin live?" asks for residence, not name. LIKES and DISLIKES differ. Use any only if every current value of those slots would answer; music preferences constrain LIKES.

query_temporal: null for unclear/unrepresentable restrictions, {"kind":"none"} for no restriction, including dates in names, excluded dates or comparisons that would lose one side if filtered. For a single requested restriction copy an exact contiguous raw_expression. Rolling: {kind:"rolling_window",raw_expression,unit:minute|hour|day|week,count:positive integer}; N days is N×24 hours. Calendar: {kind:"calendar",raw_expression,mode:during|as_of|since|before|after,expression}; omit boundary for during, otherwise include boundary:start|end. Calendar operands:
{kind:"absolute",unit:day|month|year,year,month for day/month,day for day}; {kind:"relative_period",unit:day|week|month|year,offset}; {kind:"weekday",week_offset,weekday:0..6} (Mon=0); {kind:"month_window",year OR year_offset,start_month,month_count}. Use whole civil periods for relative_period; no rolling months, disjoint periods, timestamps or invented timezones. The host owns the clock and caller ranges.
Omit unneeded fields. Output JSON only."""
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
