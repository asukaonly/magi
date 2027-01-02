"""Capability and reasoning bounds for child agent runs."""

from __future__ import annotations

from magi.core.tool_scope import run_allows_tool

from dataclasses import dataclass
from enum import Enum
from typing import Any

from ...config.models import ThinkingDepth
from .reasoning import ReasoningPolicy, ReasoningState
from .tool_metadata import ToolEffectClass, resolve_tool_capability_metadata


class ChildRunPreset(str, Enum):
    """Small execution policies that do not classify user intent."""

    DEFAULT = "default"
    READ_ONLY = "read_only"
    WORKSPACE_WRITE = "workspace_write"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class ChildPresetPolicy:
    """Runtime-enforced capability and reasoning recommendations."""

    preset: ChildRunPreset
    allowed_effects: frozenset[ToolEffectClass]
    preferred_initial_depth: ThinkingDepth
    maximum_depth: ThinkingDepth
    max_escalations: int


_POLICIES = {
    ChildRunPreset.DEFAULT: ChildPresetPolicy(
        preset=ChildRunPreset.DEFAULT,
        allowed_effects=frozenset({ToolEffectClass.READ_ONLY}),
        preferred_initial_depth=ThinkingDepth.LOW,
        maximum_depth=ThinkingDepth.HIGH,
        max_escalations=2,
    ),
    ChildRunPreset.READ_ONLY: ChildPresetPolicy(
        preset=ChildRunPreset.READ_ONLY,
        allowed_effects=frozenset({ToolEffectClass.READ_ONLY}),
        preferred_initial_depth=ThinkingDepth.LOW,
        maximum_depth=ThinkingDepth.HIGH,
        max_escalations=2,
    ),
    ChildRunPreset.WORKSPACE_WRITE: ChildPresetPolicy(
        preset=ChildRunPreset.WORKSPACE_WRITE,
        allowed_effects=frozenset({ToolEffectClass.READ_ONLY, ToolEffectClass.LOCAL_WRITE}),
        preferred_initial_depth=ThinkingDepth.MEDIUM,
        maximum_depth=ThinkingDepth.HIGH,
        max_escalations=1,
    ),
    ChildRunPreset.REVIEW: ChildPresetPolicy(
        preset=ChildRunPreset.REVIEW,
        allowed_effects=frozenset({ToolEffectClass.READ_ONLY}),
        preferred_initial_depth=ThinkingDepth.MEDIUM,
        maximum_depth=ThinkingDepth.HIGH,
        max_escalations=1,
    ),
}

_DEPTH_RANK = {depth: rank for rank, depth in enumerate(ThinkingDepth)}


def parse_child_preset(value: Any) -> ChildRunPreset | None:
    """Parse the exact public preset contract."""

    try:
        return ChildRunPreset(str(value or "").strip())
    except ValueError:
        return None


def child_preset_policy(preset: ChildRunPreset) -> ChildPresetPolicy:
    return _POLICIES[preset]


def resolve_child_tools(tool_registry: Any, preset: ChildRunPreset) -> list[str]:
    """Resolve child capabilities from canonical effect metadata."""

    policy = child_preset_policy(preset)
    selected: list[str] = []
    for name in sorted(tool_registry.list_tools()):
        if not run_allows_tool(f"child_{preset.value}", name):
            continue
        metadata = resolve_tool_capability_metadata(tool_registry, name)
        if metadata.effect_class in policy.allowed_effects:
            selected.append(name)
    return selected


def resolve_child_reasoning_policy(
    *,
    preset: ChildRunPreset,
    parent_policy: ReasoningPolicy,
    parent_state: ReasoningState | None,
) -> ReasoningPolicy:
    """Bound a child recommendation by parent policy and remaining budget."""

    preset_policy = child_preset_policy(preset)
    maximum = _shallower(parent_policy.maximum_depth, preset_policy.maximum_depth)
    # A child may use a different model. Only the root owns the exact choice.
    if maximum is ThinkingDepth.MINIMAL:
        maximum = ThinkingDepth.NONE
    initial = _shallower(preset_policy.preferred_initial_depth, maximum)
    remaining_escalations = max(
        0,
        parent_policy.max_escalations
        - (parent_state.escalation_count if parent_state is not None else 0),
    )
    return ReasoningPolicy(
        preference=parent_policy.preference,
        initial_depth=initial,
        maximum_depth=maximum,
        max_escalations=min(preset_policy.max_escalations, remaining_escalations),
        escalation_step=parent_policy.escalation_step,
    )


def _shallower(left: ThinkingDepth, right: ThinkingDepth) -> ThinkingDepth:
    return left if _DEPTH_RANK[left] <= _DEPTH_RANK[right] else right


__all__ = [
    "ChildPresetPolicy",
    "ChildRunPreset",
    "child_preset_policy",
    "parse_child_preset",
    "resolve_child_reasoning_policy",
    "resolve_child_tools",
]
