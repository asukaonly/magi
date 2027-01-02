"""Tests for deterministic chat turn admission policy."""

from __future__ import annotations

import pytest

from _shared.chat_handler import chat_context
from magi.agent.execution.reasoning import ReasoningPreference
from magi.agent.task_agents.common import ExecutionMode, GenericFactPayload, IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import TraceDisplayMode
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService


@pytest.mark.parametrize("preference", [None, "fast", "deep", "unrecognized"])
def test_user_message_exposes_collapsible_trace_entry(preference):
    context = chat_context(UserMessagePayload("owner", "session", "hello", reasoning_preference=preference))
    decision = ChatTurnAdmissionService().resolve(context)
    expected = preference if preference in {"fast", "deep"} else "auto"
    assert decision.reasoning_preference is ReasoningPreference(expected)
    assert decision.run_kind == "unified_agent_run"
    assert decision.execution_mode is None
    assert decision.ux_plan.trace_display_mode is TraceDisplayMode.COLLAPSIBLE


def test_fixed_reasoning_survives_fact_reconstruction_and_is_local_to_one_turn():
    raw = {"model_key": "a" * 64, "effort": "xhigh"}
    payload = UserMessagePayload.from_dict(
        {"user_id": "owner", "session_id": "session", "content": "hello", "metadata": {"fixed_reasoning": raw}},
        fallback_user_id="owner",
    )
    assert payload.to_dict()["fixed_reasoning"] == raw
    service = ChatTurnAdmissionService()
    first = service.resolve(chat_context(payload))
    assert first.fixed_reasoning.model_dump(mode="json") == raw
    next_turn = service.resolve(chat_context(UserMessagePayload("owner", "session", "next")))
    assert next_turn.fixed_reasoning is None
    assert next_turn.reasoning_preference is ReasoningPreference.AUTO


def test_non_user_fact_keeps_trace_entry_hidden() -> None:
    context = chat_context(UserMessagePayload("owner", "session", "hello"))
    context.incoming_fact_kind = IncomingFactKind.OTHER_FACT
    context.latest_payload = GenericFactPayload(raw={"content": "hello"})
    context.latest_user_message = ""
    decision = ChatTurnAdmissionService().resolve(context)
    assert decision.execution_mode is ExecutionMode.FACT_ONLY

    assert decision.run_kind == "non_user_fact"
    assert decision.ux_plan.trace_display_mode is TraceDisplayMode.NONE
