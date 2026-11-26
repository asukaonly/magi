"""Correction and recipient privacy checks for structured L1 recall expansion."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ..privacy_filter import is_active_chat_llm_local, should_exclude_event_from_llm


EventIdBlocklist = Callable[[list[str]], Awaitable[set[str]]]


async def exclude_governed_events(
    events: list[dict[str, Any]],
    *,
    event_id_blocklist: EventIdBlocklist | None,
    is_local_llm: bool | None,
) -> list[dict[str, Any]]:
    """Remove blocked events before structured totals and coverage are computed."""
    local = is_local_llm if is_local_llm is not None else is_active_chat_llm_local()
    if not local:
        events = [row for row in events if not should_exclude_event_from_llm(row, is_local_provider=False)]
    if event_id_blocklist is None:
        return events
    event_ids = [str(event.get("event_id") or "").strip() for event in events]
    blocked = {
        str(event_id).strip()
        for event_id in await event_id_blocklist(event_ids)
        if str(event_id).strip()
    }
    return [
        event
        for event in events
        if str(event.get("event_id") or "").strip()
        and str(event.get("event_id") or "").strip() not in blocked
    ]


__all__ = ["EventIdBlocklist", "exclude_governed_events"]
