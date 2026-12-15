"""A task-local lifetime for provider-owned read resources."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from .async_cleanup import finish_cleanup


class _Readers(Protocol):
    async def close(self) -> None: ...


_R = TypeVar("_R", bound=_Readers)


@dataclass
class _Session:
    owner: asyncio.Task[Any]
    resources: dict[type[_Readers], _Readers] = field(default_factory=dict)
    cleanup: AsyncExitStack = field(default_factory=AsyncExitStack)


_session: ContextVar[_Session | None] = ContextVar("read_session", default=None)


@asynccontextmanager
async def read_session() -> AsyncIterator[None]:
    """Let a sequence of reads reuse resources without pinning a transaction."""
    owner = asyncio.current_task()
    assert owner is not None
    session = _Session(owner)
    token = _session.set(session)
    try:
        yield
    finally:
        _session.reset(token)
        await finish_cleanup(session.cleanup.aclose())


def session_readers(factory: type[_R]) -> _R | None:
    """Create one resource owner per adapter. Child tasks cannot borrow it."""
    session = _session.get()
    if session is None or session.owner is not asyncio.current_task():
        return None
    readers = session.resources.get(factory)
    if readers is None:
        readers = factory()
        session.resources[factory] = readers
        session.cleanup.push_async_callback(readers.close)
    assert isinstance(readers, factory)
    return readers
