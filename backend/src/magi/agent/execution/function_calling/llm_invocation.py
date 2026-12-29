"""Provider-call variants for function-calling LLM execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, cast

from ....config.models import ThinkingDepth
from ....llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderUsage, ToolStreamResult
from ....llm.streaming_events import get_stream_sink
from ....runtime_trace import enrich_event_context_with_turn_trace

THINKING_LLM_TIMEOUT_SECONDS = 180.0


class LlmInvocationHostProtocol(Protocol):
    provider_bridge: LLMProviderBridge


@dataclass(frozen=True, slots=True)
class FunctionCallingLlmRequest:
    request_id: str
    request_kind: str
    system_prompt: str
    messages: list[dict[str, Any]]
    thinking_depth: ThinkingDepth
    timeout_seconds: float | None
    session_id: str | None
    turn_id: str | None
    execution_agent_id: str
    execution_preset: str
    iteration: int | None
    max_tokens: int | None = None
    attribution: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ToolsProviderCallResult:
    provider_response: Any
    streamed: bool


@dataclass(frozen=True, slots=True)
class FinalProviderCallResult:
    content: str
    provider_response: ProviderResponse
    streamed: bool


def build_llm_event_context(request: FunctionCallingLlmRequest) -> dict[str, Any]:
    context = {
        **(request.attribution or {}),
        "request_id": request.request_id,
        "request_kind": request.request_kind,
        "session_id": request.session_id,
        "turn_id": request.turn_id,
        "agent_id": request.execution_agent_id,
        "correlation_id": request.turn_id,
        "execution_preset": request.execution_preset,
    }
    normalized_turn_id = str(request.turn_id or "").strip()
    if normalized_turn_id and request.iteration is not None and request.iteration > 0:
        context["parent_span_id"] = f"{normalized_turn_id}:iteration:{request.iteration}"
    return cast(dict[str, Any], enrich_event_context_with_turn_trace(context))


def resolve_tools_request_kind(*, execution_agent_id: str, execution_preset: str) -> str:
    agent_id = str(execution_agent_id or "").strip()
    normalized_intent = str(execution_preset or "").strip()
    if agent_id.startswith("worker_") or normalized_intent.startswith("worker_"):
        return "function_calling:worker_tools"
    return "function_calling:chat_tools"


def resolve_llm_timeout(
    timeout_seconds: float | None,
    *,
    thinking_depth: ThinkingDepth = ThinkingDepth.NONE,
) -> float | None:
    if timeout_seconds is not None:
        return timeout_seconds
    if thinking_depth not in (ThinkingDepth.NONE, ThinkingDepth.LOW):
        return THINKING_LLM_TIMEOUT_SECONDS
    return None


async def call_provider_with_tools(
    host: LlmInvocationHostProtocol,
    request: FunctionCallingLlmRequest,
    *,
    tools: list[dict[str, Any]],
) -> ToolsProviderCallResult:
    if not tools:
        plain = await call_provider_without_tools(host, request, json_mode=False)
        return ToolsProviderCallResult(provider_response=plain.provider_response, streamed=plain.streamed)
    if get_stream_sink() is not None:
        stream_result: ToolStreamResult = await host.provider_bridge.chat_with_tools_stream(
            system_prompt=request.system_prompt,
            messages=request.messages,
            tools=tools,
            max_tokens=request.max_tokens,
            temperature=0.7,
            thinking_depth=request.thinking_depth,
            timeout_seconds=resolve_llm_timeout(
                request.timeout_seconds,
                thinking_depth=request.thinking_depth,
            ),
            event_context=build_llm_event_context(request),
        )
        return ToolsProviderCallResult(
            provider_response=stream_result.provider_response,
            streamed=(
                not stream_result.has_tool_calls
                and stream_result.text_chunks_emitted > 0
            ),
        )

    provider_response = await host.provider_bridge.chat_with_tools(
        system_prompt=request.system_prompt,
        messages=request.messages,
        tools=tools,
        max_tokens=request.max_tokens,
        temperature=0.7,
        thinking_depth=request.thinking_depth,
        timeout_seconds=resolve_llm_timeout(
            request.timeout_seconds,
            thinking_depth=request.thinking_depth,
        ),
        event_context=build_llm_event_context(request),
    )
    return ToolsProviderCallResult(provider_response=provider_response, streamed=False)


async def call_provider_without_tools(
    host: LlmInvocationHostProtocol,
    request: FunctionCallingLlmRequest,
    *,
    json_mode: bool,
) -> FinalProviderCallResult:
    kwargs: dict[str, Any] = {
        "system_prompt": request.system_prompt,
        "messages": request.messages,
        "max_tokens": request.max_tokens,
        "temperature": 0.7,
        "thinking_depth": request.thinking_depth,
        "timeout_seconds": resolve_llm_timeout(
            request.timeout_seconds, thinking_depth=request.thinking_depth,
        ),
        "event_context": build_llm_event_context(request),
    }
    streamed = get_stream_sink() is not None and not json_mode
    if streamed:
        chunks: list[str] = []
        usage = None
        async for event in host.provider_bridge.chat_response_stream(**kwargs):
            if event.kind == "text_delta" and event.text:
                chunks.append(event.text)
            elif event.kind == "usage":
                usage = ProviderUsage.from_stream(event.usage)
        response = ProviderResponse(
            content="".join(chunks),
            usage=usage,
            metadata={"trace_metrics": usage.trace_counts()} if usage is not None else {},
        )
    else:
        response = await host.provider_bridge.chat_response(**kwargs, json_mode=json_mode)
    return FinalProviderCallResult(content=response.content, provider_response=response, streamed=streamed)


__all__ = [
    "FinalProviderCallResult",
    "FunctionCallingLlmRequest",
    "LlmInvocationHostProtocol",
    "THINKING_LLM_TIMEOUT_SECONDS",
    "ToolsProviderCallResult",
    "call_provider_with_tools",
    "call_provider_without_tools",
    "resolve_llm_timeout",
    "resolve_tools_request_kind",
]
