"""LLM refinement contract for hybrid retrieval intent decisions."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Set
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Optional

from ...config.models import ThinkingDepth
from magi.llm.error_classifier import LLMErrorKind, classify_exception
from magi.llm.output_limit import OutputLimitReached

from .answerability import (
    extract_comparison_spans,
    extract_query_tokens,
    extract_quoted_spans,
)
from .assertion_query import assertion_query_catalog
from .evidence_routing import classes_from_focus
from .explicit_intent import supports_latest_observation
from .mode_registry import VALID_MODES
from .recall_shape import RecallShape, parse_recall_shape
from .query_temporal import QueryTemporalJudgment
from .l2_intent import (
    _VALID_PREDICATE_FAMILIES,
    _VALID_SUBJECT_HINTS,
    _parse_semantic_frame,
    enrich_l2_conditions,
    mentions_from_semantic_frame,
    predicate_family_from_query_family,
    subject_hint_from_semantic_frame,
)
from .model_egress import prepare_model_prompt
from .models import (
    IntentDeciderInput,
    IntentDecision,
    IntentFailureReason,
    L1Conditions,
    L2Conditions,
    L2SemanticFrame,
    L3Conditions,
    L4Conditions,
)

EvidenceFocus = Literal["declared", "observed", "both"]
_VALID_EVIDENCE_FOCI: frozenset[str] = frozenset(("declared", "observed", "both"))

logger = logging.getLogger(__name__)

_LLM_SYSTEM_PROMPT = """\
Return one JSON object describing the requested memory lookup. It never chooses layers or permissions. Respect negations, conditions, caller query_mode_hint, quoted titles and comparisons.

query_mode: event_stream (records), exact_fact (specific answer), current_state (present state), episode_recall (past event), experience_recall (experience), temporal_compare (compare periods), summary (synthesis), strategy (reusable guidance), activity_summary (activity over time), cross_session (across chats), or null.
recall_shape: domain_hint=photo|browser|music|mail|calendar|notes|unknown and operation=search|existence|count|enumerate|aggregate|latest_observation. Latest recorded subject/property is retained exact_fact with no implicit window. Mark freshness=current only for live changes or present mailbox labels/thread state; historical content is retained. A requested mail provider implies mail. provider_hint/account_hint only when explicit. search_query is a short literal phrase in the user's language, without vendor operators. required_fields: content, labels (unread), thread (replies), attachments (metadata), attachment_content (read attachment). Quoting a source/operation does not request it. Coverage is a request, never proof.
Inside recall_shape always give time_basis=recorded|planned_for. Use planned_for with exact_fact when the requested date is WHEN the user's own stated plans were meant to happen, even if they mentioned them earlier. A plan mentioned in conversation alone has domain_hint=unknown. Use recorded for when something was said or happened, source-only/calendar lookups, suggestions, or uncertain scope. Keep the requested date in query_temporal.

content_query: concise same-language retrieval phrase. Keep names, quoted titles and both comparison candidates. expanded_queries: 0–2 faithful variants. relation_intent: English first-hop relation phrase, e.g. "works with", or null. hop2_target_type: person|place|media|software|topic ONLY when an intermediate identity must be resolved, including exact facts ("my colleague's boss"). evidence_focus for self: declared for stated facts/preferences, observed for recorded behavior, both for mixed; otherwise null.

semantic_frame is the sole source of entity roles. Fields:
query_family=affinity|relationship|profile|activity|lookup; subject_scope=self|explicit|multi|none; subject_mode=self|single|multi|none; relation_direction=unknown|outgoing|incoming|both; relation_shape=single_fact|shared_fact|between_people|comparison|two_hop|unknown; answer_kind=creator|place|topic|person|software|media|unknown.
subject_mentions, object_mentions, entity_mentions: lists of literal names, no guesses. "A's opinion of B" puts A in subjects, B in objects; common facts use multi/shared_fact; direct self questions use self. Unknown answer targets are not named subjects. constraints: list of {scope:target|interaction, facet:platform|located_in|category, raw_value:string}; preserve whether the target or the interaction is constrained.
assertion_query inside semantic_frame: {predicates:[registered names],value_scope:any|constrained} or null. Select the requested answer slot, never a known subject identifier. "Where does Lin live?" asks for residence, not name. LIKES and DISLIKES differ. Use any only if every current value of those slots would answer; music preferences constrain LIKES. Omit duplicate top-level entities/subject_hint/predicate_family.

