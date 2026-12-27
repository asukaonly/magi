"""Regression tests for JSON Schema safety of built function-calling tools.

GLM-5 (and other OpenAI-compatible providers with strict JSON Schema
validation) return ``400 / code 1210`` when a tool parameter declares a
non-standard type such as ``"float"`` or ``"file"``. The internal
``ParameterType`` enum uses those shorthands, so the tools-parameter
builder must translate them back to valid JSON Schema types.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest
from unittest.mock import MagicMock

from magi.agent.execution.function_calling import (
    FunctionCallingOrchestrator,
)


def _make_orchestrator_with_tools(tools: Dict[str, Dict[str, Any]]) -> FunctionCallingOrchestrator:
    registry = MagicMock()
    registry.get_tool_info.side_effect = lambda name: tools.get(name)
    registry.get_skill_info.return_value = None
    registry.is_skill.return_value = False
    orchestrator = FunctionCallingOrchestrator.__new__(FunctionCallingOrchestrator)
    orchestrator.tool_registry = registry  # type: ignore[attr-defined]
    return orchestrator


def test_tool_schema_maps_each_parameter_and_array_item_type_exactly():
    parameters = [
        {"name": "question", "type": "string", "required": True, "description": "Question"},
        {"name": "timeout", "type": "float"},
        {"name": "payload", "type": "file", "required": True},
        {"name": "retries", "type": "INTEGER"},
        {"name": "unspecified", "type": None},
        {"name": "scores", "type": "array", "array_item_type": "float"},
        {"name": "tags", "type": "array"},
    ]
    orchestrator = _make_orchestrator_with_tools(
        {"inspect": {"description": "Inspect", "parameters": parameters}}
    )
    assert orchestrator._build_tools_parameter(["inspect"]) == [
        {
            "type": "function",
            "function": {
                "name": "inspect",
                "description": "Inspect",
                "parameters": {
                    "type": "object",
                    "required": ["question", "payload"],
                    "properties": {
                        "question": {"type": "string", "description": "Question"},
                        "timeout": {"type": "number"},
                        "payload": {"type": "string"},
                        "retries": {"type": "integer"},
                        "unspecified": {"type": "string"},
                        "scores": {"type": "array", "items": {"type": "number"}},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        }
    ]


@pytest.mark.parametrize("schema", [None, {"type": "object", "properties": {}}])
@pytest.mark.parametrize(
    "description,hint,expected",
    [
        ("Inspect", None, "Inspect"),
        ("Inspect ", " Choose narrow targets.", "Inspect\n\nChoose narrow targets."),
        ("", "Choose narrow targets.", "Choose narrow targets."),
    ],
)
def test_tool_schema_keeps_authored_usage_and_excludes_discovery_metadata(schema, description, hint, expected):
    tool_info = {
        "description": description,
        "input_schema": schema,
        "parameters": [],
        "metadata": {
            "tool_hint": hint,
            "task_intents": ["inspect_runtime", "debug"],
            "domains": ["codebase"],
            "operations": ["probe"],
            "query_shapes": ["path_or_command"],
            "search_terms": ["debugging"],
        },
    }
    orchestrator = _make_orchestrator_with_tools({"inspect": tool_info})
    definition, = orchestrator._build_tools_parameter(["inspect"])
    assert definition["function"]["description"] == expected
    del tool_info["metadata"]
    without_metadata, = orchestrator._build_tools_parameter(["inspect"])
    assert without_metadata["function"]["description"] == description.strip()
    assert definition["function"]["parameters"] == without_metadata["function"]["parameters"]
