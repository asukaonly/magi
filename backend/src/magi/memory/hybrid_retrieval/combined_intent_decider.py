"""Combined rule and LLM intent decider for hybrid memory retrieval."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from typing import Any, Optional

from magi.utils.calendar_timezone import local_calendar_timezone_id

from .explicit_intent import supported_browse_time, unquoted_text
from .query_temporal import planned_day, resolve_query_temporal
from .intent_evaluation import EvaluationRecord, compute_diff
from .llm_intent import IntentFallback, LLMIntentDecider, LLMRefinement
from .models import IntentDeciderInput, IntentDecision, IntentFailureReason
from .mode_registry import VALID_MODES
from .rule_intent_decider import RuleBasedIntentDecider

logger = logging.getLogger(__name__)


class IntentDecider:
    """Build a constrained retrieval plan from model intent or caller-supplied scope alone."""

    def __init__(
        self,
        *,
        rule_engine: RuleBasedIntentDecider,
        llm_decider: Optional[LLMIntentDecider] = None,
        llm_enabled: bool = True,
        shadow_eval_enabled: bool = True,
        eval_callback: Optional[Any] = None,
    ):
        self._rule_engine = rule_engine
        self._llm_decider = llm_decider
        self._llm_enabled = llm_enabled and llm_decider is not None
        self._shadow_eval_enabled = shadow_eval_enabled
        self._eval_callback = eval_callback
        self._background_tasks: set[asyncio.Task[None]] = set()

    async def decide(self, inp: IntentDeciderInput) -> IntentDecision:
        """Produce final intent decision: typed semantic intent + host-owned routing."""
        query_anchor = time.time() if inp.reference_utc is None else inp.reference_utc
        query_timezone = local_calendar_timezone_id() if inp.reference_utc is None else "UTC"
        rule_decision = self._rule_engine.evaluate(inp)
        llm_refinement: Optional[LLMRefinement] = None
        llm_latency_ms: Optional[float] = None
        llm_error: IntentFailureReason | None = None

        if self._llm_enabled and self._llm_decider is not None:
            started_at = time.monotonic()
            try:
                result = await self._llm_decider.evaluate(inp)
                if isinstance(result, IntentFallback):
                    llm_error = result.reason
                else:
                    llm_refinement = result
            except Exception as exc:
                llm_error = "error"
                logger.warning("LLM intent decider failed type=%s", type(exc).__name__)
            llm_latency_ms = (time.monotonic() - started_at) * 1000

        if llm_refinement is not None and self._llm_decider is not None:
            resolved_input = inp
            if inp.query_mode_hint is None and llm_refinement.query_mode in VALID_MODES:
                resolved_input = replace(inp, query_mode_hint=llm_refinement.query_mode)
            routed_decision = self._rule_engine.evaluate(resolved_input, dialogue=bool(llm_refinement.dialogue))
            final_decision = self._llm_decider.apply(
                rule_decision=routed_decision,
                refinement=llm_refinement,
            )
            # Caller data remains authoritative, even when invalid or empty.
            time_range = rule_decision.time_range
            if inp.raw_time_range is None:
                temporal = llm_refinement.query_temporal
                if inp.searches_originals:
                    temporal = supported_browse_time(temporal)
                time_range = resolve_query_temporal(
                    temporal,
                    query=unquoted_text(inp.query),
                    anchor_timestamp=query_anchor,
                    timezone_id=query_timezone,
                )
                if final_decision.recall_shape.time_basis == "planned_for":
                    final_decision.planned_day = planned_day(
                        temporal, time_range, timezone_id=query_timezone,
                    )
            # An unresolved restriction must never turn into an all-history total.
            if final_decision.recall_shape.filter and time_range is None and (
                inp.raw_time_range is not None
                or llm_refinement.query_temporal is None
                or llm_refinement.query_temporal.kind != "none"
            ):
                final_decision.recall_shape = replace(final_decision.recall_shape, filter=None)
            final_decision.time_range = time_range
            for plan in final_decision.plans:
                plan.time_range = time_range
            decision_source = "llm"
        else:
            final_decision = rule_decision
            decision_source = "rule_fallback"

        final_decision.source = decision_source
        final_decision.degraded_reason = llm_error

        if self._shadow_eval_enabled and self._eval_callback is not None:
            refinement_applied, diff_summary = compute_diff(rule_decision, llm_refinement, final_decision=final_decision)
            record = EvaluationRecord(
                query=inp.query,
                user_id=inp.user_id,
                session_id=inp.session_id,
                rule_decision=rule_decision,
                llm_refinement=llm_refinement,
                final_decision=final_decision,
                decision_source=decision_source,
                llm_latency_ms=llm_latency_ms,
                llm_error=llm_error,
                refinement_applied=refinement_applied,
                diff_summary=diff_summary,
            )
            task = asyncio.create_task(self._safe_log(record))
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

        return final_decision

    async def _safe_log(self, record: EvaluationRecord) -> None:
        """Log evaluation, swallowing errors."""
        if self._eval_callback is None:
            return
        try:
            await self._eval_callback(record)
        except Exception:
            logger.debug("Shadow eval logging error", exc_info=True)


__all__ = ["IntentDecider"]
