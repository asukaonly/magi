"""Project one normalized provider result onto the function-calling decision."""

from __future__ import annotations

from typing import Any, Protocol

from ....config.models import ThinkingDepth
from ....llm.base import LLMAdapter
from .llm_invocation import ProviderCallResult
from .types import ToolCall


class ContextCompactorProtocol(Protocol):
    def record_input_tokens(self, tokens: int) -> None: ...

    def get_usage(self) -> dict[str, Any] | None: ...


def build_llm_response_payload(
    *,
    call: ProviderCallResult,
    context_compactor: ContextCompactorProtocol,
    effective_depth: ThinkingDepth,
    duration_ms: int,
    model: LLMAdapter,
) -> dict[str, Any]:
    response = call.provider_response
    usage = response.usage
    result: dict[str, Any] = {
        "content": response.content,
        "llm_trace": {
            "span_id": call.span_id,
            "provider": model.provider_name,
            "model": model.model_name,
            "thinking_depth": effective_depth.value,
            "thinking_enabled": effective_depth is not ThinkingDepth.NONE,
            "duration_ms": duration_ms,
            "usage_available": usage is not None,
            **(usage.trace_counts() if usage is not None else {}),
        },
    }
    if usage is not None:
        context_compactor.record_input_tokens(usage.prompt_tokens)
        context_usage = context_compactor.get_usage()
        if context_usage is not None:
            result["context_usage"] = {
                **context_usage,
                "measurement": "actual",
                "model_provider": model.provider_name,
                "model_id": model.model_name,
            }
    if response.metadata.get("printed_memory_lookup"):
        result["printed_memory_lookup"] = True
    if response.assistant_message:
        result["assistant_message"] = response.assistant_message
    if response.tool_calls:
        result["tool_calls"] = [
            ToolCall(id=item.id, name=item.name, arguments=item.arguments)
            for item in response.tool_calls
        ]
    if call.streamed:
        result["streamed"] = True
    return result
