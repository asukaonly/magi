"""Typed provider-neutral messages used by model-context assembly."""

from __future__ import annotations

from typing import Any, Mapping

from magi_plugin_sdk.storage_models.chat_model_context import (
    ModelContextItemKind,
    build_runtime_message,
    infer_model_context_item_kind,
)
from magi_plugin_sdk.storage_models.model_context_messages import (
    _RUNTIME_WORLD_STATE_TAG as _RUNTIME_WORLD_STATE_TAG,
    _WORKING_CONTEXT_TAG as _WORKING_CONTEXT_TAG,
    _LAUNCH_CONTEXT_TAG as _LAUNCH_CONTEXT_TAG,
    _RUNTIME_CONTEXT_KIND_KEY as _RUNTIME_CONTEXT_KIND_KEY,
    _RUNTIME_MESSAGE_PROVENANCE_KEY as _RUNTIME_MESSAGE_PROVENANCE_KEY,
    set_runtime_message_provenance,
    runtime_message_provenance,
    build_runtime_world_state_message,
    build_working_context_message,
    build_launch_context_message,
    is_runtime_world_state_message,
    is_working_context_message,
    is_launch_context_message,
    is_runtime_owned_context_message,
    strip_runtime_context_metadata,
    strip_runtime_message_provenance,
    latest_runtime_world_state_content,
    dynamic_context_start_index,
    current_dynamic_context_messages,
    _is_typed_context_message as _is_typed_context_message,
    _message_text as _message_text,
)


def is_user_authored_message(message: Mapping[str, Any]) -> bool:
    """A provider role alone cannot distinguish user input from host evidence."""
    return message.get("role") == "user" and infer_model_context_item_kind(message) is ModelContextItemKind.USER_MESSAGE


def is_dialogue_message(message: Mapping[str, Any]) -> bool:
    """Limit dialogue handoff to user inputs and ordinary assistant replies."""
    if message.get("role") == "assistant":
        return (
            not message.get("tool_calls")
            and infer_model_context_item_kind(message) is ModelContextItemKind.ASSISTANT_MESSAGE
        )
    return is_user_authored_message(message)


__all__ = [
    "ModelContextItemKind",
    "build_runtime_message",
    "infer_model_context_item_kind",
    "is_dialogue_message",
    "is_user_authored_message",
    "build_launch_context_message",
    "build_runtime_world_state_message",
    "build_working_context_message",
    "current_dynamic_context_messages",
    "dynamic_context_start_index",
    "is_launch_context_message",
    "is_runtime_owned_context_message",
    "is_runtime_world_state_message",
    "is_working_context_message",
    "latest_runtime_world_state_content",
    "runtime_message_provenance",
    "set_runtime_message_provenance",
    "strip_runtime_context_metadata",
    "strip_runtime_message_provenance",
]
