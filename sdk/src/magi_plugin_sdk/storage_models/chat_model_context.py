"""Shared chat persistence contracts and value codecs."""

from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping
from magi_plugin_sdk.storage_models.model_message_protocol import declared_tool_calls, protocol_complete_message_indexes
from magi_plugin_sdk.storage_models.model_context_messages import (
    _RUNTIME_CONTEXT_KIND_KEY,
    is_launch_context_message,
    is_runtime_world_state_message,
    is_working_context_message,
    set_runtime_message_provenance,
)
from magi_plugin_sdk.storage_models.tool_result_metadata import TOOL_RESULT_METADATA_KEY, ToolResultMetadata


class ModelContextItemKind(str, Enum):
    """Semantic kinds that can appear on the model-visible context surface."""

    RUNTIME_WORLD_STATE = "runtime_world_state"
    WORKING_CONTEXT = "working_context"
    LAUNCH_CONTEXT = "launch_context"
    USER_MESSAGE = "user_message"
    ASSISTANT_MESSAGE = "assistant_message"
    ASSISTANT_TOOL_CALL = "assistant_tool_call"
    TOOL_RESULT = "tool_result"
    RUNTIME_CONTROL = "runtime_control"
    RUNTIME_OBSERVATION = "runtime_observation"
    COMPACTION_SUMMARY = "compaction_summary"


_RUNTIME_KINDS = {
    kind.value: kind for kind in (
        ModelContextItemKind.RUNTIME_CONTROL,
        ModelContextItemKind.RUNTIME_OBSERVATION,
        ModelContextItemKind.COMPACTION_SUMMARY,
    )
}


def build_runtime_message(kind: ModelContextItemKind, content: str) -> dict[str, Any]:
    """Tag a host-authored transcript entry independently of the text sent to a model."""
    if kind.value not in _RUNTIME_KINDS:
        raise ValueError("Expected a runtime control, observation or compaction summary")
    return {"role": "user", _RUNTIME_CONTEXT_KIND_KEY: kind.value, "content": content}


class ModelContextScope(str, Enum):
    """Origin boundary for a model-context item, not a retention policy.

    Items remain on the current surface until explicit compaction or governed
    deletion, regardless of the boundary that produced them.
    """

    SESSION = "session"
    TURN = "turn"
    RUN = "run"


