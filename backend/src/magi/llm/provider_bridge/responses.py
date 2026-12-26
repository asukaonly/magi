"""Response conversion and usage helpers for provider bridge calls."""

from __future__ import annotations

from ..anthropic import refusal_notice
from ..output_limit import OutputLimitReached

import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

from openai.types.chat import ChatCompletion, ChatCompletionChunk

from ...utils.diagnostic_logging import usage_only_request_kind
from ...utils.model_context_messages import strip_runtime_context_metadata

from ..parsers import parse_legacy_tool_calls, sanitize_llm_text
from .models import ProviderResponse, ProviderToolCall, ProviderUsage
from ...config.models import ThinkingDepth

logger = logging.getLogger(__name__)


def is_blank_chat_part(response: Any) -> bool:
    """Recognize empty native Chat Completions data before any text sanitization."""
    if not isinstance(response, (ChatCompletion, ChatCompletionChunk)) or response.model_extra:
        return False
    if not response.choices:
        return isinstance(response, ChatCompletionChunk) and response.usage is not None
    if len(response.choices) != 1:
        return False
    choice = response.choices[0]
    if choice.model_extra or choice.logprobs is not None or choice.finish_reason not in (None, "stop"):
        return False
    message = response.choices[0].message if isinstance(response, ChatCompletion) else response.choices[0].delta
    # Never infer emptiness from normalized text. Refusal markers, legacy or
    # partial calls, filter results and unknown extensions must all veto retry.
    if message is None or message.role not in (None, "assistant"):
        return False
    if message.refusal is not None or message.function_call is not None or message.tool_calls:
        return False
    if getattr(message, "audio", None) is not None or getattr(message, "annotations", None):
        return False
    if any(
        name not in {"reasoning", "reasoning_content"} or not isinstance(value, str)
        for name, value in (message.model_extra or {}).items()
    ):
        return False
    return message.content is None or (isinstance(message.content, str) and not message.content.strip())


def google_tool_signature(call: Any) -> dict[str, Any]:
    extra = getattr(call, "extra_content", None)
    google = extra.get("google") if isinstance(extra, dict) else None
    signature = google.get("thought_signature") if isinstance(google, dict) else None
    return {"extra_content": {"google": {"thought_signature": signature}}} if signature else {}


