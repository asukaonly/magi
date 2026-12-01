"""SQLite location and shared initialization for cognition repositories."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CognitionDatabase:
    db_path: str
    initialize: Callable[[], Awaitable[None]]
