"""Bounded tool-discovery helper for execution-time tool expansion."""

from __future__ import annotations

import json
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.tools import ParameterType, ToolParameter, ToolResult, ToolSchema


class FindRelevantToolsTool(CapabilityTool):
    """Suggest a small number of additional tools for the current turn."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="find-relevant-tools",
            description=(
                "Find additional tools or skills when the current tool set lacks a needed capability "
                "for the next grounded step. Query one focused capability gap at a time (domain/action/object "
                "plus known concrete facts) to find requestable tools. Each call still requires authorization. "
                "Use newly recommended tools only when they directly close that gap."
            ),
            category="system",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="query",
                    type=ParameterType.STRING,
                    description=(
                        "Describe one focused missing capability, including the domain/action/object and concrete facts "
                        "discovered so far. Do not pass the whole user request."
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="limit",
                    type=ParameterType.INTEGER,
                    description="Maximum number of additional tools or skills to recommend.",
                    required=False,
                    default=2,
                    min_value=1,
                ),
            ],
            examples=[
                {
                    "input": {
                        "query": "Need historical weather for Hangzhou on 2025-05-01 after recovering the trip date from memory.",
                        "limit": 1,
                    },
                    "output": "Returns the weather tool as the best next addition.",
                }
            ],
            timeout=10,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["system", "discovery", "tooling"],
            metadata={
                "task_intents": ["expand_toolset", "recover_execution_path"],
                "domains": ["tooling"],
                "operations": ["discover", "narrow"],
                "tool_hint": "Use only when the current tool set is missing a needed capability for the next step.",
            },
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        discover = context.services.discover
        if discover is None:
            return unavailable()
        result = await discover()
        return ToolResult(
            success=True,
            data={
                "query": parameters["query"].strip(),
                "recommendations": list(result.recommendations),
                "recommended_tools": [row["name"] for row in result.recommendations],
                "discovery_metrics": result.metrics,
            },
            model_text=json.dumps(
                {"recommended_tools": result.exported_names}, ensure_ascii=False, separators=(",", ":"),
            ),
        )
