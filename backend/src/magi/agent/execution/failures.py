"""Stable failure categories shared by execution, delivery and tracing."""

from __future__ import annotations

from magi.llm.background_budget import BackgroundBudgetExceededError
from magi.llm.error_classifier import LLMErrorKind, classify_exception
from magi.llm.provider_bridge.tool_protocol import ToolTransportUnavailable, UnexpectedToolCallError
from magi.llm.structured_output import InvalidStructuredOutput
from .task_budget import TaskBudgetExceeded

_FAILURE_CODES = {
    LLMErrorKind.RATE_LIMIT: "LLM_RATE_LIMIT",
    LLMErrorKind.AUTH: "LLM_AUTH",
    LLMErrorKind.SERVICE_UNAVAILABLE: "LLM_UNAVAILABLE",
    LLMErrorKind.TIMEOUT: "WORKER_TIMEOUT",
    LLMErrorKind.CONTENT_INSPECTION_FAILED: "CONTENT_INSPECTION_FAILED",
}


def execution_failure_code(exc: BaseException) -> str:
    """Keep raw provider messages out of trace, model history and chat failures."""
    if isinstance(exc, BackgroundBudgetExceededError):
        return exc.decision.reason or "background_usage_unknown"
    if isinstance(exc, ToolTransportUnavailable):
        return "tool_calls_unsupported"
    if isinstance(exc, UnexpectedToolCallError):
        return "UNEXPECTED_TOOL_CALL"
    if isinstance(exc, InvalidStructuredOutput):
        return "EMPTY_FINAL_RESPONSE" if exc.blank else "INVALID_STRUCTURED_OUTPUT"
    if isinstance(exc, TaskBudgetExceeded):
        return "TASK_BUDGET_EXCEEDED"
    if isinstance(exc, Exception):
        return _FAILURE_CODES.get(classify_exception(exc).kind, "EXECUTION_ERROR")
    return "EXECUTION_ERROR"
