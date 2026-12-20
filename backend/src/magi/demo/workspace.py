"""Serialized ownership of a disposable demo and its private database generation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory

from ..core.async_cleanup import finish_cleanup
from .content import Edition
from .experiences import DemoExperiences
from .history import open_history
from .session import Conflict, InvalidSelection, Session


class Unavailable(Exception):
    """An incomplete generation cannot serve reads or writes."""


class Workspace:
    """A single worker owns exactly one generation, never a supplied database."""

    def __init__(self, root: Path, edition: Edition) -> None:
        self._root = root
        self._edition = edition
        self._lock = asyncio.Lock()
        self._resources = AsyncExitStack()
        self._current: Session | None = None

    async def _clear(self) -> None:
        self._current = None
        await finish_cleanup(self._resources.aclose())

    async def _start(self) -> Session:
        async with AsyncExitStack() as stack:
            folder = stack.enter_context(TemporaryDirectory(prefix="visit-", dir=self._root))
            history = await stack.enter_async_context(
                open_history(Path(folder), self._edition.records)
            )
            albums = DemoExperiences(history, self._edition.experiences)
            await albums.seed()
            session = Session(self._edition, history, albums)
            self._resources = stack.pop_all()
            self._current = session
            return session

    @asynccontextmanager
    async def lifetime(self) -> AsyncIterator[None]:
        await self._start()
        try:
            yield
        finally:
            async with self._lock:
                await self._clear()

    @asynccontextmanager
    async def access(
        self, revision: str | None = None, *, reset: bool = False
    ) -> AsyncIterator[Session]:
        """Check optimistic concurrency under the same lock that protects curation."""
        async with self._lock:
            session = self._current
            if session is None:
                raise Unavailable
            if revision is not None and session.revision != revision:
                raise Conflict
            if reset:
                await self._clear()
                session = await self._start()
            try:
                yield session
            except (InvalidSelection, Conflict):
                raise
            except BaseException:
                # A multi-command edit may have committed only some steps. Retire the
                # whole generation, including on IPC cancellation, instead of serving it.
                if revision is not None:
                    await self._clear()
                raise
            else:
                if revision is not None:
                    session.revision = token_hex(16)
