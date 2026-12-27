"""Deterministic domain admission for chat facts."""

from __future__ import annotations

from magi.agent.task_agents.common import ExecutionMode, IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import (
    ChatRuntimeContext,
    TraceDisplayMode,
    TurnAdmissionDecision,
    TurnUXPlan,
)
from magi.agent.execution.reasoning import ReasoningPreference
from magi.core.incident_policy import reports_incident
from magi.core.memory_lookup_policy import declines_record_lookup
from magi.events.explicit_memory import explicit_forget_topic, explicit_memory_request

from .record_lookup import asks_own_reply, asks_personal_fact, explicit_record_query


class ChatTurnAdmissionService:
    """Separate domain events from ordinary user turns without semantic routing."""

    def resolve(self, context: ChatRuntimeContext) -> TurnAdmissionDecision:
        kind = _resolve_fact_kind(context)
        if kind is IncomingFactKind.OTHER_FACT:
            return _decision(
                "non_user_fact",
                ExecutionMode.FACT_ONLY,
                "Non-user fact does not start a model-facing run.",
            )
        required_memory_query = None
        verify_personal_fact = False
        payload = context.latest_payload
        incident = isinstance(payload, UserMessagePayload) and reports_incident(payload.content)
        allow_memory_lookup = getattr(context, "recall_feedback", None) is None and not (
            isinstance(payload, UserMessagePayload)
            and (payload.recall_feedback is not None or payload.reply_feedback_scope or declines_record_lookup(payload.content))
        )
        if (
            isinstance(payload, UserMessagePayload)
            and payload.reply_feedback_scope is None
            and not any((payload.skill_invocation, payload.interaction_kind, payload.recall_feedback))
            and (not payload.attachments or payload.record_selection is not None)
        ):
            if not payload.attachments and explicit_memory_request(payload.content) is not None:
                return _decision(
                    "explicit_memory", ExecutionMode.REMEMBER,
                    "The user requested a receipt for an explicit memory.",
                )
            if not payload.attachments and explicit_forget_topic(payload.content) is not None:
                return _decision(
                    "memory_withdrawal", ExecutionMode.FORGET,
                    "The user requested withdrawal of a named personal memory.",
                )
            if (
                allow_memory_lookup and not incident
                and payload.user_id == context.user_id
                and payload.session_id == context.session_id
                and payload.content == context.latest_user_message
            ):
                if payload.record_selection is not None:
                    # A scope is a request to consult those records, not to
                    # replace a composite task with a lookup-only response.
                    verify_personal_fact = payload.source == "api" and bool(payload.turn_id)
                else:
                    required_memory_query = explicit_record_query(payload)
                    verify_personal_fact = required_memory_query is None and (
                        asks_personal_fact(payload) or asks_own_reply(payload)
                    )
        return _decision(
            "unified_agent_run",
            None,
            "Ordinary user turns enter the unified agent loop without classification.",
            reasoning_preference=_reasoning_preference(context),
            required_memory_query=required_memory_query,
            allow_memory_lookup=allow_memory_lookup,
            verify_personal_fact=verify_personal_fact,
            reported_incident=incident,
            ux_plan=TurnUXPlan(trace_display_mode=TraceDisplayMode.COLLAPSIBLE),
        )


def _decision(
    run_kind: str,
    mode: ExecutionMode | None,
    reasoning: str,
    reasoning_preference: ReasoningPreference = ReasoningPreference.AUTO,
    ux_plan: TurnUXPlan | None = None,
    required_memory_query: str | None = None,
    allow_memory_lookup: bool = True,
    verify_personal_fact: bool = False,
    reported_incident: bool = False,
) -> TurnAdmissionDecision:
    return TurnAdmissionDecision(
        run_kind=run_kind,
        execution_mode=mode,
        required_memory_query=required_memory_query,
        allow_memory_lookup=allow_memory_lookup,
        verify_personal_fact=verify_personal_fact,
        reported_incident=reported_incident,
        reasoning=reasoning,
        reasoning_preference=reasoning_preference,
        ux_plan=ux_plan or TurnUXPlan(),
    )


def _reasoning_preference(context: ChatRuntimeContext) -> ReasoningPreference:
    value = str(getattr(context.latest_payload, "reasoning_preference", "") or "").strip()
    if not value:
        return ReasoningPreference.AUTO
    try:
        return ReasoningPreference(value)
    except ValueError:
        return ReasoningPreference.AUTO


def _resolve_fact_kind(context: ChatRuntimeContext) -> IncomingFactKind:
    if (
        context.planner_fact is not None
        or context.planner_fact_kind is not IncomingFactKind.OTHER_FACT
    ):
        return context.planner_fact_kind
    return context.incoming_fact_kind


__all__ = ["ChatTurnAdmissionService"]
