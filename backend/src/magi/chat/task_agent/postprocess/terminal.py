"""Map execution outcomes to terminal chat records and localized notices."""

from __future__ import annotations

from dataclasses import dataclass

from magi.agent.response_rhythm import strip_segmentation_sentinel
from magi.agent.task_agents.common import AgentRunExecutionResult, ExecutionResult
from magi.core.chat_read_models import assistant_delivery_state
from magi.i18n import catalog_reply_locale, get_current_language, t

_NOTICE_KEYS = {
    "LLM_RATE_LIMIT": "rate_limit",
    "LLM_AUTH": "auth_failed",
    "LLM_UNAVAILABLE": "service_unavailable",
    "WORKER_TIMEOUT": "timed_out",
    "TASK_BUDGET_EXCEEDED": "execution_limit_reached",
    "attachments_unsupported": "image_unsupported",
    "attachment_observation_failed": "image_failed",
    "tool_calls_unsupported": "tool_unsupported",
    "UNEXPECTED_TOOL_CALL": "tool_protocol_error",
    "tool_schema_limit_exceeded": "tool_unsupported",
    "tool_schema_token_limit_exceeded": "tool_unsupported",
    "required_tool_unavailable": "tool_unavailable",
    "authorization_changed": "authorization_changed",
    "reasoning_changed": "reasoning_changed",
    "instruction_changed": "instruction_changed",
    "handoff_failed": "handoff_failed",
}


def failure_notice(code: str, *, user_input: str = "", blocked: bool = False) -> str:
    """Render a receipt without exposing provider diagnostics or encouraging a blind retry."""
    language = get_current_language(default="") or (catalog_reply_locale(user_input) if user_input else None)
    if code == "context_window_exceeded":
        return t("chat.context_window_exceeded", language=language)
    key = _NOTICE_KEYS.get(code, "execution_blocked" if blocked else "execution_failed")
    return t(f"chat.delivery.{key}", language=language)


@dataclass(frozen=True, slots=True)
class TerminalReply:
    status: str
    error: str | None
    raw_text: str
    text: str


def response_state(result: ExecutionResult) -> str:
    if not isinstance(result, AgentRunExecutionResult):
        return "completed"
    outcome = result.execution_outcome
    return assistant_delivery_state(
        str(outcome.get("status") or ""), outcome.get("delivery_status"), outcome.get("failure_reason"),
    )


def terminal_reply(result: ExecutionResult, *, user_input: str) -> TerminalReply:
    """Project an admitted reply after cancellation and successful handoff have been handled."""
    raw = result.response_text.strip()
    text = strip_segmentation_sentinel(raw)
    status = response_state(result)
    if status == "completed" or not isinstance(result, AgentRunExecutionResult):
        return TerminalReply("completed", None, raw, text)
    outcome = result.execution_outcome
    if status in {"uncertain", "partial"}:
        code = outcome.get("failure_reason") or outcome.get("stop_reason") or status
        if outcome.get("stop_reason") == "task_budget_exhausted" and text:
            return TerminalReply(status, code, raw, text)
        if status == "uncertain" and text and outcome.get("status") in {"blocked", "failed"}:
            return TerminalReply(status, code, raw, text)
        key = "execution_uncertain" if status == "uncertain" else (
            "execution_stalled" if code == "no_tool_progress" else "execution_partial"
        )
        language = get_current_language(default="") or catalog_reply_locale(user_input)
        notice = t(f"chat.delivery.{key}", language=language)
        visible = f"{notice}\n\n{text}" if text and status == "partial" else notice
        return TerminalReply(status, code, visible, visible)
    blocked = status in {"blocked", "suspended"}
    if status == "detached":
        # Successful handoff returns a separate launch acknowledgement.
        code = "handoff_failed"
    elif blocked or status == "failed":
        code = outcome.get("failure_reason") or status
        if text and status != "suspended":
            return TerminalReply("blocked" if blocked else "failed", code, raw, text)
    else:
        code = "EXECUTION_ERROR"
    notice = failure_notice(code, user_input=user_input, blocked=blocked)
    return TerminalReply("blocked" if blocked else "failed", code, notice, notice)
