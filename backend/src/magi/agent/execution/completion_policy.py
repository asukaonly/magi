"""Completion policy contracts for unified agent runs."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CompletionPolicy:
    """Bound extra repair decisions without changing the evidence required to finish."""

    max_repair_iterations: int = 2

    def __post_init__(self) -> None:
        if type(self.max_repair_iterations) is not int or self.max_repair_iterations < 0:
            raise ValueError("max_repair_iterations must be a nonnegative integer")


__all__ = ["CompletionPolicy"]
