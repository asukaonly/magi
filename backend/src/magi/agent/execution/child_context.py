"""Private context for an agent launch. Never included in SDK tool arguments."""

from __future__ import annotations

from pydantic import Field

from magi.core.tool_context import ToolExecutionContext

from .reasoning import ReasoningPolicy, ReasoningState


class ChildLaunchContext(ToolExecutionContext):
    """Carry the immutable parent bounds alongside the actual dialogue snapshot."""

    parent_policy: ReasoningPolicy = Field(default_factory=ReasoningPolicy, exclude=True, repr=False, frozen=True)
    parent_state: ReasoningState | None = Field(default=None, exclude=True, repr=False, frozen=True)
    instruction_version: int = Field(default=0, exclude=True, frozen=True)
    restricted_material: bool = Field(default=False, exclude=True, frozen=True)
    model_audience: tuple[str, str] | None = Field(default=None, exclude=True, frozen=True)
    parent_dialogue: str = Field(default="", exclude=True, repr=False, frozen=True)
