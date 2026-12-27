"""Admit independently usable tool groups after host-owned discovery."""

from __future__ import annotations

from typing import Any

from magi.tools.system_tools import STATE_MANAGED_TOOLS
from magi.utils.model_context_messages import ModelContextItemKind, build_runtime_message

from ..capability_resolver import tool_dependencies
from ..model_capabilities import ModelCapabilityProfile
from .step_models import FunctionCallingStepState
from .tool_exposure import requestable_tool_names
from .tool_surface import fit_tool_surface
from .types import ToolCallResult


def _candidates(results: list[ToolCallResult]) -> tuple[list[str], bool]:
    """Only the finder and live shell handles can change a run's surface."""
    names: list[str] = []
    needs_shell_observation = False
    for result in results:
        data = result.data
        if not result.success or not isinstance(data, dict):
            continue
        if result.tool_name in {"bash", "powershell"} and data.get("job_id") and data.get("status") in (
            "starting", "running",
        ):
            needs_shell_observation = True
        if result.tool_name == "find-relevant-tools":
            recommended = data.get("recommended_tools")
            if isinstance(recommended, list):
                names.extend(name for name in recommended if isinstance(name, str) and name)
    if needs_shell_observation:
        names.insert(0, "shell_job")
    return list(dict.fromkeys(names)), needs_shell_observation


def apply_tool_expansion_from_results(
    host: Any,
    *,
    state: FunctionCallingStepState,
    tool_results: list[ToolCallResult],
) -> list[str]:
    """Admit each ranked candidate and its dependencies together, or explain why."""
    candidates, needs_shell_observation = _candidates(tool_results)
    if not candidates:
        return []
    eligible = requestable_tool_names(
        host, preset=state.execution_preset, agent_id=state.execution_agent_id,
        session_id=state.session_id, memory=state.allow_memory_lookup,
    ) - state.suppressed_tool_names - STATE_MANAGED_TOOLS
    profile = state.model_capabilities or ModelCapabilityProfile.from_model_context(
        getattr(host, "_active_model_context", None)
    )
    added: list[str] = []
    rejected: list[str] = []
    for name in candidates:
        if name in state.selected_tool_names:
            continue
        if name not in eligible:
            rejected.append(f"{name} (unavailable)")
            continue
        # Polling an in-flight job is itself the verification path. Any
        # stop request will still pass its own argument-specific gate.
        observing = needs_shell_observation and name == "shell_job"
        group = (name,) if observing else (name, *tool_dependencies(host.tool_registry, name))
        if not eligible.issuperset(group):
            rejected.append(f"{name} (verification unavailable)")
            continue
        surface = fit_tool_surface(
            host, state, profile=profile, additions=group,
            fits_context=lambda tools: host._tool_context_fits(state, tools),
        )
        if surface.issue:
            rejected.append(f"{name} ({surface.issue})")
            continue
        added.extend(item for item in group if item not in state.selected_tool_names)
        surface.apply(state)
        state.pending_tool_names.update(group)

    if rejected:
        state.messages.append(build_runtime_message(
            ModelContextItemKind.RUNTIME_CONTROL,
            "[Runtime discovery]\nTool discovery could not load " + ", ".join(rejected) +
            ". Only the currently supplied schemas can be called. Do not repeat the same search."
        ))
    if added:
        state.tool_expansion_count += 1
    return added


__all__ = ["apply_tool_expansion_from_results"]
