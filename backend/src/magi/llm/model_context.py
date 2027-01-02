"""Resolved model identity and context limits for one LLM invocation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelContextProfile:
    """Model identity and provider limits that must travel with an adapter."""

    provider_id: str
    model_id: str
    context_window: int | None
    max_output_tokens: int | None
    supports_images: bool = False
    supports_tool_calls: bool = True
    supports_images_with_tools: bool = False
    supports_parallel_tools: bool = False
    max_tool_schemas: int | None = None
    max_schema_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """An adapter paired with the limits of the model it invokes."""

    adapter: Any
    context: ModelContextProfile


def model_context_from_selection(selection: object) -> ModelContextProfile:
    """Read the limits shared by the selected adapter and its retrieval requests."""
    limits = getattr(selection, "limits", None)
    context_window = getattr(limits, "context_window", None)
    max_output_tokens = getattr(limits, "max_output_tokens", None)
    return ModelContextProfile(
        provider_id=str(getattr(selection, "provider_id", "") or ""),
        model_id=str(getattr(selection, "model", "") or ""),
        context_window=(
            context_window
            if isinstance(context_window, int) and context_window > 0
            else None
        ),
        max_output_tokens=(
            max_output_tokens
            if isinstance(max_output_tokens, int) and max_output_tokens > 0
            else None
        ),
        supports_images=bool(
            getattr(getattr(selection, "capabilities", None), "vision", False)
        ),
        supports_tool_calls=bool(
            getattr(
                getattr(selection, "capabilities", None), "tool_calling", True
            )
        ),
        supports_images_with_tools=bool(
            getattr(getattr(selection, "capabilities", None), "vision", False)
            and getattr(
                getattr(selection, "capabilities", None),
                "tool_calling",
                True,
            )
        ),
        supports_parallel_tools=False,
        max_tool_schemas=(
            getattr(limits, "max_tool_schemas", None)
            if isinstance(getattr(limits, "max_tool_schemas", None), int)
            and getattr(limits, "max_tool_schemas", 0) > 0
            else None
        ),
        max_schema_tokens=(
            getattr(limits, "max_schema_tokens", None)
            if isinstance(getattr(limits, "max_schema_tokens", None), int)
            and getattr(limits, "max_schema_tokens", 0) > 0
            else None
        ),
    )


def automatic_output_reserve(profile: ModelContextProfile, *, unknown_capacity: int = 8_192) -> int:
    """Reserve practical generation headroom without reserving the model's full capacity."""
    window = profile.context_window if profile.context_window and profile.context_window > 0 else 128_000
    capacity = profile.max_output_tokens if profile.max_output_tokens and profile.max_output_tokens > 0 else unknown_capacity
    return max(1, min(65_536, capacity, window // 4))


def unknown_model_context(adapter: Any | None) -> ModelContextProfile:
    """Describe an injected adapter whose provider limits are unavailable."""
    provider_id = str(
        getattr(adapter, "provider_name", None)
        or getattr(adapter, "provider", None)
        or "unknown"
    )
    model_id = str(
        getattr(adapter, "model_name", None)
        or getattr(adapter, "model_id", None)
        or "unknown"
    )
    return ModelContextProfile(
        provider_id=provider_id,
        model_id=model_id,
        context_window=None,
        max_output_tokens=None,
        supports_images=False,
        supports_tool_calls=True,
        supports_images_with_tools=False,
        supports_parallel_tools=False,
        max_tool_schemas=None,
        max_schema_tokens=None,
    )


__all__ = ["ModelContextProfile", "ResolvedModel", "model_context_from_selection", "unknown_model_context"]
