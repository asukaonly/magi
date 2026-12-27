"""Capacity priority inherited by nested model work."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import IntEnum


class LLMRequestPriority(IntEnum):
    """Priority class for model-capacity scheduling."""

    HIGH = 0
    MEDIUM = 1
    LOW = 2

    @classmethod
    def coerce(cls, value: "LLMRequestPriority | str | int | None") -> "LLMRequestPriority":
        if value is None:
            return cls.HIGH
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"high", "foreground", "interactive"}:
                return cls.HIGH
            if normalized in {"medium", "normal", "manual"}:
                return cls.MEDIUM
            if normalized in {"low", "background", "maintenance"}:
                return cls.LOW
        return cls(int(value))


_MODEL_PRIORITY: ContextVar[LLMRequestPriority] = ContextVar(
    "model_priority", default=LLMRequestPriority.HIGH,
)


def effective_model_priority(priority: LLMRequestPriority | str | int | None = None) -> LLMRequestPriority:
    """Explicit provider options may further defer work but cannot raise its priority."""
    return max(_MODEL_PRIORITY.get(), LLMRequestPriority.coerce(priority))


@contextmanager
def model_priority_scope(priority: LLMRequestPriority) -> Iterator[None]:
    """Bind the capacity class for all nested calls in this task, including streams."""
    token = _MODEL_PRIORITY.set(effective_model_priority(priority))
    try:
        yield
    finally:
        _MODEL_PRIORITY.reset(token)
