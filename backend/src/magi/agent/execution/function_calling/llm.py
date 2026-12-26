"""LLM invocation entry points for function-calling execution."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, Dict, List, NamedTuple, Optional, Protocol, TypeVar, cast

import httpx

from ....config.models import ThinkingDepth
from ....llm.base import LLMAdapter
from ....llm.model_context import automatic_output_reserve, unknown_model_context
from ....llm.output_limit import OutputLimitReached
from ....llm.error_classifier import is_rate_limit_exception
from ....llm.stream_errors import IncompleteStreamError
from ....llm.streaming_events import LLMStreamEvent, emit_stream_event
from ....llm.window_budget import build_context_window_budget, measure_provider_prompt_usage
from ....core.logger import get_logger

from ....llm.cancellable_client import (
    CancellationRaised,
    RetractRaised,
)
from ....llm.provider_bridge import LLMProviderBridge
from ....memory.privacy_filter import (
    is_local_llm_endpoint,
    redact_cloud_egress_text,
    resolve_privacy_filter_settings,
)
from ....runtime_trace.context_sent import (
    build_context_sent_snapshot,
    get_context_sent_store,
)
from ..context_compactor import ContextCompactor
from ..model_attempt import ModelDecision
from ..task_budget import consume_task_llm_calls, reserve_task_llm_calls
from magi.control.run_control import RunControl
from .llm_invocation import (
    FinalProviderCallResult,
    FunctionCallingLlmRequest,
    LlmInvocationHostProtocol,
    ToolsProviderCallResult,
    call_provider_with_tools,
    call_provider_without_tools,
    pre_poll_run_control,
    resolve_llm_timeout,
    resolve_tools_request_kind,
)
from .llm_logging import (
    log_final_llm_failure,
    log_final_llm_request,
    log_final_llm_success,
    log_tools_llm_failure,
    log_tools_llm_request,
    log_tools_llm_success,
)
from .llm_payloads import build_llm_response_payload, build_llm_trace

_Result = TypeVar("_Result")
logger = get_logger(__name__)


class _LlmHostProtocol(Protocol):
    llm: LLMAdapter | None
    provider_bridge: LLMProviderBridge
    _context_compactor: ContextCompactor
    _RATE_LIMIT_BACKOFF_SECONDS: tuple[float, ...]

    @property
    def dispatch_check(self) -> Callable[[], Awaitable[None]] | None: ...

    def _resolve_llm(self) -> LLMAdapter: ...


class _PreparedLlmCall(NamedTuple):
    host: _LlmHostProtocol
    request_id: str
    start_time: float
    llm: LLMAdapter


@dataclass(frozen=True, slots=True)
class _ToolsLlmCallParams:
    system_prompt: str
    messages: List[Dict]
    tools: List[Dict]
    thinking_depth: ThinkingDepth
    timeout_seconds: Optional[float]
    session_id: Optional[str]
    turn_id: Optional[str]
    execution_preset: str
    execution_agent_id: str
    iteration: int | None
    control: RunControl | None
    decision: ModelDecision | None


@dataclass(frozen=True, slots=True)
class _FinalLlmCallParams:
    system_prompt: str
    messages: List[Dict]
    thinking_depth: ThinkingDepth
    json_mode: bool
    timeout_seconds: Optional[float]
    session_id: Optional[str]
    turn_id: Optional[str]
    execution_preset: str
    execution_agent_id: str
    iteration: int | None
    control: RunControl | None
    decision: ModelDecision | None


class FunctionCallingLlmMixin:
    """Call the configured LLM for tool and final-response turns."""

    async def _call_llm_with_tools(
        self,
        system_prompt: str,
        messages: List[Dict],
        tools: List[Dict],
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
        timeout_seconds: Optional[float] = None,
        session_id: Optional[str] = None,
        turn_id: Optional[str] = None,
        execution_preset: str = "unknown",
        execution_agent_id: str = "chat_agent",
        iteration: int | None = None,
        control: RunControl | None = None,
        decision: ModelDecision | None = None,
    ) -> Dict[str, Any]:
        """Call the provider with the current tool surface."""
        params = _ToolsLlmCallParams(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            thinking_depth=thinking_depth,
            timeout_seconds=timeout_seconds,
            session_id=session_id,
            turn_id=turn_id,
            execution_preset=execution_preset,
            execution_agent_id=execution_agent_id,
            iteration=iteration,
            control=control,
            decision=decision,
        )
        return await _call_llm_with_tools_params(self, params)

    async def _call_llm_without_tools(
        self,
        system_prompt: str,
        messages: List[Dict],
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
        json_mode: bool = False,
        timeout_seconds: Optional[float] = None,
        session_id: Optional[str] = None,
        turn_id: Optional[str] = None,
        execution_preset: str = "unknown",
        execution_agent_id: str = "chat_agent",
        iteration: int | None = None,
        control: RunControl | None = None,
        decision: ModelDecision | None = None,
    ) -> Dict[str, Any]:
        """Call the provider for the final assistant response."""
        params = _FinalLlmCallParams(
            system_prompt=system_prompt,
            messages=messages,
            thinking_depth=thinking_depth,
            json_mode=json_mode,
            timeout_seconds=timeout_seconds,
            session_id=session_id,
            turn_id=turn_id,
            execution_preset=execution_preset,
            execution_agent_id=execution_agent_id,
            iteration=iteration,
            control=control,
            decision=decision,
        )
        return await _call_llm_without_tools_params(self, params)

    @staticmethod
    def _resolve_llm_timeout(
        timeout_seconds: Optional[float],
        *,
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
    ) -> Optional[float]:
        return resolve_llm_timeout(timeout_seconds, thinking_depth=thinking_depth)

    def _build_llm_trace(
        self,
        *,
        metadata: Dict[str, Any] | None,
        thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
        duration_ms: int,
        model_name: str,
        provider_name: str,
    ) -> Dict[str, Any]:
        return build_llm_trace(
            metadata=metadata,
            thinking_depth=thinking_depth,
            duration_ms=duration_ms,
            model_name=model_name,
            provider_name=provider_name,
        )


async def _prepare_llm_call(
    owner: object,
    control: RunControl | None,
) -> _PreparedLlmCall:
    await pre_poll_run_control(control)
    host = cast(_LlmHostProtocol, owner)
    # The run's model must stay paired with the capacity checked before this call.
    llm = getattr(host, "llm", None) or host._resolve_llm()
    await consume_task_llm_calls()
    return _PreparedLlmCall(
        host=host,
        request_id=uuid.uuid4().hex,
        start_time=time.time(),
        llm=llm,
    )


def _redact_messages_for_cloud_egress(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    changed = False
    sanitized: list[dict[str, Any]] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            sanitized.append(msg)
            continue
        content = msg.get("content")
        if isinstance(content, str):
            redacted_text, text_changed = redact_cloud_egress_text(content)
            changed = changed or text_changed
            sanitized.append({**msg, "content": redacted_text} if text_changed else msg)
        elif isinstance(content, list):
            next_blocks: list[Any] = []
            block_any_changed = False
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    redacted_text, text_changed = redact_cloud_egress_text(block["text"])
                    if text_changed:
                        block_any_changed = True
                        next_blocks.append({**block, "text": redacted_text})
                    else:
                        next_blocks.append(block)
                else:
                    next_blocks.append(block)
            changed = changed or block_any_changed
            sanitized.append({**msg, "content": next_blocks} if block_any_changed else msg)
        else:
            sanitized.append(msg)
    return sanitized, changed


def _apply_cloud_egress_guard_and_record_context(
    llm: LLMAdapter,
    request: FunctionCallingLlmRequest,
) -> FunctionCallingLlmRequest:
    provider_name = str(getattr(llm, "provider_name", "") or "unknown")
    model_name = str(getattr(llm, "model_name", "") or "unknown")
    base_url = getattr(llm, "base_url", None)
    is_local = is_local_llm_endpoint(base_url)

    privacy_cfg = resolve_privacy_filter_settings()
    redacted = False
    effective_request = request
    if (not is_local) and privacy_cfg.enabled and privacy_cfg.redact_cloud_egress:
        safe_system, sys_changed = redact_cloud_egress_text(request.system_prompt)
        safe_messages, msg_changed = _redact_messages_for_cloud_egress(request.messages)
        redacted = bool(sys_changed or msg_changed)
        if redacted:
            effective_request = replace(
                request,
                system_prompt=safe_system,
                messages=safe_messages,
            )

    if effective_request.turn_id:
        get_context_sent_store().record(
            session_id=effective_request.session_id,
            turn_id=effective_request.turn_id,
            snapshot=build_context_sent_snapshot(
                provider=provider_name,
                model=model_name,
                is_local_provider=is_local,
                redacted=redacted,
                system_prompt=effective_request.system_prompt,
                messages=effective_request.messages,
            ),
        )
    return effective_request


async def _call_llm_with_tools_params(
    owner: object,
    params: _ToolsLlmCallParams,
) -> Dict[str, Any]:
    prepared = await _prepare_llm_call(owner, params.control)
    model_name = prepared.llm.model_name
    request = _apply_cloud_egress_guard_and_record_context(
        prepared.llm,
        _build_tools_request(prepared.request_id, params),
    )

    log_tools_llm_request(
        request_id=prepared.request_id,
        model_name=model_name,
        system_prompt=request.system_prompt,
        messages=request.messages,
        tools=params.tools,
    )

    try:
        call_result = await _call_with_generation_recovery(
            prepared, request, control=params.control, decision=params.decision, tools=params.tools,
            invoke=lambda attempt: call_provider_with_tools(
                cast(LlmInvocationHostProtocol, prepared.host), attempt, tools=params.tools,
            ),
        )
        duration_ms = _elapsed_ms(prepared.start_time)
        result = _build_tools_result(
            prepared=prepared,
            call_result=call_result,
            thinking_depth=params.thinking_depth,
            duration_ms=duration_ms,
        )
        log_tools_llm_success(
            request_id=prepared.request_id,
            result=result,
            duration_ms=duration_ms,
        )
        return result
    except Exception as exc:
        duration_ms = _elapsed_ms(prepared.start_time)
        log_tools_llm_failure(
            request_id=prepared.request_id,
            model_name=model_name,
            tools=params.tools,
            exc=exc,
            duration_ms=duration_ms,
        )
        raise


async def _call_llm_without_tools_params(
    owner: object,
    params: _FinalLlmCallParams,
) -> Dict[str, Any]:
    prepared = await _prepare_llm_call(owner, params.control)
    model_name = prepared.llm.model_name
    request = _apply_cloud_egress_guard_and_record_context(
        prepared.llm,
        _build_final_response_request(prepared.request_id, params),
    )

    log_final_llm_request(
        request_id=prepared.request_id,
        model_name=model_name,
        system_prompt=request.system_prompt,
        messages=request.messages,
    )

    try:
        call_result = await _call_with_generation_recovery(
            prepared, request, control=params.control, decision=params.decision, tools=[],
            invoke=lambda attempt: call_provider_without_tools(
                cast(LlmInvocationHostProtocol, prepared.host), attempt,
                json_mode=params.json_mode, control=params.control,
            ),
        )
        duration_ms = _elapsed_ms(prepared.start_time)
        log_final_llm_success(
            request_id=prepared.request_id,
            content=call_result.content,
            duration_ms=duration_ms,
            metadata=_provider_response_metadata(call_result),
        )
        return _build_final_result(
            prepared=prepared,
            call_result=call_result,
            thinking_depth=params.thinking_depth,
            duration_ms=duration_ms,
        )
    except (CancellationRaised, RetractRaised):
        raise
    except Exception as exc:
        duration_ms = _elapsed_ms(prepared.start_time)
        log_final_llm_failure(
            request_id=prepared.request_id,
            exc=exc,
            duration_ms=duration_ms,
        )
        raise


def _is_blank_chat_step(request: FunctionCallingLlmRequest, result: object) -> bool:
    """Require a clean provider stop, not just a blanked or stripped completion."""
    if request.execution_preset != "chat" or request.request_kind != "function_calling:chat_tools":
        return False
    if not isinstance(result, ToolsProviderCallResult):
        return False
    response = result.provider_response
    metadata = response.metadata or {}
    return (
        metadata.get("blank_chat_stop") is True and metadata.get("finish_reason") == "stop"
        and not response.tool_calls and not response.assistant_message and not response.content.strip()
    )


async def _call_with_generation_recovery(
    prepared: _PreparedLlmCall,
    request: FunctionCallingLlmRequest,
    *,
    control: RunControl | None,
    tools: list[dict[str, Any]],
    invoke: Callable[[FunctionCallingLlmRequest], Awaitable[_Result]],
    decision: ModelDecision | None = None,
) -> _Result:
    profile = getattr(prepared.host, "_active_model_context", None) or unknown_model_context(prepared.llm)
    budget = build_context_window_budget(profile)
    delays = getattr(prepared.host, "_RATE_LIMIT_BACKOFF_SECONDS", (1.0, 2.0, 4.0, 8.0))
    decision = decision or ModelDecision(None, request.iteration or 0, 0, request.request_kind)
    retry_reason = None
    for attempt in range(max(2, len(delays)) + 1):
        next_limit = request.max_tokens
        delay = 0.0
        try:
            async with decision.attempt(
                request_id=request.request_id, number=attempt + 1, retry_reason=retry_reason,
            ) as fields:
                result = await invoke(replace(request, attribution=fields))
                if decision.journal is not None and prepared.host.dispatch_check:
                    await prepared.host.dispatch_check()
                usage = getattr(getattr(result, "provider_response", None), "usage", None)
                if usage is not None:
                    fields.update(
                        usage_available=True, input_tokens=usage.prompt_tokens,
                        output_tokens=usage.completion_tokens, reasoning_tokens=usage.reasoning_tokens,
                    )
        except Exception as exc:
            if isinstance(exc, OutputLimitReached):
                if attempt >= 2:
                    raise
                used = max(request.max_tokens or 0, exc.token_count("completion_tokens"))
                reserve = automatic_output_reserve(profile)
                next_limit = max(reserve, used * 2) if used else (profile.max_output_tokens or reserve * 2)
                usage = measure_provider_prompt_usage(
                    budget, request.messages,
                    prompt_overhead={"system_prompt": request.system_prompt, "tools": tools},
                    observed_input_tokens=exc.token_count("prompt_tokens"),
                )
                next_limit = min(
                    next_limit, profile.max_output_tokens or next_limit,
                    budget.context_window - usage.estimated_tokens - 1_024,
                )
                if next_limit <= (used or reserve):
                    raise
                retry_reason = "output_limit_retry"
            elif is_rate_limit_exception(exc):
                if attempt >= len(delays):
                    raise
                delay = delays[attempt]
                retry_reason = "rate_limit_retry"
            elif isinstance(
                exc,
                (IncompleteStreamError, httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError),
            ):
                # SDK request retries do not cover failures while consuming an open stream.
                if attempt >= 2:
                    raise
                delay = (1.0, 2.0)[attempt]
                retry_reason = "stream_retry"
            else:
                raise
        else:
            if attempt or not _is_blank_chat_step(request, result):
                return result
            retry_reason = "blank_chat_retry"

        await _wait_for_generation_retry(delay, control)
        if request.request_kind == "function_calling:final_response":
            await consume_task_llm_calls()
        else:
            # Tool decisions must leave the prepaid final-answer call untouched.
            await reserve_task_llm_calls()
        logger.warning(
            "Retrying model generation",
            request_id=request.request_id, attempt=attempt + 1,
            max_tokens=next_limit, reason=retry_reason,
        )
        # Regenerate only this model step; no partial tool call enters execution/history.
        await emit_stream_event(LLMStreamEvent(kind="text_reset", step_label=retry_reason))
        request = replace(request, request_id=uuid.uuid4().hex, max_tokens=next_limit)
    raise AssertionError("Generation recovery loop exited without a result")


async def _wait_for_generation_retry(delay: float, control: RunControl | None) -> None:
    await pre_poll_run_control(control)
    while delay > 0:
        interval = min(delay, 0.1) if control is not None else delay
        await asyncio.sleep(interval)
        delay -= interval
        await pre_poll_run_control(control)


def _build_tools_request(
    request_id: str,
    params: _ToolsLlmCallParams,
) -> FunctionCallingLlmRequest:
    return FunctionCallingLlmRequest(
        request_id=request_id,
        request_kind=resolve_tools_request_kind(
            execution_agent_id=params.execution_agent_id,
            execution_preset=params.execution_preset,
        ),
        system_prompt=params.system_prompt,
        messages=params.messages,
        thinking_depth=params.thinking_depth,
        timeout_seconds=params.timeout_seconds,
        session_id=params.session_id,
        turn_id=params.turn_id,
        execution_agent_id=params.execution_agent_id,
        execution_preset=params.execution_preset,
        iteration=params.iteration,
    )


def _build_tools_result(
    *,
    prepared: _PreparedLlmCall,
    call_result: ToolsProviderCallResult,
    thinking_depth: ThinkingDepth,
    duration_ms: int,
) -> Dict[str, Any]:
    return build_llm_response_payload(
        provider_response=call_result.provider_response,
        content=call_result.provider_response.content,
        streamed=call_result.streamed,
        context_compactor=prepared.host._context_compactor,
        thinking_depth=thinking_depth,
        duration_ms=duration_ms,
        model_name=prepared.llm.model_name,
        provider_name=prepared.llm.provider_name,
    )


def _build_final_response_request(
    request_id: str,
    params: _FinalLlmCallParams,
) -> FunctionCallingLlmRequest:
    return FunctionCallingLlmRequest(
        request_id=request_id,
        request_kind="function_calling:final_response",
        system_prompt=params.system_prompt,
        messages=params.messages,
        thinking_depth=params.thinking_depth,
        timeout_seconds=params.timeout_seconds,
        session_id=params.session_id,
        turn_id=params.turn_id,
        execution_agent_id=params.execution_agent_id,
        execution_preset=params.execution_preset,
        iteration=params.iteration,
    )


def _provider_response_metadata(
    call_result: FinalProviderCallResult,
) -> Dict[str, Any]:
    if call_result.provider_response is None:
        return {}
    return dict(call_result.provider_response.metadata or {})


def _build_final_result(
    *,
    prepared: _PreparedLlmCall,
    call_result: FinalProviderCallResult,
    thinking_depth: ThinkingDepth,
    duration_ms: int,
) -> Dict[str, Any]:
    return build_llm_response_payload(
        provider_response=call_result.provider_response,
        content=call_result.content,
        streamed=call_result.streamed,
        context_compactor=prepared.host._context_compactor,
        thinking_depth=thinking_depth,
        duration_ms=duration_ms,
        model_name=prepared.llm.model_name,
        provider_name=prepared.llm.provider_name,
    )


def _elapsed_ms(start_time: float) -> int:
    return int((time.time() - start_time) * 1000)
