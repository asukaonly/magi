"""One admission policy for model schema limits and the active prompt budget."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from magi.llm.window_budget import estimate_context_tokens
from magi.tools.system_tools import ToolExposure, resolve_tool_exposure

from ..memory_proposal import INPUT_SOURCE, INPUT_TOOLS, input_sources
from ..model_capabilities import ModelCapabilityProfile
from .step_models import FunctionCallingStepState


@dataclass(frozen=True, slots=True)
class ToolSurface:
    """A candidate may be evaluated without changing the active run."""

    names: list[str]
    tools: list[dict[str, Any]]
    issue: str | None = None

    def apply(self, state: FunctionCallingStepState) -> list[str]:
        """Install a fully admitted surface in a single step."""
        if self.issue:
            raise ValueError("Cannot install an inadmissible tool surface")
        removed = [name for name in state.selected_tool_names if name not in self.names]
        state.selected_tool_names = self.names
        state.tools = self.tools
        return removed


def _priority(name: str, state: FunctionCallingStepState) -> int:
    """Eviction order under actual pressure only. Keep an actionable route."""
    if name == "find-relevant-tools":
        return 5
    if name == "verify":
        return 4
    if name in state.contextual_resident_tools or name == "memory_query":
        return 3
    if resolve_tool_exposure(name) is ToolExposure.RESIDENT:
        return 2
    return 1


def _with_sources(tool: dict[str, Any], sources: list[str]) -> dict[str, Any]:
    function = tool["function"]
    name = function["name"]
    if name not in INPUT_TOOLS:
        return tool
    parameters = function["parameters"]
    choices = [*sources, "composed"] if name in {"file_write", "file_edit"} else sources
    source = {
        "type": "string", "enum": choices,
        "description": "Use the cited memory_ref to copy a recorded value exactly. Owner means a literal in "
                       "the current user message. Composed means new writing, never a verbatim excerpt.",
    }
    parameters = {
        **parameters,
        "properties": {**parameters.get("properties", {}), INPUT_SOURCE: source},
        "required": sorted(set(parameters.get("required", ())) | {INPUT_SOURCE}),
    }
    return {**tool, "function": {**function, "parameters": parameters}}


def fit_tool_surface(
    host: Any,
    state: FunctionCallingStepState,
    *,
    profile: ModelCapabilityProfile,
    additions: tuple[str, ...] = (),
    fits_context: Callable[[list[dict[str, Any]]], bool] | None = None,
) -> ToolSurface:
    """Find a deterministic subcatalog without dropping a required tool.

    Explicit instructions, attachment resolvers and their dependencies are
    indivisible. Never degrade a tool-using run to a silent text-only call.
    """
    names = list(dict.fromkeys([*state.selected_tool_names, *additions]))
    required = state.required_tool_names.union(state.pending_tool_names, additions)
    if "exit_plan_mode" in state.contextual_resident_tools:
        required.add("exit_plan_mode")
    if not required.issubset(names):
        return ToolSurface(names, [], "required_tool_unavailable")
    tools = host._build_tools_parameter(names) if additions else state.tools
    removable = sorted(
        (name for name in names if name not in required),
        key=lambda name: _priority(name, state), reverse=True,
    )
    sources = input_sources(state.tool_evidence, state.instructions.version)
    while True:
        if sources:
            tools = [_with_sources(tool, sources) for tool in tools]
        if len(tools) != len(names):
            return ToolSurface(names, tools, "required_tool_unavailable")
        issue = profile.validate_run(
            has_images=False, tool_count=len(tools),
            schema_tokens=estimate_context_tokens(tools) if tools and profile.max_schema_tokens else 0,
        )
        if issue is None and fits_context is not None and not fits_context(tools):
            issue = "context_window_exceeded"
        if not issue or not removable or len(names) <= 1 or not profile.supports_tool_calls:
            return ToolSurface(names, tools, issue)
        names.remove(removable.pop())
        tools = host._build_tools_parameter(names)
