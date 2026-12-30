"""Translate the SDK provider boundary into the existing host LLM adapter."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any

from magi_plugin_sdk.providers import ModelEvent, ModelRequest, ModelResult
from magi_plugin_sdk.runtime import PluginConnection
from pydantic import JsonValue

from .base import LLMAdapter
from .output_limit import OutputLimitReached
from .provider_bridge.models import (
    ProviderResponse,
    ProviderToolCall,
    ProviderUsage,
    ToolStreamResult,
)
from .provider_bridge.tool_protocol import require_tool_channel
from .streaming_events import LLMStreamEvent, emit_stream_event


class PluginModelAdapter(LLMAdapter):
    """A host adapter whose only plugin-facing data is typed SDK JSON."""

    is_plugin_provider = True

    def __init__(
        self,
        provider: Any,
        *,
        connection: PluginConnection,
        model: str,
        valid: Callable[[], bool],
        timeout: float = 60,
    ) -> None:
        self._provider = provider
        self._connection = connection
        self._model = model
        self._valid = valid
        self._timeout = timeout

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def provider_name(self) -> str:
        return self._connection.plugin_id

    def _request(
        self,
        *,
        messages: list[dict[str, Any]],
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        options: dict[str, Any] | None = None,
        event_context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> ModelRequest:
        if not self._valid():
            raise RuntimeError("Model provider connection was revoked")
        from ..plugins.operation_authorization import build_host_invocation

        trace = event_context or {}
        identity = build_host_invocation(
            self._connection,
            trigger="model",
            task_id=trace.get("task_id"),
            session_id=trace.get("session_id"),
        )
        full_messages: list[dict[str, JsonValue]] = []
        if system_prompt:
            full_messages.append({"role": "system", "content": system_prompt})
        full_messages.extend(messages)
        request = ModelRequest(
            identity=identity,
            model=self._model,
            messages=full_messages,
            tools=tools or [],
            max_tokens=max_tokens,
            temperature=temperature,
            options=options or {},
        )
        json.dumps(request.model_dump(mode="json"), allow_nan=False)
        return request

    @staticmethod
    def _response(
        result: ModelResult, *, allow_calls: bool, announced_call: bool = False,
    ) -> ProviderResponse:
        usage = ProviderUsage(
            prompt_tokens=result.usage.input_tokens,
            completion_tokens=result.usage.output_tokens,
            total_tokens=result.usage.total_tokens,
        )
        if result.finish_reason in {"length", "max_tokens"}:
            raise OutputLimitReached(usage)
        require_tool_channel(
            result.finish_reason, usage, has_calls=bool(result.tool_calls),
            allow_calls=allow_calls, announced_call=announced_call,
        )
        calls = [
            ProviderToolCall(call.id, call.name, dict(call.arguments))
            for call in result.tool_calls
        ]
        assistant: dict[str, Any] = {"role": "assistant", "content": result.content}
        if calls:
            assistant["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments),
                    },
                }
                for call in calls
            ]
        return ProviderResponse(
            content=result.content,
            tool_calls=calls,
            assistant_message=assistant if calls else None,
            metadata={"finish_reason": result.finish_reason},
            usage=usage,
        )

    async def invoke_response(self, **kwargs: Any) -> ProviderResponse:
        request = self._request(**kwargs)
        result = await asyncio.wait_for(
            self._provider.invoke(request),
            kwargs.get("timeout_seconds") or self._timeout,
        )
        return self._response(ModelResult.model_validate(result), allow_calls=bool(request.tools))

    async def _events(
        self, request: ModelRequest, timeout: float, *, allow_calls: bool,
    ) -> AsyncGenerator[LLMStreamEvent | ProviderResponse, None]:
        """Yield deltas and one normalized result after the SDK stream ends cleanly."""
        stream = self._provider.stream(request)
        final: ProviderResponse | None = None
        announced_call = False
        count = 0
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise asyncio.TimeoutError
                try:
                    raw = await asyncio.wait_for(stream.__anext__(), remaining)
                except StopAsyncIteration:
                    break
                count += 1
                if count > 100000 or not self._valid():
                    raise RuntimeError("Model provider stream limit or revocation")
                event = ModelEvent.model_validate(raw)
                if final is not None:
                    raise ValueError("Model provider emitted after completion")
                if event.kind == "completed":
                    if event.result is None:
                        raise ValueError("Model completion requires a result")
                    final = self._response(
                        event.result, allow_calls=allow_calls, announced_call=announced_call,
                    )
                elif event.kind == "tool_call":
                    announced_call = True
                elif event.kind in {"text", "reasoning"}:
                    yield LLMStreamEvent(
                        kind="text_delta" if event.kind == "text" else "reasoning_delta",
                        text=event.delta,
                    )
            if final is None:
                raise ValueError("Model provider stream ended without a result")
        finally:
            await stream.aclose()
        yield final

    async def stream_response(self, **kwargs: Any) -> AsyncGenerator[LLMStreamEvent, None]:
        request = self._request(**kwargs)
        timeout = kwargs.get("timeout_seconds") or self._timeout
        async with aclosing(self._events(request, timeout, allow_calls=False)) as stream:
            async for event in stream:
                if isinstance(event, ProviderResponse):
                    if event.usage is not None:
                        yield LLMStreamEvent(kind="usage", usage=event.usage.stream_counts())
                    yield LLMStreamEvent(kind="done")
                else:
                    yield event

    async def stream_tool_response(self, **kwargs: Any) -> ToolStreamResult:
        request = self._request(**kwargs)
        timeout = kwargs.get("timeout_seconds") or self._timeout
        chunks = 0
        async with aclosing(self._events(request, timeout, allow_calls=bool(request.tools))) as stream:
            async for event in stream:
                if isinstance(event, ProviderResponse):
                    return ToolStreamResult(event, chunks, bool(event.tool_calls))
                if event.kind == "text_delta":
                    chunks += 1
                await emit_stream_event(event)
        raise RuntimeError("Validated provider stream did not yield a result")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int | None = None,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> str:
        return (
            await self.invoke_response(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                **kwargs,
            )
        ).content

    async def generate(
        self,
        prompt: str,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> str:
        return await self.chat(
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=temperature,
            **kwargs,
        )

    async def chat_stream(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int | None = None,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> AsyncGenerator[str, None]:
        stream = self.stream_response(
            messages=messages, max_tokens=max_tokens, temperature=temperature, **kwargs
        )
        async with aclosing(stream):
            async for event in stream:
                if event.kind == "text_delta":
                    yield event.text or ""

    def generate_stream(
        self,
        prompt: str,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        **kwargs: Any,
    ) -> AsyncGenerator[str, None]:
        return self.chat_stream(
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=temperature,
            **kwargs,
        )
