"""The event owner's filter contract for scoped ranking and final hydration."""
from __future__ import annotations

from typing import TypedDict


class EventSearchScope(TypedDict):
    """Canonical L1 filters. Bounds are inclusive Unix timestamps."""

    session_id: str | None
    user_id: str | None
    event_types: list[str] | None
    source_filters: list[str] | None
    domain_filters: list[str] | None
    exclude_domain: str | None
    time_start: float | None
    time_end: float | None
    l1_retrieval_scopes: list[str] | None
