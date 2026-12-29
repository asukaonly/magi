"""Ask a blocking question through a host-bound operation."""

from __future__ import annotations

import math
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

_DEFAULT_TIMEOUT_SECONDS = 300.0


def question_timeout(parameters: dict[str, Any]) -> float:
    """Read the declared ask timeout after schema validation."""
    return float(parameters.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS))


def _ask_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="question",
            type=ParameterType.STRING,
            description=(
                "The question to ask the user. Write it in the "
                "conversation language."
            ),
            required=True,
        ),
        ToolParameter(
            name="options",
            type=ParameterType.ARRAY,
            array_item_type=ParameterType.STRING,
            description=(
                "Optional list of suggested answers. Keep them "
                "in the same language as the question unless the "
                "user explicitly requested otherwise."
            ),
            required=False,
        ),
        ToolParameter(
            name="allow_free_text",
            type=ParameterType.BOOLEAN,
            description=(
                "Whether the user may type a freeform reply "
                "instead of picking an option. Defaults to true."
            ),
            required=False,
            default=True,
        ),
        ToolParameter(
            name="timeout_seconds",
            type=ParameterType.FLOAT,
            description=("Max seconds to wait for an answer. Defaults to 300."),
            required=False,
            default=_DEFAULT_TIMEOUT_SECONDS,
            min_value=1,
            max_value=3600,
        ),
    ]


def _ask_metadata() -> dict[str, Any]:
    return {
        "task_intents": ["clarify_requirement"],
        "domains": ["user"],
        "operations": ["clarify"],
        "query_shapes": ["blocking_decision", "missing_preference"],
        "tool_hint": (
            "Use only when a missing user decision blocks safe "
            "progress or would likely cause rework. Write the "
            "question and options in the conversation language."
        ),
    }


class AskUserQuestionTool(CapabilityTool):
    """Ask the user a single question and wait for the answer."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="ask_user_question",
            description=(
                "Ask the user a clarifying question in the "
                "conversation language and wait for their reply. Use sparingly — only when proceeding "
                "without the answer would cause rework. Provide "
                "optional multiple-choice ``options``; the user can "
                "still answer freely unless ``allow_free_text`` is "
                "false. The call returns the user's reply as a string."
            ),
            category="control",
            effect_class="external_write",
            effect_replay_policy="non_idempotent",
            parameters=_ask_parameters(),
            tags=["control", "ask"],
            timeout=3600,
            metadata=_ask_metadata(),
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return valid, error
        if not parameters["question"].strip():
            return False, "A question must include text"
        options = parameters.get("options", [])
        if any(not isinstance(item, str) or not item.strip() for item in options):
            return False, "Question options must be non-empty strings"
        if not options and parameters.get("allow_free_text") is False:
            return False, "A choice-only question requires options"
        if isinstance(parameters.get("timeout_seconds"), bool) or not math.isfinite(question_timeout(parameters)):
            return False, "Question timeout must be a finite duration"
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        ask = context.services.ask
        if ask is None:
            return unavailable()
        try:
            outcome = await ask()
        except RuntimeError as exc:
            return ToolResult(success=False, error=str(exc))
        if outcome.resolution == "cancelled":
            return ToolResult(success=False, error="run cancelled before answer", error_code=ToolErrorCode.CANCELLED.value)
        if outcome.timed_out:
            timeout = question_timeout(parameters)
            return ToolResult(
                success=False, error=f"no answer within {timeout:.0f}s", error_code=ToolErrorCode.TIMEOUT.value,
            )
        return ToolResult(success=True, data={"answer": outcome.answer or ""})
