"""Tool-call streaming implementation for provider bridge responses."""

from __future__ import annotations

from contextlib import aclosing

from ..openai_transport import create_completion
from ..anthropic import refusal_notice
from ..output_limit import OutputLimitReached
from ..stream_errors import IncompleteStreamError
from types import SimpleNamespace

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, cast

from ..streaming_events import LLMStreamEvent, emit_stream_event
from .tool_protocol import anthropic_tool_options, require_tool_channel, tool_arguments
from .models import ProviderResponse, ProviderToolCall, ToolStreamResult
from .billing import capture_billing_context
from .logging import RawProviderResponseLogger
from .responses import google_tool_signature, is_blank_chat_part
from .streaming_core import ProviderBridgeStreamingHostProtocol, ThinkTagScrubber
from ..background_budget import require_model_capacity
from ...config.models import ThinkingDepth


class _PluginResponseProviderProtocol(Protocol):
    async def stream_tool_response(self, **kwargs: Any) -> ToolStreamResult: ...


class _ToolStreamingHostProtocol(ProviderBridgeStreamingHostProtocol, Protocol):
    def _build_content_response(self, content: Any) -> ProviderResponse: ...

    def _extract_anthropic_stream_usage(self, stream: Any, usage_data: Any) -> Any: ...

    def _extract_openai_stream_usage(self, usage_data: Any) -> Any: ...


@dataclass
class _AnthropicToolStreamState:
    content_parts: List[str] = field(default_factory=list)
    assistant_blocks: List[Dict[str, Any]] = field(default_factory=list)
    current_text: list[str] = field(default_factory=list)
    initial_input: dict[str, Any] = field(default_factory=dict)
    thinking_text_parts: List[str] = field(default_factory=list)
    thinking_signature: str | None = None
    redacted_data: str | None = None
    has_tool_calls: bool = False
    chunks_emitted: int = 0
    in_thinking: bool = False
    current_tool_id: str | None = None
    current_tool_name: str | None = None
    current_tool_json_parts: List[str] = field(default_factory=list)
    stop_reason: str | None = None
    message_stopped: bool = False
    usage_data: Any = None


@dataclass
class _OpenAIToolStreamState:
    blank_so_far: bool = True
    finish_reason: str | None = None
    legacy_call: bool = False
    tool_calls_by_index: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    content_parts: List[str] = field(default_factory=list)
    reasoning_parts: List[str] = field(default_factory=list)
    encrypted_content: str | None = None
    responses_replay: Dict[str, Any] | None = None
    refused: bool = False
    native_text: List[str] = field(default_factory=list)
    has_tool_calls: bool = False
    chunks_emitted: int = 0
    usage_data: Any = None
    scrubber: ThinkTagScrubber = field(default_factory=ThinkTagScrubber)