query_temporal: null for unclear/unrepresentable restrictions, {"kind":"none"} for no restriction, including rejected or quoted dates and current-state questions. For a single requested restriction copy an exact contiguous raw_expression. Rolling: {kind:"rolling_window",raw_expression,unit:minute|hour|day|week,count:positive integer}; N days is N×24 hours. Calendar: {kind:"calendar",raw_expression,mode:during|as_of|since|before|after,expression}; omit boundary for during, otherwise include boundary:start|end. Calendar operands:
{kind:"absolute",unit:day|month|year,year,month for day/month,day for day}; {kind:"relative_period",unit:day|week|month|year,offset}; {kind:"weekday",week_offset,weekday:0..6} (Mon=0); {kind:"month_window",year OR year_offset,start_month,month_count}. Use whole civil periods for relative_period; no rolling months, disjoint periods, timestamps or invented timezones. The host owns the clock and caller ranges.
reasoning: one short sentence. Use null for uncertain fields. Output JSON only."""
_LLM_SYSTEM_PROMPT += "\nRegistered assertion predicates (predicate: fact slot):\n" + json.dumps(
    assertion_query_catalog(), ensure_ascii=False, sort_keys=True,
)


_BROWSE_HINT = """\
Purpose: browse_originals. A bare name, phrase or title means search for matching records.
Respect explicit questions. Only for latest_observation, add an observation object
with subject, property and recency copied from distinct spans of the query.
Do not infer recency from a title or a superlative."""


@dataclass(frozen=True, slots=True)
class IntentFallback:
    """Use the rule plan. A policy skip carries no model failure."""

    reason: IntentFailureReason | None


@dataclass
class LLMRefinement:
    """Flat retrieval-refinement object produced by :class:`LLMIntentDecider`.

    The host maps typed query intent to plans. Fields are optional and applied
    selectively per layer (e.g. ``entities`` and ``semantic_frame`` only
    affect L2 plans).
    """

    query_mode: str | None = None
    recall_shape: RecallShape = field(default_factory=RecallShape)
    query_temporal: QueryTemporalJudgment | None = None
    content_query: str = ""
    expanded_queries: list[str] = field(default_factory=list)
    entities: Optional[list[str]] = None
    subject_hint: Optional[str] = None
    predicate_family: Optional[str] = None
    relation_intent: Optional[str] = None
    hop2_target_type: Optional[str] = None
    evidence_focus: Optional[EvidenceFocus] = None
    semantic_frame: Optional[L2SemanticFrame] = None
    reasoning: str = ""


@dataclass(frozen=True)
class _SemanticRefinement:
    entities: list[str]
    subject_hint: str | None
    predicate_family: str | None


@dataclass(frozen=True)
class _ParsedLLMIntentFields:
    query_mode: str | None
    recall_shape: RecallShape
    query_temporal: QueryTemporalJudgment | None
    content_query: str
    expanded_queries: list[str]
    entities: Optional[list[str]]
    subject_hint: Optional[str]
    predicate_family: Optional[str]
    relation_intent: Optional[str]
    hop2_target_type: Optional[str]
    evidence_focus: Optional[EvidenceFocus]
    semantic_frame: Optional[L2SemanticFrame]
    reasoning: str


def _response_dict(raw: str) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("LLM intent decider returned invalid JSON")
        return None
    return data if isinstance(data, dict) else None


def _parse_llm_intent_fields(
    data: dict[str, Any],
    semantic_frame: Optional[L2SemanticFrame],
) -> _ParsedLLMIntentFields:
    entities = _parse_entities(data.get("entities"))
    subject_hint = _parse_valid_string(data.get("subject_hint"), _VALID_SUBJECT_HINTS)
    predicate_family = _parse_valid_string(
        data.get("predicate_family"),
        _VALID_PREDICATE_FAMILIES,
    )

    if entities is None and semantic_frame is not None:
        entities = mentions_from_semantic_frame(semantic_frame) or None
    if subject_hint is None and semantic_frame is not None:
        subject_hint = subject_hint_from_semantic_frame(semantic_frame)
    if predicate_family is None and semantic_frame is not None:
        predicate_family = predicate_family_from_query_family(semantic_frame.query_family)

    content_query = str(data.get("content_query") or "").strip()
    return _ParsedLLMIntentFields(
        query_mode=_parse_valid_string(data.get("query_mode"), VALID_MODES),
        recall_shape=parse_recall_shape(data.get("recall_shape")),
        query_temporal=QueryTemporalJudgment.from_dict(data.get("query_temporal")),
        content_query=content_query,
        expanded_queries=_parse_expanded_queries(
            data.get("expanded_queries"),
            content_query=content_query,
        ),
        entities=entities,
        subject_hint=subject_hint,
        predicate_family=predicate_family,
        relation_intent=_parse_optional_string(data.get("relation_intent")),
        hop2_target_type=_parse_optional_string(data.get("hop2_target_type")),
        evidence_focus=_parse_evidence_focus(data.get("evidence_focus")),
        semantic_frame=semantic_frame,
        reasoning=str(data.get("reasoning") or ""),
    )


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


def _parse_entities(value: Any) -> Optional[list[str]]:
    if not isinstance(value, list):
        return None
    entities = [str(entity) for entity in value if isinstance(entity, (str, int, float))]
    entities = [entity for entity in entities if entity]
    return entities or None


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
            result = self._parse_response(
                raw, browse_query=inp.query if inp.purpose == "browse_originals" else None,
            ) or IntentFallback("invalid_output")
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

    def _parse_response(self, raw: str, *, browse_query: str | None = None) -> LLMRefinement | None:
        """Parse the LLM JSON response into a :class:`LLMRefinement`."""
        data = _response_dict(raw)
        if data is None:
            return None

        semantic_frame = _parse_semantic_frame(data.get("semantic_frame"))
        fields = _parse_llm_intent_fields(data, semantic_frame)

        if not any((
            fields.content_query, fields.expanded_queries, fields.entities, fields.semantic_frame,
            fields.query_mode, fields.recall_shape != RecallShape(),
            fields.query_temporal, fields.subject_hint, fields.predicate_family,
            fields.relation_intent, fields.hop2_target_type, fields.evidence_focus,
        )):
            return None

        shape = fields.recall_shape
        if (
            browse_query is not None and shape.operation == "latest_observation"
            and not supports_latest_observation(browse_query, data.get("observation"))
        ):
            shape = replace(shape, operation="search", desired_coverage="sample")
        return LLMRefinement(
            query_mode=fields.query_mode,
            recall_shape=shape,
            query_temporal=fields.query_temporal,
            content_query=fields.content_query,
            expanded_queries=fields.expanded_queries,
            entities=fields.entities,
            subject_hint=fields.subject_hint,
            predicate_family=fields.predicate_family,
            relation_intent=fields.relation_intent,
            hop2_target_type=fields.hop2_target_type,
            evidence_focus=fields.evidence_focus,
            semantic_frame=fields.semantic_frame,
            reasoning=fields.reasoning,
        )

    def apply(
        self,
        *,
        original_query: str,
        rule_decision: IntentDecision,
        refinement: LLMRefinement,
    ) -> IntentDecision:
        """Apply ``refinement`` onto the rule-routed plans."""
        refined_query = (refinement.content_query or "").strip()
        for plan in rule_decision.plans:
            conditions = plan.conditions
            if plan.layer == "L1" and isinstance(conditions, L1Conditions):
                self._apply_l1_refinement(original_query, refined_query, conditions)
            elif plan.layer == "L2" and isinstance(conditions, L2Conditions):
                self._apply_l2_refinement(original_query, refined_query, refinement, conditions)
            elif plan.layer == "L3" and isinstance(conditions, L3Conditions):
                self._apply_content_query_refinement(refined_query, conditions)
            elif plan.layer == "L4" and isinstance(conditions, L4Conditions):
                self._apply_content_query_refinement(refined_query, conditions)

        rule_decision.recall_shape = refinement.recall_shape
        rule_decision.expanded_queries = list(refinement.expanded_queries)
        rule_decision.reasoning = _merge_reasoning(rule_decision.reasoning, refinement.reasoning)
        rule_decision.source = "llm"
        return rule_decision

    def _apply_l1_refinement(
        self,
        original_query: str,
        refined_query: str,
        conditions: L1Conditions,
    ) -> None:
        conditions.content_query = self._validate_l1_content_query(
            original_query=original_query,
            content_query=refined_query or conditions.content_query,
        )

    def _apply_l2_refinement(
        self,
        original_query: str,
        refined_query: str,
        refinement: LLMRefinement,
        conditions: L2Conditions,
    ) -> None:
        semantic = _derive_semantic_refinement(refinement)
        if refined_query:
            conditions.content_query = refined_query
        if refinement.entities is not None:
            conditions.entities = refinement.entities
        elif semantic.entities:
            conditions.entities = semantic.entities
        if refinement.subject_hint is not None:
            conditions.subject_hint = refinement.subject_hint
        elif semantic.subject_hint is not None:
            conditions.subject_hint = semantic.subject_hint
        if refinement.predicate_family is not None:
            conditions.predicate_family = refinement.predicate_family
        elif semantic.predicate_family is not None:
            conditions.predicate_family = semantic.predicate_family
        if refinement.relation_intent is not None:
            conditions.relation_intent = refinement.relation_intent
        if refinement.hop2_target_type is not None:
            conditions.hop2_target_type = refinement.hop2_target_type
        if refinement.semantic_frame is not None:
            conditions.semantic_frame = refinement.semantic_frame
        enrich_l2_conditions(conditions)
        _apply_l2_evidence_refinement(conditions, refinement)

    @staticmethod
    def _apply_content_query_refinement(
        refined_query: str,
        conditions: L3Conditions | L4Conditions,
    ) -> None:
        if refined_query:
            conditions.content_query = refined_query

    @staticmethod
    def _validate_l1_content_query(*, original_query: str, content_query: str) -> str:
        """Rewrite clearly over-broad L1 queries back to the original user query."""
        normalized_query = str(original_query or "").strip()
        normalized_content_query = str(content_query or "").strip()
        if not normalized_query:
            return normalized_content_query
        if not normalized_content_query:
            return normalized_query

        content_tokens = set(extract_query_tokens(normalized_content_query))
        normalized_content = " ".join(extract_query_tokens(normalized_content_query))

        quoted_spans = extract_quoted_spans(normalized_query)
        if quoted_spans and not any(span and span in normalized_content for span in quoted_spans):
            return normalized_query

        comparison_spans = extract_comparison_spans(normalized_query)
        if comparison_spans:
            has_comparison_coverage = any(
                set(extract_query_tokens(span)).issubset(content_tokens)
                for span in comparison_spans
                if span
            )
            if not has_comparison_coverage:
                return normalized_query

        original_tokens = set(extract_query_tokens(normalized_query))
        if original_tokens:
            prefix_len = 5

            def overlaps_original(token: str) -> bool:
                for original_token in original_tokens:
                    if token == original_token:
                        return True
                    if (
                        len(token) >= prefix_len
                        and len(original_token) >= prefix_len
                        and token[:prefix_len] == original_token[:prefix_len]
                    ):
                        return True
                return False

            novel_count = sum(1 for token in content_tokens if not overlaps_original(token))
            if novel_count > len(original_tokens):
                return normalized_query

        return normalized_content_query


def _derive_semantic_refinement(refinement: LLMRefinement) -> _SemanticRefinement:
    if refinement.semantic_frame is None:
        return _SemanticRefinement(entities=[], subject_hint=None, predicate_family=None)
    return _SemanticRefinement(
        entities=mentions_from_semantic_frame(refinement.semantic_frame) or [],
        subject_hint=subject_hint_from_semantic_frame(refinement.semantic_frame),
        predicate_family=predicate_family_from_query_family(refinement.semantic_frame.query_family),
    )


def _apply_l2_evidence_refinement(conditions: L2Conditions, refinement: LLMRefinement) -> None:
    if conditions.allowed_evidence_classes is not None:
        return
    focused = classes_from_focus(refinement.evidence_focus)
    if focused is not None:
        conditions.allowed_evidence_classes = focused
        conditions.evidence_focus_source = "llm"
        return


def _merge_reasoning(rule_reasoning: str | None, llm_reasoning: str) -> str | None:
    if not llm_reasoning:
        return rule_reasoning
    return f"{rule_reasoning}; llm: {llm_reasoning}" if rule_reasoning else f"llm: {llm_reasoning}"
