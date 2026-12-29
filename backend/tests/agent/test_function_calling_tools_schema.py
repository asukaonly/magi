"""The SDK owns JSON Schema translation and the registry owns model names."""

from __future__ import annotations

from typing import Any

import pytest

from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import ParameterType, Tool, ToolParameter, ToolResult, ToolSchema
from magi.core.tool_context import ToolExecutionContext


class _Inspect(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="inspect",
            description="Inspect",
            category="test",
            parameters=[
                ToolParameter(name="question", type=ParameterType.STRING, description="Question", required=True),
                ToolParameter(name="timeout", type=ParameterType.FLOAT, description="Timeout", min_value=0),
                ToolParameter(name="payload", type=ParameterType.FILE, description="File", required=True),
                ToolParameter(name="retries", type=ParameterType.INTEGER, description="Retries", default=0),
                ToolParameter(name="scores", type=ParameterType.ARRAY, description="Scores",
                              array_item_type=ParameterType.FLOAT),
                ToolParameter(name="tags", type=ParameterType.ARRAY, description="Tags"),
            ],
        )

    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        raise AssertionError("Catalog projection must not execute tools")


def _definition(tool: _Inspect) -> dict[str, Any]:
    registry = ToolRegistry()
    registry.register(_Inspect, tool_instance=tool)
    definition, = build_tools_parameter(registry, ["inspect"])
    assert definition["type"] == "function"
    assert definition["function"]["name"] == registry.exported_tool_name("inspect")
    return definition["function"]


def test_tool_schema_maps_each_parameter_and_array_item_type_exactly():
    assert _definition(_Inspect())["parameters"] == {
        "type": "object",
        "required": ["question", "payload"],
        "additionalProperties": False,
        "properties": {
            "question": {"type": "string", "description": "Question"},
            "timeout": {"type": "number", "description": "Timeout", "minimum": 0},
            "payload": {"type": "string", "description": "File"},
            "retries": {"type": "integer", "description": "Retries", "default": 0},
            "scores": {"type": "array", "description": "Scores", "items": {"type": "number"}},
            "tags": {"type": "array", "description": "Tags", "items": {"type": "string"}},
        },
    }


@pytest.mark.parametrize("schema", [None, {"type": "object", "properties": {"flags": {"type": "object"}}}])
@pytest.mark.parametrize(
    "description,hint,expected",
    [
        ("Inspect", None, "Inspect"),
        ("Inspect ", " Choose narrow targets.", "Inspect\n\nChoose narrow targets."),
        ("", "Choose narrow targets.", "Choose narrow targets."),
    ],
)
def test_tool_schema_keeps_authored_usage_and_excludes_discovery_metadata(schema, description, hint, expected):
    tool = _Inspect()
    tool.schema.description = description
    tool.schema.input_schema = schema
    tool.schema.metadata = {
        "tool_hint": hint,
        "domains": ["codebase"],
        "operations": ["probe"],
        "search_terms": ["debugging"],
    }
    definition = _definition(tool)
    assert definition["description"] == expected
    assert definition["parameters"] == (schema or tool.schema.json_input_schema())
    tool.schema.metadata.clear()
    plain = _definition(tool)
    assert plain["description"] == description.strip()
    assert plain["parameters"] == definition["parameters"]
