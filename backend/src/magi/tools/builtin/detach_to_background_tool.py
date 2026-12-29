"""Request continuation at the next host-owned checkpoint."""

from __future__ import annotations

from typing import Any, Dict

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


def detach_arguments(parameters: dict[str, Any]) -> tuple[str, str]:
    """Resolve a stable reason and optional note for execution and display."""
    return (parameters.get("reason", "").strip() or "long_running", parameters.get("note", "").strip())


class DetachToBackgroundTool(CapabilityTool):
    """Request that the current run finish in the background."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="detach_to_background",
            description=(
                "Transfer the current task to a background worker so the "
                "user's chat turn can finish immediately. Use this when "
                "the task will clearly take a long time (deep research, "
                "broad scans, multi-step rollouts) and the user would "
                "prefer an async notification over waiting in-line. The "
                "run continues from its current point — all prior "
                "messages and tool results are preserved."
            ),
            category="system",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="reason",
                    type=ParameterType.STRING,
                    description=(
                        "Short machine label for why detaching now, e.g. "
                        "'long_running', 'deep_research', 'user_request'."
                    ),
                    required=False,
                    default="long_running",
                ),
                ToolParameter(
                    name="note",
                    type=ParameterType.STRING,
                    description=(
                        "Optional freeform note shown alongside the "
                        "background task (e.g. the summary of what is "
                        "being handed off)."
                    ),
                    required=False,
                    default="",
                ),
            ],
            examples=[
                {
                    "input": {
                        "reason": "deep_research",
                        "note": "scanning 400 commits",
                    },
                    "output": "detach_requested",
                }
            ],
            timeout=5,
            dangerous=False,
            effect_class="external_write",
            effect_replay_policy="idempotent",
            tags=["system", "background", "runtime-control"],
        )

    async def perform(
        self,
        parameters: Dict[str, Any],
        context: CapabilityContext,
    ) -> ToolResult:
        request = context.services.detach
        if request is None:
            return ToolResult(
                success=False,
                error="This invocation cannot continue in the background.",
                error_code="detach_not_supported",
            )
        already_requested = await request()
        reason, note = detach_arguments(parameters)

        return ToolResult(
            success=True,
            data={
                "status": "detach_requested",
                "reason": reason,
                "note": note,
                "already_requested": already_requested,
            },
        )
