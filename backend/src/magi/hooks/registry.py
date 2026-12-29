"""Host-owned registrations for the events published by the runtime."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import threading

from magi_plugin_sdk.hooks import HookEventType, HookHandler


@dataclass(frozen=True, slots=True)
class HookDescription:
    event_type: HookEventType
    matcher: str | None
    source: str | None


@dataclass(frozen=True, eq=False, slots=True)
class HookRegistration:
    handler: HookHandler
    matcher: str | None
    source: str | None

    def accepts(self, key: str | None) -> bool:
        return self.matcher is None or (key is not None and self.matcher in key)


class HookRegistry:
    """Keep ownership and matching local to each registration, even for shared handlers."""

    def __init__(self) -> None:
        self._handlers: dict[HookEventType, list[HookRegistration]] = {}
        self._lock = threading.Lock()

    def register(
        self,
        event_type: HookEventType,
        handler: HookHandler,
        *,
        matcher: str | None = None,
        source: str | None = None,
    ) -> Callable[[], None]:
        if not isinstance(event_type, HookEventType):
            raise ValueError("Unsupported hook event")
        if not asyncio.iscoroutinefunction(handler):
            raise TypeError(f"Hook handler for {event_type.value} must be async")
        if matcher is not None and (not isinstance(matcher, str) or not matcher.strip()):
            raise ValueError("Hook matcher must be a nonempty string")
        registration = HookRegistration(handler, matcher, source)
        with self._lock:
            self._handlers.setdefault(event_type, []).append(registration)

        def dispose() -> None:
            with self._lock:
                entries = self._handlers.get(event_type)
                if entries and registration in entries:
                    entries.remove(registration)
                    if not entries:
                        del self._handlers[event_type]

        return dispose

    def clear(self) -> None:
        with self._lock:
            self._handlers.clear()

    def handlers_for(
        self, event_type: HookEventType, matcher_key: str | None
    ) -> tuple[HookRegistration, ...]:
        with self._lock:
            return tuple(item for item in self._handlers.get(event_type, ()) if item.accepts(matcher_key))

    def describe(self) -> list[HookDescription]:
        """Return one consistent inventory without executable handlers."""
        with self._lock:
            return [
                HookDescription(event, item.matcher, item.source)
                for event, items in self._handlers.items()
                for item in items
            ]

    def total(self) -> int:
        with self._lock:
            return sum(len(v) for v in self._handlers.values())
