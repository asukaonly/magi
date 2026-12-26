"""Logging helpers for function-calling LLM calls."""

from __future__ import annotations

import logging
from typing import Any

from ....config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from ....utils.llm_logger import get_llm_logger, log_llm_request, log_llm_response

logger = logging.getLogger(__name__)
llm_logger = get_llm_logger("function_calling")


def log_tools_llm_request(
    *,
    request_id: str,
    model_name: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> None:
    log_llm_request(
        llm_logger,
        request_id=request_id,
        model=model_name,
        system_prompt=system_prompt,
        messages=messages,
        cache_boundary=SYSTEM_PROMPT_CACHE_BOUNDARY,
        tool_count=len(tools),
        tool_names=[str(tool.get("function", {}).get("name", "")) for tool in tools],
    )


def log_tools_llm_success(
    *,
    request_id: str,
    result: dict[str, Any],
    duration_ms: int,
) -> None:
    log_llm_response(
        llm_logger,
        request_id=request_id,
        response=str(result.get("content") or ""),
        tool_call_count=len(result.get("tool_calls") or []),
        success=True,
        duration_ms=duration_ms,
    )


def log_tools_llm_failure(
    *,
    request_id: str,
    model_name: str,
    tool_count: int,
    exc: Exception,
    duration_ms: int,
) -> None:
    log_llm_response(
        llm_logger,
        request_id=request_id,
        response="",
        success=False,
        error=str(exc),
        duration_ms=duration_ms,
    )
    logger.error(
        "[FunctionCalling] LLM call failed | request_id=%s | model=%s | tool_count=%d | error_type=%s",
        request_id, model_name, tool_count, type(exc).__name__,
    )


def log_final_llm_request(
    *,
    request_id: str,
    model_name: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
) -> None:
    log_llm_request(
        llm_logger,
        request_id=request_id,
        model=model_name,
        system_prompt=system_prompt,
        messages=messages,
        cache_boundary=SYSTEM_PROMPT_CACHE_BOUNDARY,
    )


def log_final_llm_success(
    *,
    request_id: str,
    content: str,
    duration_ms: int,
    metadata: dict[str, Any],
) -> None:
    log_llm_response(
        llm_logger,
        request_id=request_id,
        response=content,
        success=True,
        duration_ms=duration_ms,
        fallback_reason="function_calling_final_response_without_tools",
        finish_reason=metadata.get("finish_reason"),
        has_content=bool(content),
        tool_call_count=metadata.get("tool_call_count", 0),
    )


def log_final_llm_failure(
    *,
    request_id: str,
    exc: Exception,
    duration_ms: int,
) -> None:
    log_llm_response(
        llm_logger,
        request_id=request_id,
        response="",
        success=False,
        error=str(exc),
        duration_ms=duration_ms,
        fallback_reason="function_calling_final_response_without_tools",
    )


__all__ = [
    "log_final_llm_failure",
    "log_final_llm_request",
    "log_final_llm_success",
    "log_tools_llm_failure",
    "log_tools_llm_request",
    "log_tools_llm_success",
]
