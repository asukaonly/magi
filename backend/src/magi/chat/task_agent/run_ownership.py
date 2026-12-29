"""Resolve the admitted chat command before spending or settling a run."""
from __future__ import annotations

from typing import Protocol

from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.agent.task_agents.handlers.run_contracts import AgentRun


class LiveSessionReader(Protocol):
    def get_active_run(self, session_id: str) -> AgentRun | None: ...


def current_owner(sessions: LiveSessionReader | None, context: ChatRuntimeContext) -> AgentRun | None:
    """Only the source command and matching run revision can own this execution."""
    source, payload, snapshot = context.latest_fact, context.latest_payload, context.active_run
    if (
        sessions is None or snapshot is None or source is None
        or not isinstance(payload, UserMessagePayload)
        or (payload.user_id, payload.session_id) != (context.user_id, context.session_id)
    ):
        return None
    run = sessions.get_active_run(context.session_id)
    if run is None or run.status == "cancelled" or run.trigger != snapshot.trigger:
        return None
    try:
        owner, claim = source.chat_input_owner(), snapshot.claim
        if (
            owner is None or owner.attempt.turn_id != payload.turn_id
            or (owner.session_id, owner.user_id) != (context.session_id, context.user_id)
            or claim is None or claim.owner != owner or run.claim != claim
        ):
            return None
    except ValueError:
        return None
    return run
