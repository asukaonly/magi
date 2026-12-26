"""Query expansion helpers for hybrid retrieval service queries."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import re
import logging
from typing import Optional, cast, Any

from ..answer_support import FactSupport
from .handlers import L1Handler
from .models import L1Conditions, LayerQueryPlan, RetrievalConfig, RetrievalPayload, RetrievalQuery, TimeRange
from .service_plan_execution import execute_layer_plan

logger = logging.getLogger(__name__)


def _expansion_timeout(config: RetrievalConfig, request: RetrievalQuery) -> float:
    return config.interactive_expansion_timeout_seconds if request.interactive_search else config.query_expansion_timeout_seconds


def _record_gain(payload: RetrievalPayload, prior_ids: set[str], results: list[dict[str, Any]]) -> None:
    """Count distinct additional originals, never duplicate ranking contributions."""
    added = {row["event_id"] for row in results if row.get("event_id")} - prior_ids
    payload.trace["query_expansion_added"] = len(added)
    if payload.trace.get("query_expansion_status") == "success" and not added:
        payload.trace["query_expansion_status"] = "no_gain"


class HybridRetrievalQueryExpansionMixin:
    """Generate expanded query variants and run additional L1 evidence plans."""

    async def _expand_missing_evidence(
        self, *, request: RetrievalQuery, payload: RetrievalPayload, requirement: FactSupport | None,
        decision: Any, primary_plans: list[LayerQueryPlan], l1: L1Handler, mode_plan: Any,
    ) -> None:
        """Try at most one bounded round, never sending candidate contents to the expander."""
        host = cast(Any, self)
        if requirement and any(requirement.assess(row) == "direct" for row in payload.l1_events[:request.limit]):
            payload.trace["query_expansion_skipped"] = "direct_evidence"
            return
        precomputed = list(getattr(decision, "expanded_queries", None) or [])
        if not precomputed and host._llm_provider_bridge is None:
            payload.trace["query_expansion_skipped"] = "unavailable"
            return
        plan = next((p for p in primary_plans if isinstance(p.conditions, L1Conditions)), None)
        if plan is None:
            payload.trace["query_expansion_skipped"] = "no_scoped_plan"
            return
        original = plan.conditions
        assert isinstance(original, L1Conditions)

        def restricted(planned: list[str] | None, requested: list[str]) -> list[str] | None:
            if not requested:
                return planned
            return [value for value in requested if not planned or value in planned]

        sources = restricted(original.source_filters, request.source_filters)
        domains = restricted(original.domain_filters, request.domain_filters)
        if (request.source_filters and not sources) or (request.domain_filters and not domains):
            payload.trace["query_expansion_skipped"] = "incompatible_filters"
            return
        scoped = replace(original, source_filters=sources, domain_filters=domains,
                         context_scope=dict(request.context_scope))
        field = requirement.field.name if requirement and requirement.field else "subject and detail"
        extra = RetrievalPayload()

        async def retrieve() -> None:
            await self._run_query_expansion(
                original_query=request.query, request=request, payload=extra,
                time_range=plan.time_range or decision.time_range, l1=l1,
                precomputed_queries=precomputed or None, missing_field=field, conditions=scoped,
            )
            if extra.l1_events:
                await host._govern_l1_candidates(extra, request=request, mode_plan=mode_plan)

        try:
            await asyncio.wait_for(retrieve(), timeout=_expansion_timeout(host._config, request))
        except asyncio.TimeoutError:
            payload.trace["query_expansion_status"] = "timeout"
            return
        payload.trace.update(extra.trace)
        _record_gain(payload, {row["event_id"] for row in payload.l1_events if row.get("event_id")}, extra.l1_events)
        if not extra.l1_events:
            return
        payload.trace["query_expansion_eligible"] = len(extra.l1_events)
        for key in ("dialogue_excluded", "l1_egress_privacy_dropped_count", "l1_correction_governance_dropped_count"):
            if extra.trace.get(key):
                payload.trace[key] = payload.trace.get(key, 0) + extra.trace[key]
        payload.trace["l1_before_fusion"] = len(payload.l1_events) + len(extra.l1_events)
        payload.l1_events.extend(extra.l1_events)

    async def _run_query_expansion(
        self,
        *,
        original_query: str,
        request: RetrievalQuery,
        payload: RetrievalPayload,
        time_range: Optional[TimeRange] = None,
        l1: Optional[L1Handler] = None,
        precomputed_queries: Optional[list[str]] = None,
        missing_field: str | None = None,
        conditions: L1Conditions | None = None,
    ) -> None:
        """Generate expanded query variants and run additional L1 plans."""
        host = cast(Any, self)
        effective_l1 = l1 if l1 is not None else host._l1

        if precomputed_queries is not None:
            expanded_queries = [q.strip() for q in precomputed_queries if isinstance(q, str) and q.strip()]
            payload.trace["query_expansion_source"] = "merged_intent"
            payload.trace["query_expansion_status"] = "success"
        else:
            from .query_expander import QueryExpander

            expander = QueryExpander(
                host._llm_provider_bridge,
                timeout_seconds=_expansion_timeout(host._config, request),
                max_expansions=host._config.query_expansion_max_expansions,
            )
            expansion = await expander.expand(original_query, missing_field=missing_field)
            expanded_queries = list(expansion.queries)
            payload.trace["query_expansion_source"] = "standalone_expander"
            payload.trace["query_expansion_status"] = expansion.status
        seen = {" ".join(original_query.casefold().split())}
        numbers = set(re.findall(r"\d+", original_query))
        unique: list[str] = []
        for candidate in expanded_queries:
            normalized = " ".join(candidate.split())
            if not normalized or len(normalized) > 512 or normalized.casefold() in seen:
                continue
            if missing_field and not numbers.issuperset(re.findall(r"\d+", normalized)):
                continue
            seen.add(normalized.casefold())
            unique.append(normalized)
        expanded_queries = unique[:max(0, min(5, host._config.query_expansion_max_expansions))]
        payload.trace["query_expansion_count"] = len(expanded_queries)
        if not expanded_queries:
            _record_gain(payload, set(), [])
            return

        expansion_plans = [
            LayerQueryPlan(
                layer="L1",
                conditions=replace(conditions, content_query=eq) if conditions else L1Conditions(
                    content_query=eq,
                    source_filters=request.source_filters or None,
                    domain_filters=request.domain_filters or None,
                    context_scope=dict(request.context_scope or {}),
                    limit=request.limit,
                ),
                time_range=time_range,
                is_fallback=False,
            )
            for eq in expanded_queries
        ]
        expansion_results = await asyncio.gather(
            *[
                execute_layer_plan(
                    plan,
                    l1=effective_l1,
                    l2=host._l2,
                    l3=host._l3,
                    l4=host._l4,
                    session_id=request.session_id,
                    user_id=request.user_id,
                )
                for plan in expansion_plans
            ],
            return_exceptions=True,
        )
        prior = len(payload.l1_events)
        prior_ids = {row["event_id"] for row in payload.l1_events if row.get("event_id")}
        for plan, result in zip(expansion_plans, expansion_results, strict=True):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, Exception):
                payload.trace["query_expansion_status"] = "error"
                logger.warning("Query expansion plan failed: %s", type(result).__name__)
                continue
            host._merge_result(payload, plan.layer, result)
        _record_gain(payload, prior_ids, payload.l1_events[prior:])


__all__ = ["HybridRetrievalQueryExpansionMixin"]