@dataclass(frozen=True, slots=True)
class ModelContextItem:
    """One normalized item and its provider-facing message projection."""

    kind: ModelContextItemKind
    message: Mapping[str, Any]
    source: str
    scope: ModelContextScope = ModelContextScope.SESSION
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        role = str(self.message.get("role") or "").strip()
        if role not in {"user", "assistant", "tool", "tool_result"}:
            raise ValueError(f"Unsupported model-context message role: {role or '<empty>'}")
        if not str(self.source or "").strip():
            raise ValueError("Model-context source is required")

    @property
    def requires_live_memory(self) -> bool:
        """A historical model boundary cannot grant access to its private working data."""
        return self.metadata.get("requires_live_memory") is True

    def to_prompt_message(self) -> dict[str, Any]:
        """Return an isolated provider-facing message dictionary."""

        return deepcopy(dict(self.message))

    def to_runtime_message(self, *, fallback_item_id: str | None = None) -> dict[str, Any]:
        """Return an internal message carrying stable context identity."""

        message = self.to_prompt_message()
        if self.kind.value in _RUNTIME_KINDS:
            message[_RUNTIME_CONTEXT_KIND_KEY] = self.kind.value
        tool_result = ToolResultMetadata.from_dict(self.metadata.get("tool_result"))
        if tool_result is not None:
            message[TOOL_RESULT_METADATA_KEY] = tool_result.to_dict()
        set_runtime_message_provenance(
            message,
            context_item_id=(
                str(self.metadata.get("context_item_id") or "").strip()
                or str(fallback_item_id or "").strip()
                or None
            ),
            origin_turn_id=str(self.metadata.get("origin_turn_id") or "").strip() or None,
            persona_id=str(self.metadata.get("persona_id") or "").strip() or None,
        )
        return message

    def to_payload(self) -> dict[str, Any]:
        """Serialize the stable provider-neutral representation."""

        return {
            "kind": self.kind.value,
            "message": deepcopy(dict(self.message)),
            "source": self.source,
            "scope": self.scope.value,
            "metadata": deepcopy(dict(self.metadata)),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "ModelContextItem":
        """Restore one item from durable JSON data."""

        message = payload.get("message")
        metadata = payload.get("metadata")
        if not isinstance(message, Mapping):
            raise ValueError("Model-context payload is missing a message object")
        return cls(
            kind=ModelContextItemKind(str(payload.get("kind") or "")),
            message=dict(message),
            source=str(payload.get("source") or ""),
            scope=ModelContextScope(str(payload.get("scope") or ModelContextScope.SESSION.value)),
            metadata=dict(metadata) if isinstance(metadata, Mapping) else {},
        )

    @classmethod
    def from_prompt_message(
        cls,
        message: Mapping[str, Any],
        *,
        source: str,
        kind: ModelContextItemKind | None = None,
        scope: ModelContextScope = ModelContextScope.SESSION,
        metadata: Mapping[str, Any] | None = None,
    ) -> "ModelContextItem":
        """Normalize an existing runtime message without provider coupling."""

        resolved_kind = kind or infer_model_context_item_kind(message)
        return cls(
            kind=resolved_kind,
            message=dict(message),
            source=source,
            scope=scope,
            metadata=dict(metadata or {}),
        )


@dataclass(frozen=True, slots=True)
class ModelContextEvent:
    """One append-only context-log event."""

    event_id: str
    session_id: str
    generation: int
    sequence_no: int
    operation: str
    item: ModelContextItem
    turn_id: str | None
    run_id: str | None
    step_index: int | None
    created_at_ms: int


@dataclass(frozen=True, slots=True)
class ModelContextSnapshot:
    """One immutable ordered model-facing surface."""

    session_id: str
    generation: int
    revision: int
    accepted_revision: int = 0
    run_id: str | None = None
    events: tuple[ModelContextEvent, ...] = ()

    @property
    def items(self) -> tuple[ModelContextItem, ...]:
        return tuple(event.item for event in self.events)

    def to_prompt_messages(self) -> list[dict[str, Any]]:
        return [event.item.to_prompt_message() for event in self.events]

    @property
    def replay_events(self) -> tuple[ModelContextEvent, ...]:
        """Return the protocol-complete surface that can enter a new execution."""
        retained = tuple(event for event in self.events if not event.item.requires_live_memory)
        if len(retained) == len(self.events):
            return self.events
        indexes = protocol_complete_message_indexes([event.item.message for event in retained])
        return tuple(retained[index] for index in indexes)

    def to_runtime_messages(self) -> list[dict[str, Any]]:
        """Return messages for runtime reuse with durable item provenance."""

        return [
            event.item.to_runtime_message(fallback_item_id=event.event_id)
            for event in self.replay_events
        ]

    def contains_turn(self, turn_id: str | None) -> bool:
        """Return whether this surface already contains the named user turn."""

        normalized_turn_id = str(turn_id or "").strip()
        if not normalized_turn_id:
            return False
        return any(
            event.item.kind is ModelContextItemKind.USER_MESSAGE
            and str(event.item.metadata.get("origin_turn_id") or "").strip()
            == normalized_turn_id
            for event in self.events
        )

    @property
    def is_working(self) -> bool:
        return self.run_id is not None


@dataclass(frozen=True, slots=True)
class ModelContextEpoch:
    """Deduplicated stable system prompt and tool declaration set."""

    epoch_id: str
    session_id: str
    generation: int
    system_prompt: str
    tools: tuple[Mapping[str, Any], ...]
    system_hash: str
    tools_hash: str
    created_at_ms: int


@dataclass(frozen=True, slots=True)
class ModelContextBoundary:
    """One durable model-call boundary over a surface revision and epoch."""

    boundary_id: str
    session_id: str
    generation: int
    boundary_no: int
    surface_revision: int
    epoch_id: str
    boundary_kind: str
    turn_id: str | None
    run_id: str | None
    step_index: int | None
    request_options: Mapping[str, Any]
    created_at_ms: int


@dataclass(frozen=True, slots=True)
class ModelContextCallSnapshot:
    """Reconstructible provider-neutral input for one attempted model call."""

    boundary: ModelContextBoundary
    epoch: ModelContextEpoch
    surface: ModelContextSnapshot


class ModelContextRevisionConflictError(RuntimeError):
    """Raised when a stale writer tries to replace the current surface."""


class ModelContextRunClosedError(ModelContextRevisionConflictError):
    """Raised when a writer targets a model-context run that already closed."""


def infer_model_context_item_kind(message: Mapping[str, Any]) -> ModelContextItemKind:
    """Infer the semantic kind for ordinary provider-facing messages."""

    role = str(message.get("role") or "").strip()
    if role in {"tool", "tool_result"}:
        return ModelContextItemKind.TOOL_RESULT
    if role == "assistant":
        if declared_tool_calls(message):
            return ModelContextItemKind.ASSISTANT_TOOL_CALL
        return ModelContextItemKind.ASSISTANT_MESSAGE
    if is_runtime_world_state_message(message):
        return ModelContextItemKind.RUNTIME_WORLD_STATE
    if is_working_context_message(message):
        return ModelContextItemKind.WORKING_CONTEXT
    if is_launch_context_message(message):
        return ModelContextItemKind.LAUNCH_CONTEXT
    return _RUNTIME_KINDS.get(str(message.get(_RUNTIME_CONTEXT_KIND_KEY)), ModelContextItemKind.USER_MESSAGE)
