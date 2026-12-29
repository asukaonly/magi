"""Bound operations for a single user question or continuation request."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices

from magi.control.tool_interaction import ask
from magi.core.tool_context import ToolExecutionContext
from .builtin.ask_user_question_tool import question_timeout
from .builtin.detach_to_background_tool import detach_arguments

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def question_service(
    scope: InvocationScope, context: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    operation = partial(
        ask, context,
        question=parameters["question"].strip(), options=[item.strip() for item in parameters.get("options", ())],
        allow_free_text=parameters.get("allow_free_text", True), timeout_seconds=question_timeout(parameters),
    )
    return CapabilityServices(ask=scope.once(operation))


def detach_service(
    scope: InvocationScope, context: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    port = context.capabilities.detach if context.capabilities else None
    if port is None or not port.is_available():
        return CapabilityServices()
    reason, note = detach_arguments(parameters)

    async def request() -> bool:
        already_requested = port.is_requested()
        if not already_requested:
            port.request(reason=reason, requested_by="llm", note=note)
        return already_requested

    return CapabilityServices(detach=scope.once(request))
