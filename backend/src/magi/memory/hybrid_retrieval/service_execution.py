"""Execution path orchestration for hybrid retrieval service queries."""

from __future__ import annotations

import logging
from typing import Any, Optional, Protocol, cast

from ...core.operation_timing import measure
from ...utils.diagnostic_logging import full_content_logging_enabled
from ..answer_support import requested_fact
from .evidence_selection import is_single_fact
from .handlers import L1Handler, L2Handler, L3Handler, L4Handler
from .grounding_filter import GroundingFilter
from .retained_scope import current_retained_scope
from .models import (
    IntentDeciderInput, IntentDecision, RetrievalConfig, RetrievalPayload, RetrievalQuery, TimeRange,
)
from .service_backstops import HybridRetrievalBackstopMixin
from .service_plan_augmentation import HybridRetrievalPlanAugmentationMixin
from .service_plan_execution import execute_layer_plan
from .service_policy import count_payload_results, intent_purpose, needs_question_expansion, rule_backstop_reason
from .service_query_expansion import HybridRetrievalQueryExpansionMixin

logger = logging.getLogger(__name__)

_execute_plan = execute_layer_plan


def _can_omit_redundant_expansion(
    request: RetrievalQuery, decision: IntentDecision, payload: RetrievalPayload, config: RetrievalConfig,
) -> bool:
    """Limit coverage checks to automatic, ordinary original-record browsing."""
    if intent_purpose(request) != "browse_originals":
        return False
    mode = decision.query_mode
    shape = decision.recall_shape
    if mode == "exact_fact":
        # A mode alone cannot distinguish a search term from a request for proof.
        if (decision.source != "llm" or shape.desired_coverage != "sample"
                or payload.trace.get("assertion_semantic_incomplete")
                or any(plan.get("status") != "ok" for plan in payload.trace.get("plan_executions", []))):
            return False
    elif mode != "event_stream":
        return False
    return (
        len(payload.l1_events) == 1 and count_payload_results(payload) == 1
        and not payload.l0_workbench and not payload.structured_results
        and config.fallback_trigger_threshold <= 1 and not config.confidence_fallback_enabled
        and not payload.trace.get("indexical_resolved")
        and not decision.planned_day
        and shape.operation == "search" and shape.desired_coverage != "exhaustive"
        and shape.time_basis == "recorded" and shape.freshness == "retained"
        and shape.required_fields == ("content",)
        and rule_backstop_reason(query=request.query, payload=payload, decision_source=decision.source) is None
    )


class _HybridRetrievalExecutionHost(Protocol):
    _memory: Any
    _config: RetrievalConfig
    _llm_provider_bridge: Any
    _intent_decider: Any
    _grounding_filter: GroundingFilter
    _l1: L1Handler | None
    _l2: L2Handler | None
    _l3: L3Handler | None
    _l4: L4Handler | None

    async def _govern_l1_candidates(
        self, payload: RetrievalPayload, *, request: RetrievalQuery, mode_plan: Any,
    ) -> None: ...

    async def _apply_post_processing(
        self,
        payload: RetrievalPayload,
        *,
        request: RetrievalQuery,
        mode_plan: Any = None,
    ) -> RetrievalPayload: ...

    async def _supplement_activity_summary(
        self,
        *,
        request: RetrievalQuery,
        payload: RetrievalPayload,
        time_range: TimeRange | None,
    ) -> None: ...


async def _archives_empty(host: _HybridRetrievalExecutionHost) -> bool:
    """Expansion can change the winning score even without introducing new IDs."""
    archives = getattr(host._memory, "archives", None)
    if archives is None:
        return True
    try:
        return await archives.is_empty() is True
    except Exception as exc:
        logger.debug("Cannot establish archive coverage: %s", type(exc).__name__)
        return False


