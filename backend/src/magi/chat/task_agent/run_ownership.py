"""Resolve the admitted chat command before spending or settling a run."""
from __future__ import annotations

from typing import Protocol

from magi_plugin_sdk.storage_models.chat_input import ChatRunClaim

from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.agent.task_agents.handlers.run_contracts import AgentRun


class LiveSessionReader(Protocol):
    def get_active_run(self, session_id: str) -> AgentRun | None: ...


def current_owner(sessions: LiveSessionReader | None, context: ChatRuntimeContext) -> AgentRun | None:
    """Only the source command and matching run revision can own this execution."""
    source, payload = context.latest_fact, context.latest_payload
    if (
        sessions is None or not context.session_run_id or source is None
        or not isinstance(payload, UserMessagePayload)
        or (payload.user_id, payload.session_id) != (context.user_id, context.session_id)
    ):
        return None
    try:
        owner = source.chat_input_owner()
    except ValueError:
        return None
    if owner is None or (owner.user_id, owner.session_id, owner.attempt.turn_id) != (
        payload.user_id, payload.session_id, payload.turn_id,
    ):
        return None
    run = sessions.get_active_run(owner.session_id)
    if run is None or run.status == "cancelled":
        return None
    try:
        claim = ChatRunClaim(owner, context.session_run_id, context.session_run_revision)
        return run if run.claim == claim else None
    except ValueError:
        return None
