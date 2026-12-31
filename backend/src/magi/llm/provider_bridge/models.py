"""Normalized provider bridge response models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...core.chat_expression import is_memory_call_text
from ..parsers import sanitize_llm_text
from .tool_protocol import UnexpectedToolCallError, tool_arguments


@dataclass
class ProviderToolCall:
    """Normalized tool call returned by a provider."""

    id: str
    name: str
    arguments: dict[str, Any]

    @classmethod
    def from_provider(
        cls, call_id: str, name: str, arguments: str | dict[str, Any], usage: ProviderUsage | None,
    ) -> ProviderToolCall:
        """Reject the entire batch before publishing calls, keeping only its usage."""
        try:
            return cls(call_id, name, tool_arguments(arguments))
        except (ValueError, TypeError) as exc:
            raise UnexpectedToolCallError(usage) from exc

    def __post_init__(self) -> None:
        if not all(isinstance(field, str) and field.strip() for field in (self.id, self.name)):
            raise ValueError("Tool call requires an ID and name")
        if not isinstance(self.arguments, dict):
            raise ValueError("Tool arguments must be an object")


@dataclass
class ProviderUsage:
    """Normalized token usage returned by a provider."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    # TTL-specific counts are subsets of cache_write_tokens, never extra input.
    cache_write_1h_tokens: int = 0
    cache_write_12h_tokens: int = 0
    service_tier: str | None = None
    # Whether the provider usage payload exposed cache-specific fields at all.
    # This distinguishes "provider reported zero cache" from "provider did not
    # report cache fields", which is essential for cache diagnostics.
    cache_fields_seen: bool = False

    def __post_init__(self) -> None:
        if not self.total_tokens:
            self.total_tokens = self.prompt_tokens + self.completion_tokens

    def stream_counts(self) -> dict[str, int]:
        """Pass normalized counts to streaming consumers without provider payloads."""
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_write_1h_tokens": self.cache_write_1h_tokens,
            "cache_write_12h_tokens": self.cache_write_12h_tokens,
            "cache_fields_seen": self.cache_fields_seen,
        }

    @classmethod
    def from_stream(cls, counts: dict[str, int] | None) -> ProviderUsage | None:
        """A missing input/output breakdown cannot be counted as a zero-token response."""
        if not counts or "prompt_tokens" not in counts or "completion_tokens" not in counts:
            return None
        return cls(
            prompt_tokens=counts["prompt_tokens"],
            completion_tokens=counts["completion_tokens"],
            total_tokens=counts.get("total_tokens", counts["prompt_tokens"] + counts["completion_tokens"]),
            reasoning_tokens=counts.get("reasoning_tokens", 0),
            cache_read_tokens=counts.get("cache_read_tokens", 0),
            cache_write_tokens=counts.get("cache_write_tokens", 0),
            cache_write_1h_tokens=counts.get("cache_write_1h_tokens", 0),
            cache_write_12h_tokens=counts.get("cache_write_12h_tokens", 0),
            cache_fields_seen=bool(counts.get("cache_fields_seen", False)),
        )

    def trace_counts(self) -> dict[str, int]:
        counts = self.stream_counts()
        counts["input_tokens"] = counts.pop("prompt_tokens")
        counts["output_tokens"] = counts.pop("completion_tokens")
        return counts


@dataclass
class ProviderResponse:
    """Keep display text separate from the native assistant message used for replay."""

    content: str = ""
    tool_calls: list[ProviderToolCall] = field(default_factory=list)
    assistant_message: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    usage: ProviderUsage | None = None

    def __post_init__(self) -> None:
        if len({call.id for call in self.tool_calls}) != len(self.tool_calls):
            raise UnexpectedToolCallError(self.usage)
        if is_memory_call_text(self.content):
            self.metadata = {**self.metadata, "printed_memory_lookup": True}
            self.content = ""
        else:
            self.content = sanitize_llm_text(self.content)


@dataclass
class ToolStreamResult:
    """Result of a streaming tool-call LLM invocation."""

    provider_response: ProviderResponse
    text_chunks_emitted: int = 0
    has_tool_calls: bool = False
