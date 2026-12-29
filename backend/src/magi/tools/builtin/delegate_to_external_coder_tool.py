"""delegate_to_external_coder - hand a coding task to an external CLI."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.tools import ParameterType, ToolParameter, ToolResult, ToolSchema

LOCAL_ADAPTERS = ("claude_code", "codex")


def _delegate_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="prompt",
            type=ParameterType.STRING,
            description=(
                "Natural-language task description. Include the "
                "acceptance criterion explicitly."
            ),
            required=True,
        ),
        ToolParameter(
            name="files_hint",
            type=ParameterType.ARRAY,
            array_item_type=ParameterType.STRING,
            description=(
                "Optional: relative paths the external agent should " "look at first."
            ),
            required=False,
        ),
        ToolParameter(
            name="adapter",
            type=ParameterType.STRING,
            description=(
                "Which built-in CLI or connected external-agent provider to use. "
                "'auto' picks the configured default."
            ),
            required=False,
            default="auto",
        ),
        ToolParameter(
            name="model",
            type=ParameterType.STRING,
            description="Optional model override passed to the adapter.",
            required=False,
        ),
        ToolParameter(
            name="timeout_s",
            type=ParameterType.INTEGER,
            description="Hard timeout for the delegation (60-3600 seconds).",
            required=False,
            min_value=60,
            max_value=3600,
        ),
        ToolParameter(
            name="dry_run",
            type=ParameterType.BOOLEAN,
            description=(
                "If true: run the probe/worktree/bundle pipeline without "
                "actually spawning the external CLI."
            ),
            required=False,
            default=False,
        ),
    ]


def _delegate_metadata() -> dict[str, Any]:
    return {
        "task_intents": ["implement_feature", "apply_change"],
        "domains": ["codebase"],
        "operations": ["edit"],
        "tool_hint": (
            "Use for a multi-file coding task with a clear acceptance criterion."
        ),
    }


class DelegateToExternalCoderTool(CapabilityTool):
    """Advertise a live adapter catalog and execute only a bound delegation."""

    adapter_names: Callable[[], tuple[str, ...]] | None = None

    def get_schema(self) -> ToolSchema:
        schema = super().get_schema().model_copy(deep=True)
        providers = self.adapter_names() if self.adapter_names is not None else ()
        for parameter in schema.parameters:
            if parameter.name == "adapter":
                parameter.enum = list(dict.fromkeys(("auto", *LOCAL_ADAPTERS, *providers)))
        return schema

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="delegate_to_external_coder",
            description=(
                "Delegate a coding task to Claude Code, Codex, or a connected "
                "external-agent provider. Use for: multi-file refactors, new features, bug "
                "fixes that need iterative typecheck/test cycles. The external "
                "tool runs in an isolated git worktree under "
                ".magi/sessions/<sid>/worktrees/<delegation_id>/; the result "
                "returns as a unified diff and a summary."
            ),
            category="agent",
            version="1.0.0",
            author="Magi Team",
            parameters=_delegate_parameters(),
            timeout=3600,
            dangerous=True,
            effect_class="external_write",
            effect_replay_policy="reconcilable",
            tags=["agent", "delegate", "code"],
            metadata=_delegate_metadata(),
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return False, error
        schema = self.get_schema()
        if parameters.keys() - {item.name for item in schema.parameters}:
            return False, "Unexpected code delegation parameters"
        if not parameters["prompt"].strip():
            return False, "A non-empty prompt is required"
        if any(not isinstance(path, str) for path in parameters.get("files_hint", [])):
            return False, "files_hint must be a list of strings"
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        operation = context.services.delegate
        return await operation() if operation else unavailable()


__all__ = ["DelegateToExternalCoderTool"]
