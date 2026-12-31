"""Contracts for prompt-context ownership within the context layer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .schema import PromptAssemblyContext


@dataclass(frozen=True, slots=True)
class ChatAssociationRequest:
    """Admission context for an optional reference in native chat."""

    excluded_turn_ids: frozenset[str]
    pin_owner_delivery: Callable[[], Awaitable[bool]]
    persona_id: str | None = None


@dataclass(slots=True)
class ContextPolicyDecision:
    """Decision describing how implicit prompt context should be gathered."""

    retrieve_implicit_memory: bool
    retrieval_query: Optional[str]
    allowed_layers: tuple[str, ...] = ("L0",)


@dataclass(slots=True)
class PromptPackage:
    """Fully assembled prompt artifacts consumed by task-agent handlers."""

    prompt_context: PromptAssemblyContext
    system_prompt: str
    runtime_world_state: str = ""
    working_context: str = ""
    recent_tool_errors_block: str = ""
    memory_availability: str = "unknown"
    memory_retrieval_status: str = "unknown"
