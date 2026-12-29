"""Serialize session edits and first acceptance of each client turn."""

from __future__ import annotations

import asyncio
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator


@dataclass(slots=True)
class _Mutation:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


_SESSION_LOCKS: dict[str, _Mutation] = {}
_TURN_LOCKS: dict[str, _Mutation] = {}


@asynccontextmanager
async def _serialize(registry: dict[str, _Mutation], key: str) -> AsyncIterator[None]:
    if not key:
        raise ValueError("Chat mutation identity must not be empty")
    state = registry.get(key)
    if state is None:
        state = registry[key] = _Mutation()
    state.users += 1
    try:
        async with state.lock:
            yield
    finally:
        state.users -= 1
        if not state.users:
            del registry[key]


def chat_session_mutation(session_id: str) -> AbstractAsyncContextManager[None]:
    """Serialize ingress and destructive operations for one session only."""
    return _serialize(_SESSION_LOCKS, session_id.strip())


def chat_turn_mutation(turn_id: str) -> AbstractAsyncContextManager[None]:
    """Serialize first acceptance of a client turn across all sessions."""
    return _serialize(_TURN_LOCKS, turn_id.strip())


__all__ = ["chat_session_mutation", "chat_turn_mutation"]
