"""Contracts for agent runtime orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional
import time

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt
from magi.events.events import EventTypes


@dataclass
class FactRecord:
    """Fact record attached to a target runtime agent."""

    agent_id: str
    event_type: str
    payload: Dict[str, Any]
    agent_type: Optional[str] = None
    agent_instance_id: Optional[str] = None
    timestamp: float = field(default_factory=time.time)
    correlation_id: Optional[str] = None
    user_message_generation: Optional[int] = None
    delivery_attempt_no: Optional[int] = None
    runtime_command_id: Optional[int] = None

    def chat_input_attempt(self) -> ChatInputAttempt | None:
        """Validate the physical command identity before admitting chat input."""
        if self.event_type != EventTypes.USER_MESSAGE:
            return None
        if self.delivery_attempt_no is None and self.runtime_command_id is None:
            return None
        turn_id = self.payload.get("turn_id")
        if (
            not isinstance(turn_id, str) or not turn_id.strip()
            or self.delivery_attempt_no is None or self.runtime_command_id is None
        ):
            raise ValueError("Managed user message requires turn, attempt, and command identity")
        return ChatInputAttempt(turn_id.strip(), self.delivery_attempt_no, self.runtime_command_id)
