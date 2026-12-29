"""Admitted chat input identities and transaction results."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .chat import CHAT_DELIVERY_STATE_ADMITTED, ChatTurnRecord, ChatUserTurnDeliveryRecord


@dataclass(frozen=True, slots=True)
class ChatInputAttempt:
    """The exact runtime command admitted for one user turn."""

    turn_id: str
    delivery_attempt_no: int
    runtime_command_id: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.turn_id, str) or not self.turn_id.strip()
            or type(self.delivery_attempt_no) is not int or self.delivery_attempt_no < 0
            or type(self.runtime_command_id) is not int or self.runtime_command_id <= 0
        ):
            raise ValueError("Managed user-message delivery identity is invalid")

    def is_admitted(self, record: ChatUserTurnDeliveryRecord) -> bool:
        return (
            record.turn_id == self.turn_id and record.delivery_state == CHAT_DELIVERY_STATE_ADMITTED
            and record.delivery_attempt_no == self.delivery_attempt_no
            and record.current_command_id == self.runtime_command_id
        )


@dataclass(frozen=True, slots=True)
class ChatInputOwner:
    """The expected user and session must still own the admitted command at settlement."""

    session_id: str
    user_id: str
    attempt: ChatInputAttempt

    def __post_init__(self) -> None:
        if (
            not isinstance(self.session_id, str) or not self.session_id.strip()
            or not isinstance(self.user_id, str) or not self.user_id.strip()
        ):
            raise ValueError("Managed user-message delivery requires session and user identity")

    def is_admitted(self, record: ChatUserTurnDeliveryRecord) -> bool:
        return (
            (record.session_id, record.user_id) == (self.session_id, self.user_id)
            and self.attempt.is_admitted(record)
        )


@dataclass(frozen=True, slots=True)
class ChatRunClaim:
    """Bind an admitted user command to the only live execution that may consume its inputs."""

    owner: ChatInputOwner
    run_id: str
    revision: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.owner, ChatInputOwner) or not isinstance(self.run_id, str) or not self.run_id.strip()
            or type(self.revision) is not int or self.revision < 0
        ):
            raise ValueError("A live run requires an owner, identifier and nonnegative revision")

    def matches_running_turn(self, turn: ChatTurnRecord) -> bool:
        """The admitted command must still own this running root and no other surface."""
        return (
            turn.status == "running" and turn.run_disposition == "root"
            and (turn.run_id, turn.run_revision) == (self.run_id, self.revision)
            and (turn.session_id, turn.user_id, turn.turn_id)
            == (self.owner.session_id, self.owner.user_id, self.owner.attempt.turn_id)
        )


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