class HybridRetrievalExecutionMixin(
    HybridRetrievalPlanAugmentationMixin,
    HybridRetrievalQueryExpansionMixin,
    HybridRetrievalBackstopMixin,
):
    """Coordinate primary retrieval execution, expansion, backstops, and post-processing."""

    async def _execute_query(
        self,
        request: RetrievalQuery,
        decision: IntentDecision,
        intent_input: IntentDeciderInput,
        payload: RetrievalPayload,
        *,
        effective_l1: Optional[L1Handler] = None,
        mode_plan: Any = None,
    ) -> RetrievalPayload:
        """Inner query execution."""
        host = cast(_HybridRetrievalExecutionHost, self)
        l1 = effective_l1 if effective_l1 is not None else host._l1

        primary_plans = self._prepare_primary_plans(
            decision,
            request=request,
            payload=payload,
        )
        await measure("plans", self._execute_primary_plans(primary_plans, payload, l1=l1, request=request))
        payload.trace["query_expansion_status"] = "skipped"
        requirement = None
        if (host._config.query_expansion_enabled and getattr(decision, "source", None) != "rule_fast_path"
                and l1 is not None and not request.include_conversation
                and is_single_fact(request.query, payload)):
            requirement = requested_fact(request.query, payload.trace)
        check_evidence = requirement is not None or (
            host._config.query_expansion_enabled and l1 is not None
            and needs_question_expansion(request, decision, payload)
        )
        if not check_evidence:
            await measure("expansion", self._maybe_run_query_expansion(host, decision, request, payload, l1=l1))
        await measure("backstops", self._run_retrieval_backstops(
            decision,
            intent_input,
            payload,
            l1=l1,
            request=request,
            primary_plans=primary_plans,
        ))
        await measure("archive", self._maybe_supplement_cold_archives(
            decision,
            request=request,
            payload=payload,
            l1=l1,
        ))
        if scope := current_retained_scope():
            if scope.verify_derivatives:
                payload = await scope.restrict_verified(payload, memory=host._memory, request=request)
            else:
                payload = scope.restrict(payload)
        else:
            await self._maybe_supplement_activity_summary(host, decision, mode_plan, request, payload)
        prior_ids: set[str] = set()
        if (decision.planned_day and l1 is not None and mode_plan
                and mode_plan.mode in {"exact_fact", "current_state", "cross_session"}):
            candidates = await measure("plan_mentions", l1.prior_plan_candidates(request, decision))
            prior_ids = {row["event_id"] for row in candidates}
            payload.l1_events[:0] = candidates
        await host._govern_l1_candidates(payload, request=request, mode_plan=mode_plan)
        if check_evidence and l1 is not None:
            await measure("expansion", self._expand_missing_evidence(
                request=request, payload=payload, requirement=requirement, decision=decision,
                primary_plans=primary_plans, l1=l1, mode_plan=mode_plan,
            ))
        if prior_ids and any(row.get("event_id") in prior_ids for row in payload.l1_events):
            # Review before any evidence bundle or reducer can publish a prior date match.
            payload.trace["planned_for_day"] = decision.planned_day
            payload = await measure("grounding", host._grounding_filter.apply(payload, request))
            verified = payload.trace.get("grounding_filter", {}).get("applied") is True
            payload.l1_events = [
                {**row, "evidence_semantics": "stated_plan"} if row.get("event_id") in prior_ids else row
                for row in payload.l1_events
                if verified or row.get("event_id") not in prior_ids
            ]
        return await measure("fusion", host._apply_post_processing(payload, request=request, mode_plan=mode_plan))

    def _prepare_primary_plans(
        self,
        decision: Any,
        *,
        request: RetrievalQuery,
        payload: RetrievalPayload,
    ) -> list[Any]:
        primary_plans = self._augment_primary_plans(
            [p for p in decision.plans if not p.is_fallback],
            request=request,
            payload=payload,
            time_range=decision.time_range,
        )
        log_content = full_content_logging_enabled()
        plan_summaries = [
            (p.layer, p.is_fallback, (getattr(p.conditions, "content_query", "") or "")[:60])
            if log_content else (p.layer, p.is_fallback)
            for p in primary_plans
        ]
        logger.debug(
            "Primary plans prepared | plan_count=%d layers=%s",
            len(primary_plans),
            plan_summaries,
        )
        return primary_plans

    async def _execute_primary_plans(
        self,
        primary_plans: list[Any],
        payload: RetrievalPayload,
        *,
        l1: L1Handler | None,
        request: RetrievalQuery,
    ) -> None:
        await self._execute_and_merge_plans(
            primary_plans,
            payload,
            l1=l1,
            request=request,
            label="Primary plan",
        )

    async def _maybe_run_query_expansion(
        self,
        host: _HybridRetrievalExecutionHost,
        decision: Any,
        request: RetrievalQuery,
        payload: RetrievalPayload,
        *,
        l1: L1Handler | None,
    ) -> None:
        if not host._config.query_expansion_enabled:
            payload.trace["query_expansion_skipped"] = "disabled"
            return
        if getattr(decision, "source", None) == "rule_fast_path":
            payload.trace["query_expansion_skipped"] = "rule_fast_path"
            return

        precomputed = list(getattr(decision, "expanded_queries", None) or [])
        if precomputed:
            max_expansions = max(1, int(host._config.query_expansion_max_expansions))
            await self._run_query_expansion(
                original_query=request.query,
                request=request,
                payload=payload,
                time_range=decision.time_range,
                l1=l1,
                precomputed_queries=precomputed[:max_expansions],
            )
            return

        if getattr(decision, "source", None) == "llm" and (
            len(payload.l1_events) >= 3 or len(payload.l2_relationships) >= 3
        ):
            payload.trace["query_expansion_skipped"] = "merged_intent_sufficient"
            return

        if not host._llm_provider_bridge:
            payload.trace["query_expansion_skipped"] = "unavailable"
            return
        if (
            l1 is not None
            and _can_omit_redundant_expansion(request, decision, payload, host._config)
            and await l1.covers_literal_scope(request, decision.time_range, payload.l1_events)
            and await _archives_empty(host)
        ):
            payload.trace["query_expansion_skipped"] = "literal_scope_covered"
            return
        await self._run_query_expansion(
            original_query=request.query,
            request=request,
            payload=payload,
            time_range=decision.time_range,
            l1=l1,
        )

    async def _run_retrieval_backstops(
        self,
        decision: Any,
        intent_input: IntentDeciderInput,
        payload: RetrievalPayload,
        *,
        l1: L1Handler | None,
        request: RetrievalQuery,
        primary_plans: list[Any],
    ) -> None:
        await self._run_backstops(
            request,
            decision,
            intent_input,
            payload,
            l1=l1,
            primary_plans=primary_plans,
        )
        await self._run_fallback_if_needed(
            decision,
            payload,
            l1=l1,
            request=request,
        )

    async def _maybe_supplement_activity_summary(
        self,
        host: _HybridRetrievalExecutionHost,
        decision: Any,
        mode_plan: Any,
        request: RetrievalQuery,
        payload: RetrievalPayload,
    ) -> None:
        if (
            mode_plan is not None
            and mode_plan.mode == "activity_summary"
            and host._l3 is not None
            and request.summary_categories
        ):
            await host._supplement_activity_summary(
                request=request,
                payload=payload,
                time_range=decision.time_range,
            )


__all__ = ["HybridRetrievalExecutionMixin"]
