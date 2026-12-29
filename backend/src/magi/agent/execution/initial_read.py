"""An admitted read obligation and its optional owner-defined answer contract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ReadAnswer:
    """The visible text and the exact recall projection supporting it."""

    text: str
    citations: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class InitialRead:
    """Only a standalone operation can supply a deterministic answer."""

    query: str = field(repr=False)
    respond: Callable[[str, dict[str, Any]], ReadAnswer] | None = None
