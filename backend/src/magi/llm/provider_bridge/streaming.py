"""Streaming helpers for provider bridge responses."""

from __future__ import annotations

import time
from contextlib import aclosing

from ..openai_transport import create_completion
from ..anthropic import refusal_notice
from ..output_limit import OutputLimitReached
from ..stream_errors import IncompleteStreamError
from types import SimpleNamespace

from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional, cast

from ..streaming_events import LLMStreamEvent, emit_stream_event
from ...core.model_priority import LLMRequestPriority
from .streaming_core import ProviderBridgeStreamingHostProtocol, ThinkTagScrubber
from .tool_streaming import ProviderBridgeToolStreamingMixin
from .tool_protocol import UnexpectedToolCallError
from .billing import capture_billing_context
from .logging import RawProviderResponseLogger
from .models import ProviderUsage
from ..background_budget import require_model_capacity
from ...config.models import ThinkingDepth
from ...runtime_trace import enrich_event_context_with_turn_trace


def _compact_trace_preview(value: Any, *, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return " ".join(text.split())[:limit]


def _build_request_preview(messages: List[Dict[str, Any]]) -> str:
    for message in reversed(messages or []):
        content = message.get("content") if isinstance(message, dict) else None
        preview = _compact_trace_preview(content)
        if preview:
            return preview
    return ""


@dataclass
class _ChatStreamState:
    started_at: float
    stop_reason: str | None = None
    message_stopped: bool = False
    unexpected_tool_call: bool = False
    usage_data: Any = None
    usage: ProviderUsage | None = None
    response_preview_parts: list[str] = field(default_factory=list)


class ProviderBridgeChatStreamingMixin:
    """Stream plain chat responses as normalized LLM stream events."""

    async def chat_response_stream(
        self,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        max_tokens: int | None = None,
        temperature: float = 0.7,
        json_mode: bool = False,
        timeout_seconds: Optional[float] = None,
        event_context: Optional[Dict[str, Any]] = None,
        thinking_depth: ThinkingDepth | None = None,
        priority: LLMRequestPriority | str | int | None = LLMRequestPriority.HIGH,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        """Streaming variant of chat_response()."""
        host = cast(ProviderBridgeStreamingHostProtocol, self)
        event_context = host._with_cache_observation(
            event_context,
            system_prompt=system_prompt,
            tools=[],
            messages=messages,
        )
        event_context = enrich_event_context_with_turn_trace(event_context)
        depth = thinking_depth if thinking_depth is not None else ThinkingDepth.MEDIUM
        state = _ChatStreamState(started_at=time.time())

        async with host._limit_concurrency(
            request_family="chat",
            priority=priority,
        ):
            await require_model_capacity(event_context)
            timeout_seconds = await host.dispatch_timeout(timeout_seconds)
            plugin = getattr(host.llm, "is_plugin_provider", False) is True
            if plugin:
                source = host.llm.stream_response(
                    system_prompt=system_prompt,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout_seconds=timeout_seconds,
                    event_context=event_context,
                    options={"json_mode": json_mode, "thinking_depth": depth.value},
                )
            elif host.is_anthropic():
                source = self._stream_anthropic_chat_response(
                    host,
                    system_prompt=system_prompt,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout_seconds=timeout_seconds,
                    thinking_depth=depth,
                    state=state,
                    event_context=event_context,
                )
            else:
                source = self._stream_openai_chat_response(
                    host,
                    system_prompt=system_prompt,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    json_mode=json_mode,
                    timeout_seconds=timeout_seconds,
                    thinking_depth=depth,
                    event_context=event_context,
                    state=state,
                )
            async with aclosing(source):
                async for event_payload in source:
                    if plugin:
                        if event_payload.kind in {"tool_call_start", "tool_call_args", "tool_call_end"}:
                            state.unexpected_tool_call = True
                        if event_payload.kind == "done":
                            continue
                        if event_payload.kind == "usage":
                            state.usage = ProviderUsage.from_stream(event_payload.usage)
                        if state.unexpected_tool_call:
                            continue
                        if event_payload.kind == "text_delta":
                            state.response_preview_parts.append(event_payload.text or "")
                        await emit_stream_event(event_payload)
                    yield event_payload

            if state.unexpected_tool_call or state.stop_reason == "tool_use":
                raise UnexpectedToolCallError(state.usage)
            await self._finish_chat_response_stream(
                host,
                messages=messages,
                event_context=event_context,
                state=state,
            )
            done_event = LLMStreamEvent(kind="done")
            await emit_stream_event(done_event)
            yield done_event

    async def _stream_anthropic_chat_response(
        self,
        host: ProviderBridgeStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        timeout_seconds: Optional[float],
        thinking_depth: ThinkingDepth,
        state: _ChatStreamState,
        event_context: Optional[Dict[str, Any]] = None,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        anthropic_kwargs = self._build_anthropic_chat_stream_kwargs(
            host,
            system_prompt=system_prompt,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            thinking_depth=thinking_depth,
        )
        capture_billing_context(event_context, anthropic_kwargs)
        stream = await host.llm._client.messages.create(**anthropic_kwargs)
        in_thinking = False
        raw_logger = RawProviderResponseLogger(host.llm, event_context)
        async with stream as events:
            async for event in events:
                raw_logger.log_chunk(event)
                event_payload, in_thinking = self._anthropic_chat_event_to_payload(
                    event,
                    state=state,
                    in_thinking=in_thinking,
                )
                if event_payload is not None:
                    await emit_stream_event(event_payload)
                    yield event_payload

        state.usage = host._extract_anthropic_stream_usage(
            stream, state.usage_data
        )
        if state.stop_reason == "max_tokens":
            raise OutputLimitReached(state.usage)
        if not state.message_stopped or state.stop_reason is None:
            raise IncompleteStreamError("Anthropic stream ended before completion")
        if state.stop_reason == "refusal":
            state.unexpected_tool_call = False
            notice = refusal_notice(bool(state.response_preview_parts))
            state.response_preview_parts.append(notice)
            event = LLMStreamEvent(kind="text_delta", text=notice)
            await emit_stream_event(event)
            yield event
        if state.usage is not None:
            usage_event = LLMStreamEvent(kind="usage", usage=state.usage.stream_counts())
            await emit_stream_event(usage_event)
            yield usage_event

    @staticmethod
    def _build_anthropic_chat_stream_kwargs(
        host: ProviderBridgeStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        timeout_seconds: Optional[float],
        thinking_depth: ThinkingDepth,
    ) -> Dict[str, Any]:
        api_messages = host._convert_messages_to_anthropic(messages)
        api_messages = host._mark_message_cache_breakpoints(messages, api_messages)
        anthropic_kwargs: Dict[str, Any] = {
            "model": host.llm.model_name,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": host._cache_marked_system(system_prompt),
            "messages": api_messages,
            "stream": True,
        }
        if timeout_seconds is not None:
            anthropic_kwargs["timeout"] = timeout_seconds
        return host._apply_provider_options(anthropic_kwargs, thinking_depth)

    @staticmethod
    def _anthropic_chat_event_to_payload(
        event: Any,
        *,
        state: _ChatStreamState,
        in_thinking: bool,
    ) -> tuple[LLMStreamEvent | None, bool]:
        event_type = getattr(event, "type", None)
        if event_type == "content_block_start":
            block = getattr(event, "content_block", None)
            block_type = getattr(block, "type", None) if block is not None else None
            if block_type == "tool_use":
                state.unexpected_tool_call = True
            return None, block_type == "thinking"
        if event_type == "content_block_delta":
            if getattr(event.delta, "type", None) == "input_json_delta":
                state.unexpected_tool_call = True
            if state.unexpected_tool_call:
                return None, False
            return (
                _anthropic_delta_to_payload(event.delta, state, in_thinking),
                in_thinking,
            )
        if event_type == "content_block_stop":
            return None, False
        if event_type == "message_delta":
            state.stop_reason = getattr(getattr(event, "delta", None), "stop_reason", None) or state.stop_reason
            delta_usage = getattr(event, "usage", None)
            if delta_usage is not None:
                previous = vars(state.usage_data) if state.usage_data is not None else {}
                state.usage_data = SimpleNamespace(**{**previous, **{key: value for key, value in vars(delta_usage).items() if value is not None}})
            return None, in_thinking
        if event_type == "message_start":
            message = getattr(event, "message", None)
            if message is not None:
                state.usage_data = getattr(message, "usage", state.usage_data)
        if event_type == "message_stop":
            state.message_stopped = True
        return None, in_thinking

    async def _stream_openai_chat_response(
        self,
        host: ProviderBridgeStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        json_mode: bool,
        timeout_seconds: Optional[float],
        thinking_depth: ThinkingDepth,
        event_context: Optional[Dict[str, Any]],
        state: _ChatStreamState,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        chat_kwargs = self._build_openai_chat_stream_kwargs(
            host,
            system_prompt=system_prompt,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
            timeout_seconds=timeout_seconds,
            thinking_depth=thinking_depth,
            event_context=event_context,
        )
        if getattr(host.llm, "_client", None) is not None:
            chat_kwargs["model"] = host.llm.model_name
            stream = self._stream_openai_client_chat(host, chat_kwargs, state, event_context=event_context)
        else:
            stream = self._stream_openai_adapter_chat(host, chat_kwargs, state)
        async with aclosing(stream):
            async for event_payload in stream:
                yield event_payload

    @staticmethod
    def _build_openai_chat_stream_kwargs(
        host: ProviderBridgeStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        json_mode: bool,
        timeout_seconds: Optional[float],
        thinking_depth: ThinkingDepth,
        event_context: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        openai_messages = host._mark_message_cache_breakpoints(
            messages, host._convert_messages_to_openai(messages)
        )
        full_messages = [
            {"role": "system", "content": host._cache_marked_system(system_prompt)}
        ] + openai_messages
        chat_kwargs: Dict[str, Any] = {
            "messages": full_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        if json_mode:
            chat_kwargs["response_format"] = {"type": "json_object"}
        if timeout_seconds is not None:
            chat_kwargs["timeout"] = timeout_seconds
        chat_kwargs = host._apply_provider_options(chat_kwargs, thinking_depth)
        return host._apply_cache_routing(chat_kwargs, event_context)

    async def _stream_openai_client_chat(
        self,
        host: ProviderBridgeStreamingHostProtocol,
        chat_kwargs: Dict[str, Any],
        state: _ChatStreamState,
        *,
        event_context: Optional[Dict[str, Any]] = None,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        capture_billing_context(event_context, chat_kwargs)
        stream = await create_completion(
            host.llm._client, provider=getattr(host.llm, "provider_name", ""), **chat_kwargs
        )
        scrubber = ThinkTagScrubber()
        raw_logger = RawProviderResponseLogger(host.llm, event_context)
        async with aclosing(stream):
            async for chunk in stream:
                raw_logger.log_chunk(chunk)
                for event_payload in self._openai_chunk_to_payloads(
                    chunk, state=state, scrubber=scrubber
                ):
                    await emit_stream_event(event_payload)
                    yield event_payload

        for event_payload in _flush_openai_scrubber(scrubber, state):
            await emit_stream_event(event_payload)
            yield event_payload
        state.usage = host._extract_openai_stream_usage(state.usage_data)
        if state.usage is not None:
            usage_event = LLMStreamEvent(kind="usage", usage=state.usage.stream_counts())
            await emit_stream_event(usage_event)
            yield usage_event

    @staticmethod
    def _openai_chunk_to_payloads(
        chunk: Any,
        *,
        state: _ChatStreamState,
        scrubber: ThinkTagScrubber,
    ) -> list[LLMStreamEvent]:
        if not getattr(chunk, "choices", None):
            if hasattr(chunk, "usage") and chunk.usage is not None:
                state.usage_data = chunk.usage
            return []
        choice = chunk.choices[0]
        delta = choice.delta
        if (
            getattr(choice, "finish_reason", None) in {"tool_calls", "function_call"}
            or getattr(delta, "tool_calls", None) or getattr(delta, "function_call", None)
        ):
            state.unexpected_tool_call = True
        if state.unexpected_tool_call or delta is None:
            if getattr(chunk, "usage", None) is not None:
                state.usage_data = chunk.usage
            return []

        events = _openai_reasoning_payloads(delta)
        content = (getattr(delta, "content", None) or "") + (
            getattr(delta, "refusal", None) or ""
        )
        if content:
            events.extend(_openai_visible_content_payloads(content, state, scrubber))
        if hasattr(chunk, "usage") and chunk.usage is not None:
            state.usage_data = chunk.usage
        return events

    @staticmethod
    async def _stream_openai_adapter_chat(
        host: ProviderBridgeStreamingHostProtocol,
        chat_kwargs: Dict[str, Any],
        state: _ChatStreamState,
    ) -> AsyncGenerator[LLMStreamEvent, None]:
        content = await host.llm.chat(**chat_kwargs)
        if not content:
            return
        scrubber = ThinkTagScrubber()
        visible, reasoning_leak = scrubber.feed(content)
        tail_visible, tail_reasoning = scrubber.flush()
        visible = visible + tail_visible
        reasoning_leak = reasoning_leak + tail_reasoning
        if reasoning_leak:
            event_payload = LLMStreamEvent(kind="reasoning_delta", text=reasoning_leak)
            await emit_stream_event(event_payload)
            yield event_payload
        if visible:
            state.response_preview_parts.append(visible)
            event_payload = LLMStreamEvent(kind="text_delta", text=visible)
            await emit_stream_event(event_payload)
            yield event_payload

    async def _finish_chat_response_stream(
        self,
        host: ProviderBridgeStreamingHostProtocol,
        *,
        messages: List[Dict[str, Any]],
        event_context: Optional[Dict[str, Any]],
        state: _ChatStreamState,
    ) -> Dict[str, Any]:
        event_context = dict(event_context or {})
        request_preview = _compact_trace_preview(
            event_context.get("request_preview")
        ) or _build_request_preview(messages)
        response_preview = _compact_trace_preview(
            event_context.get("response_preview")
        ) or _compact_trace_preview("".join(state.response_preview_parts))
        if request_preview:
            event_context.setdefault("request_preview", request_preview)
            event_context.setdefault("input_preview", request_preview)
        if response_preview:
            event_context.setdefault("response_preview", response_preview)
            event_context.setdefault("output_preview", response_preview)
        await host._emit_usage_event(
            success=True,
            latency_ms=int((time.time() - state.started_at) * 1000),
            usage=state.usage,
            event_context=event_context,
        )
        return event_context


def _anthropic_delta_to_payload(
    delta: Any,
    state: _ChatStreamState,
    in_thinking: bool,
) -> LLMStreamEvent | None:
    delta_type = getattr(delta, "type", None)
    if delta_type == "thinking_delta":
        text = getattr(delta, "thinking", None) or getattr(delta, "text", None)
        return LLMStreamEvent(kind="reasoning_delta", text=text) if text else None
    if in_thinking and getattr(delta, "text", None):
        return LLMStreamEvent(kind="reasoning_delta", text=delta.text)
    if getattr(delta, "text", None):
        state.response_preview_parts.append(delta.text)
        return LLMStreamEvent(kind="text_delta", text=delta.text)
    return None


def _openai_reasoning_payloads(delta: Any) -> list[LLMStreamEvent]:
    reasoning_text = getattr(delta, "reasoning_content", None) or getattr(
        delta, "reasoning", None
    )
    if not reasoning_text:
        return []
    return [LLMStreamEvent(kind="reasoning_delta", text=reasoning_text)]


def _openai_visible_content_payloads(
    content: str,
    state: _ChatStreamState,
    scrubber: ThinkTagScrubber,
) -> list[LLMStreamEvent]:
    visible, reasoning_leak = scrubber.feed(content)
    events: list[LLMStreamEvent] = []
    if reasoning_leak:
        events.append(LLMStreamEvent(kind="reasoning_delta", text=reasoning_leak))
    if visible:
        state.response_preview_parts.append(visible)
        events.append(LLMStreamEvent(kind="text_delta", text=visible))
    return events


def _flush_openai_scrubber(
    scrubber: ThinkTagScrubber,
    state: _ChatStreamState,
) -> list[LLMStreamEvent]:
    tail_visible, tail_reasoning = scrubber.flush()
    events: list[LLMStreamEvent] = []
    if tail_reasoning:
        events.append(LLMStreamEvent(kind="reasoning_delta", text=tail_reasoning))
    if tail_visible:
        state.response_preview_parts.append(tail_visible)
        events.append(LLMStreamEvent(kind="text_delta", text=tail_visible))
    return events


__all__ = [
    "ProviderBridgeChatStreamingMixin",
    "ProviderBridgeToolStreamingMixin",
    "ThinkTagScrubber",
]
