"""Read user-owned background task state through the host capability boundary."""

from __future__ import annotations

from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


_TaskStatus = Literal[
    "pending", "running", "cancelling", "cancelled", "succeeded", "partial", "failed",
    "suspended_waiting_user",
]


class TaskQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    scope: Literal["session", "user"] = "session"
    status: _TaskStatus | None = None
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(default=0, ge=0)


class TaskQueryTool(CapabilityTool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="task_query",
            description=(
                "Read the actual status, result summary, failure, or waiting state of background tasks. "
                "Defaults to this conversation; use scope='user' for your user's tasks across conversations. "
                "Omit task_id to list recent tasks, then query an exact ID if needed. "
                "This never starts, retries, or cancels work. Use schedule for future reminders and "
                "scheduled jobs, agent for child runs, and trace_query for tool execution details. "
                "A running status does not imply a completion percentage or estimated finish time."
            ),
            category="system", effect_class="read_only", effect_replay_policy="read_only", timeout=10,
            parameters=[
                ToolParameter(name="task_id", type=ParameterType.STRING, required=False,
                              description="Exact background task ID; omit to list recent tasks."),
                ToolParameter(name="scope", type=ParameterType.STRING, required=False,
                              enum=["session", "user"], default="session",
                              description="Current conversation or all conversations of the current user."),
                ToolParameter(name="status", type=ParameterType.STRING, required=False,
                              enum=list(get_args(_TaskStatus)),
                              description="Optional status filter for listing."),
                ToolParameter(name="limit", type=ParameterType.INTEGER, required=False, default=10,
                              description="Page size from 1 to 20."),
                ToolParameter(name="offset", type=ParameterType.INTEGER, required=False, default=0,
                              description="Nonnegative offset; use next_offset from the previous page."),
            ],
            tags=["tasks", "background", "status", "results"],
        )

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        query = context.services.query_tasks
        if query is None:
            return ToolResult(success=False, error="Background task queries are unavailable", error_code="TASK_QUERY_UNAVAILABLE")
        try:
            return ToolResult(success=True, data=await query())
        except ValidationError:
            return ToolResult(success=False, error="Invalid task query parameters", error_code="INVALID_PARAMETERS")
        except PermissionError:
            return ToolResult(success=False, error="Task query requires an active user and requested conversation scope",
                              error_code="TASK_SCOPE_UNAVAILABLE")
        except LookupError:
            return ToolResult(success=False, error="Task not found in the requested scope", error_code="TASK_NOT_FOUND")
