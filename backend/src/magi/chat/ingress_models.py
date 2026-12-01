"""Internal data passed between chat ingress stages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.client_environment import ClientEnvironment


@dataclass(slots=True)
class _IngressDependencies:
    runtime_command_queue: Any
    chat_store: Any


@dataclass(slots=True)
class _ValidatedUserMessage:
    session_id: str
    message: str
    attachments: list[dict[str, Any]]


@dataclass(slots=True)
class _UserMessageSubmission:
    source: str
    user_id: str
    session_id: str
    turn_id: str
    message: str
    attachments: list[dict[str, Any]]
    reply_to_message_id: str | None
    workspace_path: str | None
    interaction_kind: str | None
    metadata: dict[str, Any]
    runtime_namespace: str
    request_fingerprint: str
    client_environment: ClientEnvironment | None = None


@dataclass(slots=True)
class _PersistedUserTurn:
    created_turn: Any
    created_at: float
    created_at_ms: int
    created: bool
    projection_completed: bool
    delivery_attempt_no: int
    delivery_state: str
    current_command_id: int | None