class ProviderBridgeToolStreamingMixin:
    """Stream tool-calling requests and assemble normalized provider responses."""

    async def _chat_with_tools_stream_impl(
        self,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        thinking_depth: ThinkingDepth,
        timeout_seconds: Optional[float],
        event_context: Optional[Dict[str, Any]] = None,
    ) -> ToolStreamResult:
        """Stream an LLM call with tools."""
        host = cast(_ToolStreamingHostProtocol, self)
        await require_model_capacity(event_context)
        timeout_seconds = await host.dispatch_timeout(timeout_seconds)
        if getattr(host.llm, "is_plugin_provider", False) is True:
            return await cast(_PluginResponseProviderProtocol, host.llm).stream_tool_response(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
                event_context=event_context,
                options={"thinking_depth": thinking_depth.value},
            )
        if host.is_anthropic():
            return await self._stream_anthropic_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                max_tokens=max_tokens,
                temperature=temperature,
                thinking_depth=thinking_depth,
                timeout_seconds=timeout_seconds,
                event_context=event_context,
            )
        return await self._stream_openai_with_tools(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_depth=thinking_depth,
            timeout_seconds=timeout_seconds,
            event_context=event_context,
        )

    async def _stream_anthropic_with_tools(
        self,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        thinking_depth: ThinkingDepth,
        timeout_seconds: Optional[float],
        event_context: Optional[Dict[str, Any]] = None,
    ) -> ToolStreamResult:
        host = cast(_ToolStreamingHostProtocol, self)
        anthropic_kwargs = self._build_anthropic_tool_stream_kwargs(
            host,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_depth=thinking_depth,
            timeout_seconds=timeout_seconds,
        )
        capture_billing_context(event_context, anthropic_kwargs)
        stream = await host.llm._client.messages.create(**anthropic_kwargs)
        state = _AnthropicToolStreamState()
        raw_logger = RawProviderResponseLogger(host.llm, event_context)

        async with stream as events:
            async for event in events:
                raw_logger.log_chunk(event)
                await self._handle_anthropic_tool_stream_event(event, state)

        return await self._build_anthropic_tool_stream_result(host, stream, state)

    @staticmethod
    def _build_anthropic_tool_stream_kwargs(
        host: _ToolStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        thinking_depth: ThinkingDepth,
        timeout_seconds: Optional[float],
    ) -> Dict[str, Any]:
        api_messages = host._convert_messages_to_anthropic(messages)
        api_messages = host._mark_message_cache_breakpoints(messages, api_messages)
        anthropic_kwargs: Dict[str, Any] = {
            "model": host.llm.model_name,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": host._cache_marked_system(system_prompt),
            "messages": api_messages,
            **anthropic_tool_options(tools, timeout_seconds),
            "stream": True,
        }
        return host._apply_provider_options(anthropic_kwargs, thinking_depth)

    async def _handle_anthropic_tool_stream_event(
        self,
        event: Any,
        state: _AnthropicToolStreamState,
    ) -> None:
        event_type = getattr(event, "type", None)
        if event_type == "content_block_start":
            await self._handle_anthropic_tool_block_start(event, state)
        elif event_type == "content_block_delta":
            await self._handle_anthropic_tool_block_delta(event.delta, state)
        elif event_type == "content_block_stop":
            await self._handle_anthropic_tool_block_stop(state)
        elif event_type == "message_delta":
            state.stop_reason = getattr(getattr(event, "delta", None), "stop_reason", None) or state.stop_reason
            delta_usage = getattr(event, "usage", None)
            if delta_usage is not None:
                previous = vars(state.usage_data) if state.usage_data is not None else {}
                state.usage_data = SimpleNamespace(**{**previous, **{key: value for key, value in vars(delta_usage).items() if value is not None}})
        elif event_type == "message_start":
            message = getattr(event, "message", None)
            if message is not None:
                state.usage_data = getattr(message, "usage", state.usage_data)
        elif event_type == "message_stop":
            state.message_stopped = True

    async def _handle_anthropic_tool_block_start(
        self,
        event: Any,
        state: _AnthropicToolStreamState,
    ) -> None:
        block = getattr(event, "content_block", None)
        block_type = getattr(block, "type", None) if block is not None else None
        if block is not None and block_type == "tool_use":
            if state.current_tool_id is not None:
                raise IncompleteStreamError("Missing tool block stop")
            if not block.id:
                raise ValueError("Tool block ID is required")
            state.has_tool_calls = True
            state.current_tool_id = block.id
            state.initial_input = getattr(block, "input", {})
            state.current_tool_name = block.name
            state.current_tool_json_parts = []
            await emit_stream_event(
                LLMStreamEvent(
                    kind="tool_call_start",
                    tool_call_id=block.id,
                    tool_name=block.name,
                )
            )
        elif block_type == "text":
            await self._record_anthropic_text_delta(getattr(block, "text", ""), state)
        elif block_type == "thinking":
            self._start_anthropic_thinking_block(state)
        elif block_type == "redacted_thinking":
            self._start_anthropic_thinking_block(
                state, redacted_data=getattr(block, "data", None)
            )

    @staticmethod
    def _start_anthropic_thinking_block(
        state: _AnthropicToolStreamState,
        *,
        redacted_data: str | None = None,
    ) -> None:
        state.in_thinking = True
        state.thinking_text_parts = []
        state.thinking_signature = None
        state.redacted_data = redacted_data

    async def _handle_anthropic_tool_block_delta(
        self,
        delta: Any,
        state: _AnthropicToolStreamState,
    ) -> None:
        delta_type = getattr(delta, "type", None)
        if delta_type == "thinking_delta":
            await self._record_anthropic_thinking_delta(delta, state)
        elif delta_type == "signature_delta":
            state.thinking_signature = (state.thinking_signature or "") + (getattr(delta, "signature", "") or "")
        elif state.in_thinking and getattr(delta, "text", None):
            await emit_stream_event(
                LLMStreamEvent(kind="reasoning_delta", text=delta.text)
            )
        elif hasattr(delta, "text"):
            await self._record_anthropic_text_delta(delta.text, state)
        elif delta_type == "input_json_delta":
            await self._record_anthropic_tool_args_delta(delta, state)

    @staticmethod
    async def _record_anthropic_thinking_delta(
        delta: Any,
        state: _AnthropicToolStreamState,
    ) -> None:
        text = getattr(delta, "thinking", None) or getattr(delta, "text", None)
        if not text:
            return
        state.thinking_text_parts.append(text)
        await emit_stream_event(LLMStreamEvent(kind="reasoning_delta", text=text))

    @staticmethod
    async def _record_anthropic_text_delta(
        text: str,
        state: _AnthropicToolStreamState,
    ) -> None:
        if not text:
            return
        state.content_parts.append(text)
        state.current_text.append(text)
        if state.has_tool_calls:
            return
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text=text))
        state.chunks_emitted += 1

    @staticmethod
    async def _record_anthropic_tool_args_delta(
        delta: Any,
        state: _AnthropicToolStreamState,
    ) -> None:
        partial = getattr(delta, "partial_json", "")
        if not partial:
            return
        state.current_tool_json_parts.append(partial)
        await emit_stream_event(
            LLMStreamEvent(
                kind="tool_call_args",
                tool_call_id=state.current_tool_id,
                tool_name=state.current_tool_name,
                tool_args_delta=partial,
            )
        )

    async def _handle_anthropic_tool_block_stop(
        self,
        state: _AnthropicToolStreamState,
    ) -> None:
        if state.current_tool_id is not None:
            self._finish_anthropic_tool_call(state)
        elif state.in_thinking:
            self._finish_anthropic_thinking_block(state)
        elif state.current_text:
            state.assistant_blocks.append({"type": "text", "text": "".join(state.current_text)})
            state.current_text.clear()
        state.in_thinking = False

    @staticmethod
    def _finish_anthropic_tool_call(
        state: _AnthropicToolStreamState,
    ) -> None:
        tool_id = state.current_tool_id
        if tool_id is None:
            return
        raw_json = "".join(state.current_tool_json_parts)
        # Keep the wire value until the terminal reason rules out truncation or refusal.
        state.assistant_blocks.append(
            {
                "type": "tool_use",
                "id": tool_id,
                "name": state.current_tool_name,
                "input": raw_json or state.initial_input,
            }
        )
        state.current_tool_id = None
        state.current_tool_name = None
        state.current_tool_json_parts = []

    @staticmethod
    def _finish_anthropic_thinking_block(
        state: _AnthropicToolStreamState,
    ) -> None:
        if state.redacted_data is not None:
            state.assistant_blocks.append(
                {"type": "redacted_thinking", "data": state.redacted_data}
            )
        elif state.thinking_text_parts or state.thinking_signature is not None:
            state.assistant_blocks.append(
                {
                    "type": "thinking",
                    "thinking": "".join(state.thinking_text_parts),
                    "signature": state.thinking_signature,
                }
            )
        state.thinking_text_parts = []
        state.thinking_signature = None
        state.redacted_data = None

    async def _build_anthropic_tool_stream_result(
        self,
        host: _ToolStreamingHostProtocol,
        stream: Any,
        state: _AnthropicToolStreamState,
    ) -> ToolStreamResult:
        content_text = "".join(state.content_parts)
        usage = host._extract_anthropic_stream_usage(stream, state.usage_data)
        if state.stop_reason == "max_tokens":
            raise OutputLimitReached(usage)
        if not state.message_stopped or state.stop_reason is None:
            raise IncompleteStreamError("Anthropic stream ended before completion")
        if state.stop_reason == "refusal":
            notice = refusal_notice(bool(content_text))
            visible = notice if state.chunks_emitted else content_text + notice
            await emit_stream_event(LLMStreamEvent(kind="text_delta", text=visible))
            if usage is not None:
                await emit_stream_event(LLMStreamEvent(kind="usage", usage=usage.stream_counts()))
            return ToolStreamResult(
                ProviderResponse(content=content_text + notice, metadata={"finish_reason": "refusal"}, usage=usage),
                text_chunks_emitted=state.chunks_emitted + 1,
            )
        if state.current_tool_id is not None:
            raise IncompleteStreamError("Anthropic tool block did not finish")
        require_tool_channel(
            state.stop_reason, usage, allow_calls=True,
            has_calls=any(block["type"] == "tool_use" for block in state.assistant_blocks),
        )
        tool_calls = []
        for block in state.assistant_blocks:
            if block["type"] == "tool_use":
                block["input"] = tool_arguments(block["input"])
                tool_calls.append(ProviderToolCall(id=block["id"], name=block["name"], arguments=block["input"]))
        if usage is not None:
            await emit_stream_event(LLMStreamEvent(kind="usage", usage=usage.stream_counts()))

        if tool_calls:
            provider_response = ProviderResponse(
                content=content_text,
                tool_calls=tool_calls,
                assistant_message={
                    "role": "assistant",
                    "content": state.assistant_blocks,
                },
                usage=usage,
            )
        else:
            provider_response = host._build_content_response(content_text)
            provider_response.usage = usage

        await _emit_validated_calls(tool_calls)
        return ToolStreamResult(
            provider_response=provider_response,
            text_chunks_emitted=state.chunks_emitted,
            has_tool_calls=state.has_tool_calls,
        )

    async def _stream_openai_with_tools(
        self,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        thinking_depth: ThinkingDepth,
        timeout_seconds: Optional[float],
        event_context: Optional[Dict[str, Any]] = None,
    ) -> ToolStreamResult:
        host = cast(_ToolStreamingHostProtocol, self)
        kwargs = self._build_openai_tool_stream_kwargs(
            host,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_depth=thinking_depth,
            timeout_seconds=timeout_seconds,
            event_context=event_context,
        )
        capture_billing_context(event_context, kwargs)
        stream = await create_completion(
            host.llm._client, provider=getattr(host.llm, "provider_name", ""), **kwargs
        )
        state = _OpenAIToolStreamState()
        raw_logger = RawProviderResponseLogger(host.llm, event_context)

        async with aclosing(stream):
            async for chunk in stream:
                raw_logger.log_chunk(chunk)
                await self._handle_openai_tool_stream_chunk(chunk, state)

        await self._flush_openai_tool_scrubber(state)
        return await self._build_openai_tool_stream_result(host, state)

    @staticmethod
    def _build_openai_tool_stream_kwargs(
        host: _ToolStreamingHostProtocol,
        *,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        max_tokens: int | None,
        temperature: float,
        thinking_depth: ThinkingDepth,
        timeout_seconds: Optional[float],
        event_context: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        openai_messages = host._mark_message_cache_breakpoints(
            messages, host._convert_messages_to_openai(messages)
        )
        full_messages = [
            {"role": "system", "content": host._cache_marked_system(system_prompt)}
        ] + openai_messages
        kwargs: Dict[str, Any] = {
            "model": host.llm.model_name,
            "messages": full_messages,
            "tools": tools if tools else None,
            "tool_choice": "auto" if tools else None,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        if timeout_seconds is not None:
            kwargs["timeout"] = timeout_seconds
        kwargs = host._apply_provider_options(kwargs, thinking_depth)
        return host._apply_cache_routing(kwargs, event_context)

    async def _handle_openai_tool_stream_chunk(
        self,
        chunk: Any,
        state: _OpenAIToolStreamState,
    ) -> None:
        if state.blank_so_far:
            state.blank_so_far = is_blank_chat_part(chunk) and not (state.finish_reason and chunk.choices)
        if getattr(chunk, "usage", None) is not None:
            state.usage_data = chunk.usage
        if not chunk.choices:
            return
        choice = chunk.choices[0]
        state.finish_reason = getattr(choice, "finish_reason", None) or state.finish_reason
        delta = choice.delta
        if getattr(delta, "function_call", None) is not None:
            state.legacy_call = True
        if getattr(delta, "refusal", None) or getattr(chunk.choices[0], "finish_reason", None) == "content_filter":
            state.refused = True
        if getattr(delta, "encrypted_content", None):
            state.encrypted_content = delta.encrypted_content
        if getattr(delta, "responses_replay", None):
            state.responses_replay = delta.responses_replay

        if hasattr(delta, "tool_calls") and delta.tool_calls:
            await self._handle_openai_tool_call_deltas(delta.tool_calls, state)
        await self._emit_openai_reasoning_delta(delta, state)
        await self._handle_openai_content_delta(delta, state)

    async def _handle_openai_tool_call_deltas(
        self,
        tool_call_deltas: List[Any],
        state: _OpenAIToolStreamState,
    ) -> None:
        state.has_tool_calls = True
        for tc_delta in tool_call_deltas:
            entry = self._openai_tool_call_entry(tc_delta, state)
            entry.update(google_tool_signature(tc_delta))
            if tc_delta.id:
                if entry["id"] and entry["id"] != tc_delta.id:
                    raise ValueError("Conflicting IDs in tool call stream")
                entry["id"] = tc_delta.id
            if hasattr(tc_delta, "function") and tc_delta.function:
                self._record_openai_tool_function_delta(tc_delta.function, entry)
            await self._maybe_emit_openai_tool_start(entry)
            await self._maybe_emit_openai_tool_args_delta(tc_delta, entry)

    @staticmethod
    def _openai_tool_call_entry(
        tc_delta: Any,
        state: _OpenAIToolStreamState,
    ) -> Dict[str, Any]:
        existing = state.tool_calls_by_index.get(tc_delta.index)
        if existing is not None:
            return existing
        entry: Dict[str, Any] = {
            "id": getattr(tc_delta, "id", None) or "",
            "name": "",
            "arguments_parts": [],
            "start_emitted": False,
        }
        state.tool_calls_by_index[tc_delta.index] = entry
        return entry

    @staticmethod
    def _record_openai_tool_function_delta(
        function_delta: Any,
        entry: Dict[str, Any],
    ) -> None:
        if function_delta.name:
            if entry["name"] and entry["name"] != function_delta.name:
                raise ValueError("Conflicting names in tool call stream")
            entry["name"] = function_delta.name
        args_fragment = function_delta.arguments
        if args_fragment:
            entry["arguments_parts"].append(args_fragment)

    @staticmethod
    async def _maybe_emit_openai_tool_start(entry: Dict[str, Any]) -> None:
        if entry["start_emitted"] or not entry["id"] or not entry["name"]:
            return
        entry["start_emitted"] = True
        await emit_stream_event(
            LLMStreamEvent(
                kind="tool_call_start",
                tool_call_id=entry["id"],
                tool_name=entry["name"],
            )
        )

    @staticmethod
    async def _maybe_emit_openai_tool_args_delta(
        tc_delta: Any,
        entry: Dict[str, Any],
    ) -> None:
        if not (
            entry["start_emitted"]
            and hasattr(tc_delta, "function")
            and tc_delta.function
            and tc_delta.function.arguments
        ):
            return
        await emit_stream_event(
            LLMStreamEvent(
                kind="tool_call_args",
                tool_call_id=entry["id"],
                tool_name=entry["name"],
                tool_args_delta=tc_delta.function.arguments,
            )
        )

    @staticmethod
    async def _emit_openai_reasoning_delta(delta: Any, state: _OpenAIToolStreamState) -> None:
        reasoning_text = getattr(delta, "reasoning_content", None) or getattr(
            delta, "reasoning", None
        )
        if reasoning_text:
            state.reasoning_parts.append(reasoning_text)
            await emit_stream_event(
                LLMStreamEvent(kind="reasoning_delta", text=reasoning_text)
            )

    @staticmethod
    async def _handle_openai_content_delta(
        delta: Any,
        state: _OpenAIToolStreamState,
    ) -> None:
        content = (getattr(delta, "content", None) or "") + (
            getattr(delta, "refusal", None) or ""
        )
        if not content:
            return
        state.native_text.append(content)
        visible, reasoning_leak = state.scrubber.feed(content)
        if reasoning_leak:
            await emit_stream_event(
                LLMStreamEvent(kind="reasoning_delta", text=reasoning_leak)
            )
        if visible:
            state.content_parts.append(visible)
            if state.has_tool_calls:
                return
            await emit_stream_event(LLMStreamEvent(kind="text_delta", text=visible))
            state.chunks_emitted += 1

    @staticmethod
    async def _flush_openai_tool_scrubber(state: _OpenAIToolStreamState) -> None:
        tail_visible, tail_reasoning = state.scrubber.flush()
        if tail_reasoning:
            await emit_stream_event(
                LLMStreamEvent(kind="reasoning_delta", text=tail_reasoning)
            )
        if tail_visible:
            state.content_parts.append(tail_visible)
            if state.has_tool_calls:
                return
            await emit_stream_event(
                LLMStreamEvent(kind="text_delta", text=tail_visible)
            )
            state.chunks_emitted += 1

    async def _build_openai_tool_stream_result(
        self,
        host: _ToolStreamingHostProtocol,
        state: _OpenAIToolStreamState,
    ) -> ToolStreamResult:
        content_text = "".join(state.content_parts)

        tool_calls: List[ProviderToolCall] = []
        raw_tool_calls: List[Dict[str, Any]] = []
        usage = host._extract_openai_stream_usage(state.usage_data)
        require_tool_channel(
            state.finish_reason, usage, allow_calls=True,
            has_calls=bool(state.tool_calls_by_index), legacy_call=state.legacy_call,
        )
        if state.refused and state.tool_calls_by_index:
            raise ValueError("Refused response contains tool calls")
        for idx in sorted(state.tool_calls_by_index.keys()):
            entry = state.tool_calls_by_index[idx]
            raw_args = "".join(entry["arguments_parts"])
            arguments = tool_arguments(raw_args)
            tool_calls.append(
                ProviderToolCall(
                    id=entry["id"],
                    name=entry["name"],
                    arguments=arguments,
                )
            )
            raw_tool_calls.append(
                {
                    **({"extra_content": entry["extra_content"]} if "extra_content" in entry else {}),
                    "id": entry["id"],
                    "type": "function",
                    "function": {
                        "name": entry["name"],
                        "arguments": raw_args,
                    },
                }
            )

        if usage is not None:
            await emit_stream_event(LLMStreamEvent(kind="usage", usage=usage.stream_counts()))

        if tool_calls:
            provider_response = ProviderResponse(
                content=content_text,
                tool_calls=tool_calls,
                assistant_message={
                    "role": "assistant",
                    "content": "".join(state.native_text) if state.responses_replay else content_text,
                    "tool_calls": raw_tool_calls,
                    **({"reasoning_content": "".join(state.reasoning_parts)}
                       if state.reasoning_parts and not state.responses_replay else {}),
                    **({"encrypted_content": state.encrypted_content} if state.encrypted_content else {}),
                    **({"responses_replay": state.responses_replay}
                       if state.responses_replay else {}),
                },
                usage=usage,
            )
        else:
            provider_response = host._build_content_response(content_text)
            if state.blank_so_far and state.finish_reason == "stop":
                provider_response.metadata.update(blank_chat_stop=True, finish_reason="stop")
            provider_response.usage = usage

        await _emit_validated_calls(tool_calls)
        return ToolStreamResult(
            provider_response=provider_response,
            text_chunks_emitted=state.chunks_emitted,
            has_tool_calls=state.has_tool_calls,
        )


async def _emit_validated_calls(calls: list[ProviderToolCall]) -> None:
    """Do not open a dialog from any part of an invalid generation."""
    for call in calls:
        await emit_stream_event(LLMStreamEvent(
            kind="tool_call_end", tool_call_id=call.id,
            tool_name=call.name, tool_arguments=call.arguments,
        ))


__all__ = ["ProviderBridgeToolStreamingMixin"]
