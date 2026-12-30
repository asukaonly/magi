"""Tool schema helpers for function-calling providers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi.tools.registry_index import SKILL_TOOL_PREFIX

if TYPE_CHECKING:
    from magi.tools.registry import ToolRegistry


def build_tools_parameter(tool_registry: ToolRegistry, selected_tools: list[str]) -> list[dict[str, Any]]:
    """Build the OpenAI-style tools parameter for selected tools and skills."""
    tools: list[dict[str, Any]] = []

    for tool_name in selected_tools:
        if tool_name.startswith(SKILL_TOOL_PREFIX):
            tool_def = _skill_tool_definition(tool_registry, tool_name)
            if tool_def is not None:
                tools.append(tool_def)
            continue

        tool_info = tool_registry.get_tool_info(tool_name)
        if not tool_info:
            continue
        triggers = (tool_info.get("metadata") or {}).get("invocation_triggers")
        if triggers is not None and "model" not in triggers:
            continue
        exported_name = tool_registry.exported_tool_name(tool_name)
        tools.append(_registry_tool_definition(exported_name, tool_info))

    # Emit a deterministic, name-sorted order so an unchanged tool SET produces
    # a byte-identical tools parameter across turns even when the upstream
    # selector reranks it — preserving the provider prompt-cache prefix (#97).
    tools.sort(key=lambda tool: tool["function"]["name"])
    return tools


def _skill_tool_definition(tool_registry: ToolRegistry, tool_name: str) -> dict[str, Any] | None:
    skill_name = tool_name.removeprefix(SKILL_TOOL_PREFIX)
    skill = tool_registry.get_skill_metadata(skill_name)
    if skill is None:
        return None
    return {
        "type": "function",
        "function": {
            "name": tool_registry.exported_tool_name(tool_name),
            "description": skill.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "The user's request or task description for this skill to accomplish"
                        ),
                    }
                },
                "required": ["query"],
            },
        },
    }


def _registry_tool_definition(tool_name: str, tool_info: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool_name,
            "description": build_tool_description(tool_info),
            "parameters": tool_info["input_schema"],
        },
    }


def build_tool_description(tool_info: dict[str, Any]) -> str:
    """Only authored usage belongs in the provider schema. Ranking signals stay local."""
    description = str(tool_info.get("description") or "").strip()
    metadata = tool_info.get("metadata")
    hint = str(metadata.get("tool_hint") or "").strip() if isinstance(metadata, dict) else ""
    return "\n\n".join(part for part in (description, hint) if part)
