"""Admitted chat input identities and transaction results."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .chat import ChatTurnRecord


@dataclass(frozen=True, slots=True)
class ChatInputAttempt:
    """The exact runtime command admitted for one user turn."""

    turn_id: str
    delivery_attempt_no: int
    runtime_command_id: int

    def __post_init__(self) -> None:
        if (
            not self.turn_id.strip() or type(self.delivery_attempt_no) is not int or self.delivery_attempt_no < 0
            or type(self.runtime_command_id) is not int or self.runtime_command_id <= 0
        ):
            raise ValueError("Managed user-message delivery identity is invalid")


@dataclass(frozen=True, slots=True)
class ChatInputControl:
    """One admitted control. A replacement keeps its own delivery open."""

    attempt: ChatInputAttempt
    action: Literal["stop", "replace"]


@dataclass(frozen=True, slots=True)
class ChatMergedInput:
    """Only a committed and visible user message may enter the live context."""

    turn: ChatTurnRecord
    content: str


@dataclass(frozen=True, slots=True)
class ChatCancellation:
    """Cancellation receipt with the exact persisted owners of both projections."""

    turn: ChatTurnRecord
    changed: bool
    control_turn: ChatTurnRecord | None
