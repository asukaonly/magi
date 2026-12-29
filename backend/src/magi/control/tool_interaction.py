"""One host owner for principal, background eligibility and question dispatch."""

from __future__ import annotations

from magi_plugin_sdk.capability_tools import AskOutcome
from magi_plugin_sdk.deadline import remaining_seconds

from magi.config import get_user_preference
from magi.core.tool_capabilities import ControlAskRequest
from magi.core.tool_context import ToolExecutionContext


def _background(context: ToolExecutionContext) -> bool:
    return (
        context.execution_preset == "background"
        or context.agent_id.startswith("background:")
        or context.env_vars.get("intent", "").startswith("background")
    )


def ask_allowed(context: ToolExecutionContext) -> bool:
    """A scheduler or unapproved background task cannot initiate a question."""
    if context.invocation and context.invocation.trigger not in {"user", "model"}:
        return False
    return (
        not _background(context)
        or "allow_ask_in_background" in context.enabled_features
        or get_user_preference("allow_ask_in_background", False) is True
    )


async def ask(
    context: ToolExecutionContext,
    *,
    question: str,
    options: list[str],
    allow_free_text: bool,
    timeout_seconds: float,
) -> AskOutcome:
    """Bind a validated user-facing request to the original host invocation."""
    if not context.caller_session_id:
        raise RuntimeError("A question requires an active session")
    if not ask_allowed(context):
        raise RuntimeError("A background question requires an interactive invocation and explicit opt-in")
    interaction = context.capabilities.interaction if context.capabilities else None
    if interaction is None:
        raise RuntimeError("A question requires the interaction capability")
    if await context.is_cancelled():
        return AskOutcome(answered=False, answer=None, resolution="cancelled", timed_out=False)
    background = _background(context)
    task_id = context.agent_id.removeprefix("background:").strip() if context.agent_id.startswith("background:") else ""
    return await interaction(ControlAskRequest(
        session_id=context.caller_session_id,
        user_id=context.caller_user_id or None,
        turn_id=context.env_vars.get("turn_id", "").strip() or None,
        question=question,
        options=options,
        allow_free_text=allow_free_text,
        timeout_seconds=remaining_seconds(timeout_seconds),
        background=background,
        background_task_id=task_id or None,
        background_port=context.capabilities.background if background and context.capabilities else None,
        cancellation=context.cancellation,
    ))
