"""Attach a fixed purpose and optional source event to embedding usage spans."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

EmbeddingPurpose = Literal["entity_query", "entity_resolution", "entity_index"]

_usage: ContextVar[tuple[EmbeddingPurpose, str | None] | None] = ContextVar(
    "memory_embedding_usage", default=None,
)


@contextmanager
def embedding_usage(purpose: EmbeddingPurpose, *, event_id: str | None = None) -> Iterator[None]:
    """Attribute actual provider calls without changing their billing category."""
    token = _usage.set((purpose, event_id))
    try:
        yield
    finally:
        _usage.reset(token)


def embedding_event_context() -> dict[str, str]:
    usage = _usage.get()
    if usage is None:
        return {"agent_id": "memory:embedding"}
    purpose, event_id = usage
    context = {"agent_id": f"memory:embedding:{purpose}"}
    if event_id:
        context["turn_id"] = event_id
    return context
