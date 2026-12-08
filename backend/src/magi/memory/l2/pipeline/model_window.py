"""Release projection serialization during model I/O and revalidate before writeback."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from ..corrections.cache_signals import projection_input_revision
from ..models import L2BatchJob
from ..projection.errors import ProjectionAttemptFencedError, ProjectionInputsChangedError
from ..store import L2CognitionStore


@dataclass(frozen=True)
class _ProjectionScope:
    store: L2CognitionStore
    job: L2BatchJob
    stack: AsyncExitStack
    owner: asyncio.Task


_scope: ContextVar[_ProjectionScope | None] = ContextVar("l2_projection_scope", default=None)


@asynccontextmanager
async def projection_write_scope(store: L2CognitionStore, job: L2BatchJob) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(store.memory_correction_job_guard())
        owner = asyncio.current_task()
        assert owner is not None
        token = _scope.set(_ProjectionScope(store, job, stack, owner))
        try:
            yield
        finally:
            _scope.reset(token)


@asynccontextmanager
async def projection_model_window() -> AsyncIterator[None]:
    """Yield only for a side-effect-free model stage in the owning extraction task."""
    scope = _scope.get()
    if scope is None:
        yield
        return
    if asyncio.current_task() is not scope.owner:
        raise RuntimeError("Only the projection owner can release its write guard")
    revision = projection_input_revision(scope.store.db_path)
    await scope.stack.aclose()
    cancelled = False
    try:
        yield
    except asyncio.CancelledError:
        cancelled = True
        raise
    finally:
        # Reenter even for provider errors: optional stages may recover and write.
        if not cancelled:
            await scope.stack.enter_async_context(scope.store.memory_correction_job_guard())
            if projection_input_revision(scope.store.db_path) != revision:
                raise ProjectionInputsChangedError("Projection inputs changed during model execution")
            leases = scope.job.projection_leases
            if leases and await scope.store.touch_running_projection_jobs(leases) != len(leases):
                raise ProjectionAttemptFencedError("Projection attempt expired during model execution")
