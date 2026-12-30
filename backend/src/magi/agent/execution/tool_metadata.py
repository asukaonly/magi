"""Canonical completion and exposure metadata for registered tools."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
from enum import Enum
from typing import Any

from magi_plugin_sdk.tools import Tool

from magi.core.tool_scope import EXTERNAL_SEND_NAMES, runs_project_code

from magi.tools.effect_ledger import ToolEffectReplayPolicy
from magi.tools.registry_index import SKILL_TOOL_PREFIX


class ToolEffectClass(str, Enum):
    """The state boundary changed by a successful tool invocation."""

    READ_ONLY = "read_only"
    LOCAL_WRITE = "local_write"
    EXTERNAL_WRITE = "external_write"
    DESTRUCTIVE = "destructive"
    UNKNOWN = "unknown"

    @property
    def reusable_as_extra(self) -> bool:
        return self is ToolEffectClass.READ_ONLY


@dataclass(frozen=True, slots=True)
class ToolCapabilityMetadata:
    """Runtime governance metadata resolved from one registered tool schema."""

    name: str
    effect_class: ToolEffectClass
    replay_policy: ToolEffectReplayPolicy
    idempotency_key_parameter: str | None = None


def resolve_tool_capability_metadata(
    tool_registry: Any,
    tool_name: str,
    *,
    arguments: Mapping[str, Any] | None = None,
) -> ToolCapabilityMetadata:
    """Resolve declared tool effects, narrowing only for explicit read actions."""

    if tool_name.startswith(SKILL_TOOL_PREFIX):
        metadata = tool_registry.get_skill_metadata(tool_name.removeprefix(SKILL_TOOL_PREFIX))
        if metadata is not None:
            fork = metadata.context == "fork"
            return ToolCapabilityMetadata(
                name=tool_name,
                effect_class=ToolEffectClass.EXTERNAL_WRITE if fork else ToolEffectClass.READ_ONLY,
                replay_policy=ToolEffectReplayPolicy.NON_IDEMPOTENT if fork else ToolEffectReplayPolicy.READ_ONLY,
            )
    tool = None
    getter = getattr(tool_registry, "get_tool", None)
    if callable(getter):
        tool = getter(tool_name)
    return declared_capability(tool, tool_name, arguments=arguments)


def declared_capability(
    tool: Tool | None, tool_name: str, *, arguments: Mapping[str, Any] | None = None,
) -> ToolCapabilityMetadata:
    """Compute effects from the captured implementation and current arguments."""
    schema = None
    get_schema = getattr(tool, "get_schema", None)
    if callable(get_schema):
        schema = get_schema()
    raw_effect = getattr(schema, "effect_class", ToolEffectClass.UNKNOWN.value)
    if isinstance(raw_effect, ToolEffectClass):
        raw_effect = raw_effect.value
    try:
        effect_class = ToolEffectClass(str(raw_effect))
    except ValueError:
        effect_class = ToolEffectClass.UNKNOWN

    raw_replay = getattr(schema, "effect_replay_policy", ToolEffectReplayPolicy.UNKNOWN.value)
    if isinstance(raw_replay, ToolEffectReplayPolicy):
        raw_replay = raw_replay.value
    try:
        replay_policy = ToolEffectReplayPolicy(str(raw_replay))
    except ValueError:
        replay_policy = ToolEffectReplayPolicy.UNKNOWN

    if replay_policy is ToolEffectReplayPolicy.READ_ONLY and effect_class is not ToolEffectClass.READ_ONLY:
        replay_policy = ToolEffectReplayPolicy.UNKNOWN

    raw_metadata = getattr(schema, "metadata", None)
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    read_only_actions = metadata.get("read_only_actions")
    action = arguments.get("action") if arguments is not None else None
    if isinstance(read_only_actions, list) and isinstance(action, str) and action in read_only_actions:
        effect_class = ToolEffectClass.READ_ONLY
        replay_policy = ToolEffectReplayPolicy.READ_ONLY
    if tool_name in EXTERNAL_SEND_NAMES or runs_project_code(tool_name, arguments):
        effect_class = ToolEffectClass.EXTERNAL_WRITE
        replay_policy = ToolEffectReplayPolicy.NON_IDEMPOTENT
    raw_parameter = getattr(schema, "effect_idempotency_key_parameter", None)
    return ToolCapabilityMetadata(
        name=tool_name,
        effect_class=effect_class,
        replay_policy=replay_policy,
        idempotency_key_parameter=(
            raw_parameter.strip() or None if isinstance(raw_parameter, str) else None
        ),
    )


__all__ = [
    "ToolCapabilityMetadata",
    "ToolEffectClass",
    "declared_capability",
    "resolve_tool_capability_metadata",
]
