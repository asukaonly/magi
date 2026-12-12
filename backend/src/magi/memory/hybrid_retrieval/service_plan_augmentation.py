"""Primary plan augmentation helpers for hybrid retrieval service queries."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from .intent_time import parse_raw_time_range
from .models import (
    L1Conditions,
    L2Conditions,
    LayerQueryPlan,
    RetrievalPayload,
    RetrievalQuery,
    TimeRange,
)
from .recorded_value import recorded_value
from .service_policy import plan_signature


class HybridRetrievalPlanAugmentationMixin:
    """Add deterministic evidence plans around primary intent-decider plans."""

    @staticmethod
    def _plan_signature(plan: Any) -> tuple[str, str, bool]:
        """Build a stable identity for a layer query plan."""
        return plan_signature(plan)

    def _augment_primary_plans(
        self,
        primary_plans: list[LayerQueryPlan],
        *,
        request: RetrievalQuery,
        payload: RetrievalPayload,
        time_range: TimeRange | None = None,
    ) -> list[LayerQueryPlan]:
        """Add service-level evidence plans for semantic affinity queries when needed."""
        resolved_time_range = _resolved_augmentation_time_range(
            primary_plans,
            request=request,
            time_range=time_range,
        )
        _apply_request_constraints(
            primary_plans,
            request=request,
            time_range=resolved_time_range,
        )
        seen_signatures = {self._plan_signature(plan) for plan in primary_plans}
        augmented_plans = list(primary_plans)
        if self._add_joint_l1_evidence_plans(
            primary_plans=primary_plans,
            augmented_plans=augmented_plans,
            seen_signatures=seen_signatures,
            request=request,
        ):
            payload.trace["joint_l1_affinity_evidence"] = True

        if self._ensure_l1_plan(
            augmented_plans,
            request=request,
            time_range=resolved_time_range,
        ):
            payload.trace["l1_always_injected"] = True

        if self._inject_temporal_l2_plan(
            augmented_plans,
            request=request,
            time_range=resolved_time_range,
        ):
            payload.trace["l2_temporal_injected"] = True

        if (payload.trace.get("recall_shape") or {}).get("operation") == "latest_observation":
            value = recorded_value(request.query)
            if value:
                plan = _base_l1_plan(replace(request, query=value.query_terms()), time_range=resolved_time_range)
                if self._plan_signature(plan) not in seen_signatures:
                    augmented_plans.append(plan)
        return augmented_plans

    def _add_joint_l1_evidence_plans(
        self,
        *,
        primary_plans: list[LayerQueryPlan],
        augmented_plans: list[LayerQueryPlan],
        seen_signatures: set[tuple[str, str, bool]],
        request: RetrievalQuery,
    ) -> bool:
        added_plan = False
        for plan in primary_plans:
            joint_l1_plan = self._build_joint_l1_evidence_plan(plan, request=request)
            if joint_l1_plan is None:
                continue
            signature = self._plan_signature(joint_l1_plan)
            if signature in seen_signatures:
                continue
            augmented_plans.append(joint_l1_plan)
            seen_signatures.add(signature)
            added_plan = True
        return added_plan

    @staticmethod
    def _ensure_l1_plan(
        augmented_plans: list[LayerQueryPlan],
        *,
        request: RetrievalQuery,
        time_range: TimeRange | None,
    ) -> bool:
        if any(plan.layer == "L1" for plan in augmented_plans):
            return False
        augmented_plans.append(_base_l1_plan(request, time_range=time_range))
        return True

    @staticmethod
    def _inject_temporal_l2_plan(
        augmented_plans: list[LayerQueryPlan],
        *,
        request: RetrievalQuery,
        time_range: TimeRange | None,
    ) -> bool:
        if any(plan.layer == "L2" for plan in augmented_plans):
            return False
        if time_range is None:
            return False
        augmented_plans.append(_temporal_l2_plan(request, time_range=time_range))
        return True

    @staticmethod
    def _build_joint_l1_evidence_plan(
        plan: LayerQueryPlan,
        *,
        request: RetrievalQuery,
    ) -> LayerQueryPlan | None:
        """Build an auxiliary L1 evidence plan for time-bounded interaction affinity queries."""
        if plan.layer != "L2" or not isinstance(plan.conditions, L2Conditions):
            return None

        semantic_frame = plan.conditions.semantic_frame
        if semantic_frame is None:
            return None
        if semantic_frame.query_family != "affinity":
            return None
        if not any(constraint.scope == "interaction" for constraint in semantic_frame.constraints):
            return None
        if plan.time_range is None or (plan.time_range.start is None and plan.time_range.end is None):
            return None

        return LayerQueryPlan(
            layer="L1",
            conditions=L1Conditions(
                content_query=request.query,
                source_filters=request.source_filters or None,
                domain_filters=request.domain_filters or None,
                context_scope=dict(request.context_scope or {}),
                limit=request.limit,
            ),
            time_range=plan.time_range,
            is_fallback=False,
        )


def _base_l1_plan(
    request: RetrievalQuery,
    *,
    time_range: TimeRange | None,
) -> LayerQueryPlan:
    return LayerQueryPlan(
        layer="L1",
        conditions=L1Conditions(
            content_query=request.query,
            source_filters=request.source_filters or None,
            domain_filters=request.domain_filters or None,
            context_scope=dict(request.context_scope or {}),
            limit=request.limit,
        ),
        time_range=time_range,
        is_fallback=False,
    )


def _apply_request_constraints(
    plans: list[LayerQueryPlan],
    *,
    request: RetrievalQuery,
    time_range: TimeRange | None,
) -> None:
    """Apply caller-owned time and correction scope to every primary plan."""
    for plan in plans:
        if plan.time_range is None:
            plan.time_range = time_range
        if isinstance(plan.conditions, (L1Conditions, L2Conditions)):
            plan.conditions.context_scope = dict(request.context_scope or {})


def _temporal_l2_plan(
    request: RetrievalQuery,
    *,
    time_range: TimeRange | None,
) -> LayerQueryPlan:
    l2_conditions = L2Conditions(
        content_query=request.query,
        context_scope=dict(request.context_scope or {}),
        include_tom_snapshot=True,
        include_relationships=True,
        include_assertions=True,
    )
    return LayerQueryPlan(
        layer="L2",
        conditions=l2_conditions,
        time_range=time_range,
        is_fallback=False,
    )


def _resolved_augmentation_time_range(
    primary_plans: list[LayerQueryPlan],
    *,
    request: RetrievalQuery,
    time_range: TimeRange | None,
) -> TimeRange | None:
    if time_range is not None:
        return time_range
    for plan in primary_plans:
        if plan.time_range is not None:
            return plan.time_range
    if request.time_range:
        return parse_raw_time_range(request.time_range)
    return None


__all__ = ["HybridRetrievalPlanAugmentationMixin"]
