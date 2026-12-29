"""Describe the capabilities that the current caller can request."""

from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.tools import ParameterType, ToolParameter, ToolResult, ToolSchema


class CapabilitiesTool(CapabilityTool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="get-capabilities",
            description="List tools and skills you can request. Calls still require authorization.",
            category="system",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="filter_type",
                    type=ParameterType.STRING,
                    description="Filter by type: 'all', 'tools', or 'skills'",
                    required=False,
                    default="all",
                    enum=["all", "tools", "skills"],
                ),
                ToolParameter(
                    name="category",
                    type=ParameterType.STRING,
                    description="Filter by category (optional)",
                    required=False,
                    default=None,
                ),
            ],
            examples=[
                {
                    "input": {"filter_type": "all"},
                    "output": "Returns all tools and skills",
                },
                {
                    "input": {"filter_type": "tools", "category": "system"},
                    "output": "Returns only system tools",
                },
            ],
            timeout=10,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["system", "discovery", "info"],
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        listing = context.services.listing
        if listing is None:
            return unavailable()
        tools_list = list(listing.tools)
        skills_list = list(listing.skills)
        filter_type = parameters.get("filter_type", "all")
        category = parameters.get("category")

        summary_parts = []
        if filter_type in ["all", "tools"]:
            summary_parts.append(f"{len(tools_list)} tools")
        if filter_type in ["all", "skills"]:
            summary_parts.append(f"{len(skills_list)} skills")

        summary = f"Available: {', '.join(summary_parts)}"
        if category:
            summary += f" in category '{category}'"

        return ToolResult(
            success=True,
            data={
                "tools": tools_list,
                "skills": skills_list,
                "summary": summary,
                "total_tools": len(tools_list),
                "total_skills": len(skills_list),
            },
        )
