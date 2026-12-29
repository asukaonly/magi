"""Typed contracts for session-scoped chat runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from time import time

from magi_plugin_sdk.run_trigger import RunTrigger
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim

RUN_INPUT_DISPOSITION = "message"
RUN_REPLACE_DISPOSITION = "replace"
RUN_PENDING_DISPOSITIONS = frozenset(
    {RUN_INPUT_DISPOSITION, RUN_REPLACE_DISPOSITION}
)


@dataclass(slots=True, frozen=True)
class PendingTurn:
    """An unconsumed user message attached to an active session run."""

    attempt: ChatInputAttempt
    revision: int
    disposition: str = RUN_INPUT_DISPOSITION

    @property
    def turn_id(self) -> str:
        return self.attempt.turn_id


@dataclass(slots=True)
class AgentRun:
    """The active execution state for one chat session.

    Live user messages wait in ``pending_turns`` until the loop reaches a safe
    boundary. The separate ``trigger`` field preserves the run origin.
    """

    session_id: str
    run_id: str
    status: str = "running"
    root_turn_id: str | None = None
    root_attempt: ChatInputAttempt | None = None
    root_user_message: str = ""
    revision: int = 0
    cancel_requested_at: float | None = None
    cancel_reason: str | None = None
    cancel_requested_by: str | None = None
    cancel_anchor_turn_id: str | None = None
    pending_turns: list[PendingTurn] = field(default_factory=list)
    created_at: float = field(default_factory=time)
    updated_at: float = field(default_factory=time)
    trigger: RunTrigger | None = None

    @property
    def claim(self) -> ChatRunClaim | None:
        """Only an authenticated live root can own an admitted input queue."""
        if not self.root_attempt or self.root_attempt.turn_id != self.root_turn_id or not self.trigger:
            return None
        owner = ChatInputOwner(self.session_id, self.trigger.requester, self.root_attempt)
        return ChatRunClaim(owner, self.run_id, self.revision)
