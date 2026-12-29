"""Builtin tool for querying recent execution trace details."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


class TraceQueryTool(CapabilityTool):
    """Query recent chat trace details for audit-style follow-up questions."""

    SCOPE_PREVIOUS = "previous_turn"
    SCOPE_CURRENT = "current_turn"
    SCOPE_LATEST = "latest_session_turn"

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="trace_query",
            description=(
                "Inspect recent chat execution traces for exact tool details such as which tool ran, "
                "its arguments, duration, and failure information. Prefer this when the user asks "
                "about the tool execution process itself rather than the domain answer."
            ),
            category="debug",
            parameters=self._trace_query_parameters(),
            tags=["trace", "debug", "audit", "tools"],
            effect_class="read_only",
            effect_replay_policy="read_only",
            timeout=15,
        )

    def _trace_query_parameters(self) -> list[ToolParameter]:
        return [
            ToolParameter(
                name="query",
                type=ParameterType.STRING,
                description="The user question about recent tool execution details.",
                required=True,
            ),
            ToolParameter(
                name="scope",
                type=ParameterType.STRING,
                description="Which turn to inspect when turn_id is not explicitly provided.",
                required=False,
                default=self.SCOPE_PREVIOUS,
                enum=[self.SCOPE_PREVIOUS, self.SCOPE_CURRENT, self.SCOPE_LATEST],
            ),
            ToolParameter(
                name="turn_id",
                type=ParameterType.STRING,
                description="Optional explicit turn id to inspect.",
                required=False,
            ),
            ToolParameter(
                name="tool_name",
                type=ParameterType.STRING,
                description="Optional tool name filter.",
                required=False,
            ),
            ToolParameter(
                name="include_arguments",
                type=ParameterType.BOOLEAN,
                description="Whether to include parsed tool arguments in the response.",
                required=False,
                default=True,
            ),
            ToolParameter(
                name="include_result_json",
                type=ParameterType.BOOLEAN,
                description="Whether to include full parsed result_json in the debug payload.",
                required=False,
                default=False,
            ),
        ]

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        if "user_id" in parameters or "session_id" in parameters:
            return False, "Trace scope is set by the host."
        return await super().validate_parameters(parameters)

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        reader = context.services.read_trace
        if reader is None:
            return ToolResult(success=False, error="Trace capability unavailable", error_code="CAPABILITY_UNAVAILABLE")
        try:
            trace = await reader()
        except PermissionError:
            return ToolResult(success=False, error="Trace lookup requires an active session", error_code="MISSING_CONTEXT")
        if trace is None:
            return ToolResult(success=False, error="No matching traced turn in this session", error_code="TRACE_NOT_FOUND")
        name = str(parameters.get("tool_name") or "").strip()
        if name and not trace.tool_calls:
            return ToolResult(
                success=False, error=f"No tool call named {name} found in turn {trace.turn_id}",
                error_code="TOOL_CALL_NOT_FOUND",
            )
        summary = {
            "headline": trace.headline,
            "status": trace.status,
            "duration_seconds": trace.duration_seconds,
        }
        calls = list(trace.tool_calls)
        return ToolResult(
            success=True,
            data={
                "summary_markdown": self._build_summary_markdown(
                    query=parameters["query"].strip(), turn_id=trace.turn_id, summary=summary, tool_calls=calls,
                ),
                "trace": {"turn_id": trace.turn_id, "scope": trace.scope, **summary},
                "tool_calls": calls,
            },
        )

    def _build_summary_markdown(
        self,
        *,
        query: str,
        turn_id: str,
        summary: dict[str, Any],
        tool_calls: list[dict[str, Any]],
    ) -> str:
        lines = [
            "# Trace Query Result",
            f"- Query: {query or 'recent tool execution details'}",
            f"- Turn ID: {turn_id}",
            f"- Status: {summary.get('status') or 'unknown'}",
        ]
        duration_seconds = summary.get("duration_seconds")
        if duration_seconds not in (None, ""):
            lines.append(f"- Turn Duration: {duration_seconds}s")
        headline = str(summary.get("headline") or "").strip()
        if headline:
            lines.append(f"- Headline: {headline}")
        if not tool_calls:
            lines.append("")
            lines.append("No tool calls were recorded for the resolved turn.")
            return "\n".join(lines)
        lines.append("")
        lines.append("## Tool Calls")
        for item in tool_calls:
            line = f"- {item['tool_name']}: {item['status']}"
            if item.get("duration_ms") not in (None, ""):
                line += f" | duration_ms={item['duration_ms']}"
            result_preview = str(item.get("result_preview") or "").strip()
            if result_preview:
                line += f" | result={result_preview}"
            if item.get("error"):
                line += f" | error={item['error']}"
            lines.append(line)
            arguments = item.get("arguments")
            if isinstance(arguments, dict) and arguments:
                lines.append(f"  args: {arguments}")
        return "\n".join(lines)
