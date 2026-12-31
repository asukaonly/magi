"""Deterministic domain admission for chat facts."""

from __future__ import annotations

from magi.agent.task_agents.common import ExecutionMode, IncomingFactKind
from magi.agent.task_agents.handlers.contracts import (
    ChatRuntimeContext,
    TraceDisplayMode,
    TurnAdmissionDecision,
    TurnUXPlan,
)
from magi.agent.execution.initial_read import InitialRead
from magi.agent.execution.reasoning import ReasoningPreference
from magi.core.incident_policy import reports_incident
from magi.skills.allowed_tools_rules import parse_allowed_tools
from magi.events.explicit_memory import explicit_forget_topic, explicit_memory_request

from .record_lookup import asks_own_reply, asks_personal_fact, record_command, refuses_read, requires_prior_statement


class ChatTurnAdmissionService:
    """Separate domain events from ordinary user turns without semantic routing."""

    def resolve(self, context: ChatRuntimeContext) -> TurnAdmissionDecision:
        payload = context.user_payload
        if context.incoming_fact_kind is IncomingFactKind.OTHER_FACT or payload is None:
            return TurnAdmissionDecision(
                run_kind="non_user_fact",
                execution_mode=ExecutionMode.FACT_ONLY,
                reasoning="Non-user fact does not start a model-facing run.",
            )
        initial_read = None
        incident = reports_incident(payload.content)
        feedback = (
            context.recall_feedback is not None
            or payload.recall_feedback is not None
            or payload.reply_feedback_scope is not None
        )
        allow_memory_lookup = not feedback and not refuses_read(payload)
        if (
            not feedback and not payload.skill_invocation and not payload.interaction_kind
            and (not payload.attachments or payload.record_selection is not None)
        ):
            if not payload.attachments and explicit_memory_request(payload.content) is not None:
                return TurnAdmissionDecision(
                    run_kind="explicit_memory", execution_mode=ExecutionMode.REMEMBER,
                    reasoning="The user requested a receipt for an explicit memory.",
                )
            if not payload.attachments and explicit_forget_topic(payload.content) is not None:
                return TurnAdmissionDecision(
                    run_kind="memory_withdrawal", execution_mode=ExecutionMode.FORGET,
                    reasoning="The user requested withdrawal of a named personal memory.",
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
                    if payload.source == "api" and payload.turn_id:
                        initial_read = InitialRead(payload.content)
                else:
                    initial_read = record_command(payload)
                    if initial_read is None and (
                        asks_personal_fact(payload) or asks_own_reply(payload) or requires_prior_statement(payload)
                    ):
                        initial_read = InitialRead(payload.content)
        skill = payload.skill_invocation
        return TurnAdmissionDecision(
            run_kind="unified_agent_run",
            execution_mode=None,
            reasoning="Ordinary user turns enter the unified agent loop without classification.",
            reasoning_preference=_reasoning_preference(payload.reasoning_preference),
            skill_preapproval_rules=tuple(parse_allowed_tools(skill.get("allowed_tools"))) if skill else (),
            initial_read=initial_read,
            allow_memory_lookup=allow_memory_lookup,
            reported_incident=incident,
            ux_plan=TurnUXPlan(trace_display_mode=TraceDisplayMode.COLLAPSIBLE),
        )


def _reasoning_preference(value: str | None) -> ReasoningPreference:
    if not value:
        return ReasoningPreference.AUTO
    try:
        return ReasoningPreference(value)
    except ValueError:
        return ReasoningPreference.AUTO


__all__ = ["ChatTurnAdmissionService"]