def _usage_value(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _openai_cache_write_12h_tokens(usage: Any) -> int:
    details = _usage_value(usage, "prompt_tokens_details")
    return _nested_int(details, "cache_write_tokens_details", "ttl_12h_tokens")


def _nested_int(obj: Any, outer: str, inner: str) -> int:
    """Read an int from a nested SDK usage detail (e.g. usage.prompt_tokens_details.cached_tokens); 0 if absent/None."""
    container = _usage_value(obj, outer)
    if container is None:
        return 0
    return int(_usage_value(container, inner) or 0)


def _openai_cache_read_tokens(usage: Any) -> int:
    """Cache-read (hit) tokens from an OpenAI-compatible usage object.

    OpenAI and most compat providers report cached prompt tokens nested under
    ``prompt_tokens_details.cached_tokens``. DeepSeek instead reports them at the
    top level as ``prompt_cache_hit_tokens`` (paired with ``prompt_cache_miss_tokens``),
    so fall back to that when the nested field is absent/zero — otherwise DeepSeek
    cache hits read as 0 and never reach usage/pricing/trace (#98).
    """
    nested = _nested_int(usage, "prompt_tokens_details", "cached_tokens")
    if nested:
        return nested
    return int(getattr(usage, "prompt_cache_hit_tokens", 0) or 0)


def _openai_cache_write_tokens(usage: Any) -> int:
    """OpenAI/Kimi write counts, or the explicit-cache field used by Qwen."""
    return (_nested_int(usage, "prompt_tokens_details", "cache_write_tokens")
            or _nested_int(usage, "prompt_tokens_details", "cache_creation_input_tokens"))


def _openai_cache_fields_seen(usage: Any) -> bool:
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None and (
        any(_usage_value(details, key) is not None for key in ("cached_tokens", "cache_write_tokens", "cache_creation_input_tokens"))
    ):
        return True
    return hasattr(usage, "prompt_cache_hit_tokens") or hasattr(usage, "prompt_cache_miss_tokens")


def _anthropic_cache_fields_seen(usage: Any) -> bool:
    if hasattr(usage, "cache_read_input_tokens") or hasattr(usage, "cache_creation_input_tokens"):
        return True
    return getattr(usage, "cache_creation", None) is not None


def _usage_event_timing_ms(latency_ms: int) -> tuple[int, int]:
    ended_at = time.time()
    started_at = ended_at - (latency_ms / 1000.0)
    started_at_ms = int(started_at * 1000)
    return started_at_ms, started_at_ms + int(latency_ms)


def _usage_trace_parent(
    context: dict[str, Any],
    trace_context: Any,
) -> tuple[str, str | None]:
    if trace_context is not None:
        return trace_context.trace_id, trace_context.span_id
    return (
        str(context.get("trace_id") or ""),
        str(context.get("parent_span_id") or "").strip() or None,
    )


def _usage_event_previews(context: dict[str, Any]) -> tuple[str | None, str | None]:
    request_preview = (
        str(context.get("request_preview") or context.get("input_preview") or "").strip() or None
    )
    response_preview = (
        str(context.get("response_preview") or context.get("output_preview") or "").strip() or None
    )
    return request_preview, response_preview


def _usage_cache_fields_seen(usage: ProviderUsage | dict[str, Any] | None) -> bool:
    if isinstance(usage, dict):
        return bool(usage.get("cache_fields_seen"))
    return bool(getattr(usage, "cache_fields_seen", False))


class ProviderBridgeResponseMixin:
    """Normalize provider responses, content blocks, metadata, and usage events."""

    llm: Any

    def _provider_name(self) -> str:
        raise NotImplementedError

    def resolve_effective_reasoning_depth(self, requested: ThinkingDepth) -> ThinkingDepth:
        raise NotImplementedError

    @staticmethod
    def _openai_usage_to_wire(usage_data: Any) -> dict[str, int] | None:
        if usage_data is None:
            return None
        return {
            "prompt_tokens": int(getattr(usage_data, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(usage_data, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(usage_data, "total_tokens", 0) or 0),
            "reasoning_tokens": int(getattr(usage_data, "reasoning_tokens", 0) or 0),
        }

    @staticmethod
    def _anthropic_usage_to_wire(usage_data: Any) -> dict[str, int] | None:
        if usage_data is None:
            return None
        prompt_tokens = int(getattr(usage_data, "input_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_data, "output_tokens", 0) or 0)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }

    def _extract_anthropic_stream_usage(self, stream: Any, usage_data: Any) -> ProviderUsage | None:
        """Extract usage from Anthropic streaming events."""
        final_message = (
            getattr(stream, "final_message", None) if hasattr(stream, "final_message") else None
        )
        if final_message is not None:
            return self._extract_anthropic_usage(final_message)
        if usage_data is None:
            return None
        input_tokens = int(getattr(usage_data, "input_tokens", 0) or 0)
        cache_read_tokens = int(getattr(usage_data, "cache_read_input_tokens", 0) or 0)
        cache_write_tokens = int(getattr(usage_data, "cache_creation_input_tokens", 0) or 0)
        cache_write_1h_tokens = _nested_int(
            usage_data, "cache_creation", "ephemeral_1h_input_tokens"
        )
        prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
        completion_tokens = int(getattr(usage_data, "output_tokens", 0) or 0)
        return ProviderUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            reasoning_tokens=0,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            cache_write_1h_tokens=cache_write_1h_tokens,
            cache_fields_seen=_anthropic_cache_fields_seen(usage_data),
        )

    @staticmethod
    def _extract_openai_stream_usage(usage_data: Any) -> ProviderUsage | None:
        if usage_data is None:
            return None
        return ProviderUsage(
            prompt_tokens=int(getattr(usage_data, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage_data, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(usage_data, "total_tokens", 0) or 0),
            reasoning_tokens=_nested_int(
                usage_data, "completion_tokens_details", "reasoning_tokens"
            ),
            cache_read_tokens=_openai_cache_read_tokens(usage_data),
            cache_write_tokens=_openai_cache_write_tokens(usage_data),
            cache_write_12h_tokens=_openai_cache_write_12h_tokens(usage_data),
            service_tier=_usage_value(usage_data, "service_tier"),
            cache_fields_seen=_openai_cache_fields_seen(usage_data),
        )

    def _convert_messages_to_anthropic(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for message in messages:
            if message.get("role") == "tool":
                converted.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": message.get("tool_call_id"),
                                "content": message.get("content", ""),
                            }
                        ],
                    }
                )
            elif message.get("role") == "user" and isinstance(message.get("content"), list):
                converted.append(
                    {
                        "role": "user",
                        "content": self._convert_content_blocks_to_anthropic(message["content"]),
                    }
                )
            elif message.get("role") == "assistant" and isinstance(message.get("content"), list):
                converted.append({"role": "assistant", "content": message["content"]})
            else:
                converted.append(
                    {
                        "role": message.get("role"),
                        "content": message.get("content", ""),
                    }
                )
        return converted

    def _convert_messages_to_openai(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for message in messages:
            provider_message = strip_runtime_context_metadata(message)
            if message.get("role") == "user" and isinstance(message.get("content"), list):
                converted.append(
                    {
                        "role": "user",
                        "content": self._convert_content_blocks_to_openai(message["content"]),
                    }
                )
                continue
            converted.append(provider_message)
        return converted

    @staticmethod
    def _convert_content_blocks_to_openai(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for block in blocks:
            block_type = str(block.get("type") or "").strip()
            if block_type == "text":
                converted.append({"type": "text", "text": str(block.get("text") or "")})
                continue
            if block_type == "image":
                mime_type = str(block.get("mime_type") or "image/png").strip() or "image/png"
                data = str(block.get("data") or "").strip()
                converted.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{mime_type};base64,{data}",
                        },
                    }
                )
                continue
            converted.append(dict(block))
        return converted

    @staticmethod
    def _convert_content_blocks_to_anthropic(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        converted: list[dict[str, Any]] = []
        for block in blocks:
            block_type = str(block.get("type") or "").strip()
            if block_type == "text":
                converted.append({"type": "text", "text": str(block.get("text") or "")})
                continue
            if block_type == "image":
                mime_type = str(block.get("mime_type") or "image/png").strip() or "image/png"
                data = str(block.get("data") or "").strip()
                converted.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": mime_type,
                            "data": data,
                        },
                    }
                )
                continue
            converted.append(dict(block))
        return converted

    def _parse_anthropic_response(self, response: Any) -> ProviderResponse:
        if getattr(response, "stop_reason", None) == "max_tokens":
            raise OutputLimitReached(self._extract_anthropic_usage(response))
        tool_calls: list[ProviderToolCall] = []
        content_text_parts: list[str] = []
        assistant_blocks: list[dict[str, Any]] = []

        for block in response.content:
            if block.type == "text":
                text_value = block.text or ""
                content_text_parts.append(text_value)
                assistant_blocks.append({"type": "text", "text": text_value})
            elif block.type == "thinking":
                # Extended-thinking blocks must be echoed back verbatim (with
                # their signature) on the follow-up tool turn — Anthropic rejects
                # tool turns whose thinking blocks were stripped (#99).
                assistant_blocks.append(
                    {
                        "type": "thinking",
                        "thinking": getattr(block, "thinking", "") or "",
                        "signature": getattr(block, "signature", None),
                    }
                )
            elif block.type == "redacted_thinking":
                assistant_blocks.append(
                    {"type": "redacted_thinking", "data": getattr(block, "data", None)}
                )
            elif block.type == "tool_use":
                tool_calls.append(
                    ProviderToolCall(
                        id=block.id,
                        name=block.name,
                        arguments=block.input,
                    )
                )
                assistant_blocks.append(
                    {
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    }
                )

        if getattr(response, "stop_reason", None) == "refusal":
            text = "".join(content_text_parts)
            return ProviderResponse(content=text + refusal_notice(bool(text)), metadata={"finish_reason": "refusal"},
                                    usage=self._extract_anthropic_usage(response))
        if tool_calls:
            return ProviderResponse(
                tool_calls=tool_calls,
                assistant_message={"role": "assistant", "content": assistant_blocks},
                usage=self._extract_anthropic_usage(response),
            )
        provider_response = self._build_content_response("".join(content_text_parts))
        provider_response.usage = self._extract_anthropic_usage(response)
        return provider_response

    def _parse_openai_response(self, response: Any) -> ProviderResponse:
        choice = response.choices[0]
        message = choice.message
        content = (message.content or "") + (getattr(message, "refusal", None) or "")

        tool_calls: list[ProviderToolCall] = []
        raw_tool_calls: list[dict[str, Any]] = []
        if hasattr(message, "tool_calls") and message.tool_calls:
            for tool_call in message.tool_calls:
                arguments: dict[str, Any] = {}
                if tool_call.function.arguments:
                    try:
                        arguments = json.loads(tool_call.function.arguments)
                    except json.JSONDecodeError:
                        arguments = {"raw": tool_call.function.arguments}

                tool_calls.append(
                    ProviderToolCall(
                        id=tool_call.id,
                        name=tool_call.function.name,
                        arguments=arguments,
                    )
                )
                raw_tool_calls.append(
                    {
                        **google_tool_signature(tool_call),
                        "id": tool_call.id,
                        "type": "function",
                        "function": {
                            "name": tool_call.function.name,
                            "arguments": tool_call.function.arguments or "{}",
                        },
                    }
                )

        if tool_calls:
            return ProviderResponse(
                tool_calls=tool_calls,
                assistant_message={
                    "role": "assistant",
                    "content": content,
                    "tool_calls": raw_tool_calls,
                    **({"reasoning_content": message.reasoning_content}
                       if getattr(message, "reasoning_content", None) else {}),
                    **({"encrypted_content": message.encrypted_content}
                       if getattr(message, "encrypted_content", None) else {}),
                    **({"responses_reasoning": message.responses_reasoning}
                       if getattr(message, "responses_reasoning", None) else {}),
                },
                metadata=self._build_openai_metadata(choice, message, raw_tool_calls),
                usage=self._extract_openai_usage(response),
            )

        provider_response = self._build_content_response(content)
        provider_response.metadata = self._build_openai_metadata(choice, message, raw_tool_calls)
        if not content.strip() and getattr(choice, "finish_reason", None) == "stop" and is_blank_chat_part(response):
            provider_response.metadata["blank_chat_stop"] = True
        provider_response.usage = self._extract_openai_usage(response)
        return provider_response

    def _build_openai_metadata(
        self,
        choice: Any,
        message: Any,
        raw_tool_calls: list[dict[str, Any]],
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "provider": self._provider_name() or type(self.llm).__name__,
            "provider_plan": getattr(self.llm, "provider_plan", None),
            "model": getattr(self.llm, "model_name", "unknown"),
            "finish_reason": getattr(choice, "finish_reason", None),
            "tool_call_count": len(raw_tool_calls),
            "has_content": bool(getattr(message, "content", None)),
        }
        if hasattr(message, "model_dump"):
            try:
                dumped = message.model_dump()
                dumped.pop("responses_reasoning", None)
                dumped.pop("encrypted_content", None)
                metadata["raw_message"] = dumped
            except Exception:
                pass
        else:
            metadata["raw_message"] = {
                "role": getattr(message, "role", None),
                "content": getattr(message, "content", None),
                "tool_calls": raw_tool_calls or None,
            }
        return metadata

    def normalize_content_response(self, content: Any) -> ProviderResponse:
        """Normalize plain text content into ProviderResponse with legacy parsing fallback."""
        return self._build_content_response(content)

    def _build_content_response(self, content: Any) -> ProviderResponse:
        """Build provider response from plain text content with legacy tool-call fallback."""
        raw_content = content if isinstance(content, str) else str(content or "")
        normalized_content = sanitize_llm_text(raw_content)
        parsed_tool_calls = [
            ProviderToolCall(
                id=parsed_call.id,
                name=parsed_call.name,
                arguments=parsed_call.arguments,
            )
            for parsed_call in parse_legacy_tool_calls(raw_content)
        ]
        if parsed_tool_calls:
            return ProviderResponse(
                content=normalized_content,
                tool_calls=parsed_tool_calls,
                assistant_message={
                    "role": "assistant",
                    "content": normalized_content,
                },
            )
        return ProviderResponse(content=normalized_content)

    @staticmethod
    def _extract_openai_usage(response: Any) -> ProviderUsage | None:
        usage = ProviderBridgeResponseMixin._extract_openai_stream_usage(getattr(response, "usage", None))
        if usage is not None:
            usage.service_tier = getattr(response, "service_tier", None) or usage.service_tier
        return usage

    @staticmethod
    def _extract_anthropic_usage(response: Any) -> ProviderUsage | None:
        usage = getattr(response, "usage", None)
        if usage is None:
            return None
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        cache_read_tokens = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        cache_write_tokens = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        # 1h-TTL writes are billed at 2x base input vs 1.25x for 5m; the API
        # reports the split under usage.cache_creation.ephemeral_1h_input_tokens.
        cache_write_1h_tokens = _nested_int(usage, "cache_creation", "ephemeral_1h_input_tokens")
        prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
        completion_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        return ProviderUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            reasoning_tokens=0,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            cache_write_1h_tokens=cache_write_1h_tokens,
            cache_fields_seen=_anthropic_cache_fields_seen(usage),
        )

    def _attach_trace_metrics(
        self,
        *,
        provider_response: ProviderResponse,
        usage: ProviderUsage | None,
        latency_ms: int,
        thinking_depth: ThinkingDepth,
        disable_thinking: bool | None = None,
    ) -> None:
        thinking_depth = self.resolve_effective_reasoning_depth(thinking_depth)
        metadata = dict(provider_response.metadata or {})
        metadata["trace_metrics"] = {
            "provider": self._provider_name() or type(self.llm).__name__,
            "provider_plan": getattr(self.llm, "provider_plan", None),
            "model": str(getattr(self.llm, "model_name", "unknown")),
            "input_tokens": int(usage.prompt_tokens if usage else 0),
            "output_tokens": int(usage.completion_tokens if usage else 0),
            "total_tokens": int(usage.total_tokens if usage else 0),
            "reasoning_tokens": int(usage.reasoning_tokens if usage else 0),
            "cache_read_tokens": int(usage.cache_read_tokens if usage else 0),
            "cache_write_tokens": int(usage.cache_write_tokens if usage else 0),
            "cache_write_1h_tokens": int(usage.cache_write_1h_tokens if usage else 0),
            "cache_write_12h_tokens": int(usage.cache_write_12h_tokens if usage else 0),
            "cache_fields_seen": bool(usage.cache_fields_seen if usage else False),
            "thinking_enabled": thinking_depth != ThinkingDepth.NONE,
            "thinking_depth": thinking_depth.value,
            "duration_ms": int(latency_ms),
        }
        provider_response.metadata = metadata

    @staticmethod
    def _usage_int(usage: ProviderUsage | dict[str, Any] | None, *keys: str) -> int:
        if usage is None:
            return 0
        for key in keys:
            value = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
            if value is None:
                continue
            if not isinstance(value, (int, float, str)):
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
        return 0

    async def _emit_usage_event(
        self,
        *,
        success: bool,
        latency_ms: int,
        usage: ProviderUsage | dict[str, Any] | None,
        event_context: dict[str, Any] | None,
        error: str | None = None,
    ) -> None:
        """Publish a SpanCompleted(node_type='llm_call') event for this LLM call."""
        from magi.runtime_trace.span_publisher import publish_trace_span, resolve_event_bus
        from magi.runtime_trace import enrich_event_context_with_turn_trace
        from magi.events.tracing import current_trace_context
        from magi.events.domain_payloads import ToolError

        context = enrich_event_context_with_turn_trace(event_context)
        model = self._usage_event_model()
        started_at_ms, ended_at_ms = _usage_event_timing_ms(latency_ms)
        if private_kind := usage_only_request_kind():
            # Never attach a private preview or provider error body to a live turn.
            context = {key: context[key] for key in ("billing", "cost_override") if key in context}
            context["request_kind"] = private_kind
            trace_id, parent_span_id = uuid.uuid4().hex, None
            error = "Model request failed" if error else None
        else:
            trace_id, parent_span_id = _usage_trace_parent(context, current_trace_context())
        error_obj = (
            ToolError(type="LLMError", message=str(error)[:1000]) if not success and error else None
        )

        try:
            await publish_trace_span(
                event_bus=resolve_event_bus(fallback=None),
                node_type="llm_call",
                name=model,
                trace_id=trace_id,
                parent_span_id=parent_span_id,
                status="ok" if success else "error",
                started_at_ms=started_at_ms,
                ended_at_ms=ended_at_ms,
                error=error_obj,
                turn_id=context.get("turn_id"),
                attributes=self._usage_event_attributes(context=context, usage=usage),
            )
        except Exception:
            logger.exception("publish llm_call SpanCompleted failed")

    def _usage_event_model(self) -> str:
        return str(getattr(self.llm, "model_name", "unknown"))

    def _usage_event_attributes(
        self,
        *,
        context: dict[str, Any],
        usage: ProviderUsage | dict[str, Any] | None,
    ) -> dict[str, Any]:
        request_preview, response_preview = _usage_event_previews(context)
        tokens = self._usage_token_attributes(usage)
        if self._provider_name() == "kimi" and (context.get("billing") or {}).get("cache_ttl") == "1h":
            tokens["cache_write_1h_tokens"] = tokens["cache_write_tokens"]
        return {
            **self._usage_event_identity_attributes(context),
            **tokens,
            "cost_override": context.get("cost_override"),
            "billing": {
                **(context.get("billing") or {}),
                "endpoint_host": urlsplit(str(getattr(self.llm, "base_url", "") or "")).hostname,
                "service_tier": _usage_value(usage, "service_tier") or (
                    "default" if self._provider_name() == "grok"
                    else (context.get("billing") or {}).get("service_tier", "default")
                ),
            },
            "cache_observation": context.get("cache_observation"),
            "usage_available": usage is not None,
            "request_preview": request_preview,
            "response_preview": response_preview,
            "input_preview": request_preview,
            "output_preview": response_preview,
            "correlation_id": context.get("correlation_id"),
            "session_id": context.get("session_id"),
            "turn_id": context.get("turn_id"),
            "agent_id": context.get("agent_id"),
        }

    def _usage_event_identity_attributes(self, context: dict[str, Any]) -> dict[str, Any]:
        provider_plan = str(getattr(self.llm, "provider_plan", "") or "").strip() or None
        return {
            "request_id": str(context.get("request_id") or uuid.uuid4().hex[:8]),
            "provider": self._provider_name() or type(self.llm).__name__,
            "provider_plan": provider_plan,
            "model": self._usage_event_model(),
            "request_kind": str(context.get("request_kind") or "chat"),
        }

    def _usage_token_attributes(
        self,
        usage: ProviderUsage | dict[str, Any] | None,
    ) -> dict[str, Any]:
        prompt_tokens = self._usage_int(usage, "prompt_tokens", "input_tokens")
        completion_tokens = self._usage_int(usage, "completion_tokens", "output_tokens")
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "input_tokens": prompt_tokens,
            "output_tokens": completion_tokens,
            "total_tokens": self._usage_int(usage, "total_tokens")
            or prompt_tokens + completion_tokens,
            "reasoning_tokens": self._usage_int(usage, "reasoning_tokens"),
            "cache_read_tokens": self._usage_int(usage, "cache_read_tokens"),
            "cache_write_tokens": self._usage_int(usage, "cache_write_tokens"),
            "cache_write_1h_tokens": self._usage_int(usage, "cache_write_1h_tokens"),
            "cache_write_12h_tokens": self._usage_int(usage, "cache_write_12h_tokens"),
            "cache_fields_seen": _usage_cache_fields_seen(usage),
        }
