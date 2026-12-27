"""Release projection serialization during model I/O and fence dispatch and writeback."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from anyio import move_on_after

from ..corrections.cache_signals import projection_input_revision
from ..projection.errors import ProjectionAttemptFencedError, ProjectionInputsChangedError

if TYPE_CHECKING:
    from ..models import L2BatchJob
    from ..store import L2CognitionStore

_OperationGuard = Callable[[], AbstractAsyncContextManager[None]]
_DISPATCH_GUARD_WAIT_SECONDS = 0.1


class ProjectionDispatchContended(RuntimeError):
    """Release provider capacity while another operation owns the memory guards."""

    async def wait_until_available(self) -> None:
        """Wait outside the provider slot and discard invalidated work promptly."""
        scope = _scope.get()
        if scope is None or asyncio.current_task() is not scope.owner:
            raise ProjectionInputsChangedError("Projection scope no longer available")
        async with scope.protected():
            scope.check_inputs()


@dataclass
class _ProjectionScope:
    store: L2CognitionStore
    job: L2BatchJob
    stack: AsyncExitStack
    owner: asyncio.Task
    operation_guard: _OperationGuard
    prepared_revision: int | None = None

    @asynccontextmanager
    async def protected(self) -> AsyncIterator[None]:
        async with self.operation_guard(), self.store.memory_correction_job_guard():
            yield

    def check_inputs(self) -> None:
        if projection_input_revision(self.store.db_path) != self.prepared_revision:
            raise ProjectionInputsChangedError("Projection inputs changed during model execution")


_scope: ContextVar[_ProjectionScope | None] = ContextVar("l2_projection_scope", default=None)


@asynccontextmanager
async def projection_write_scope(
    store: L2CognitionStore, job: L2BatchJob, operation_guard: _OperationGuard,
) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
        owner = asyncio.current_task()
        assert owner is not None
        scope = _ProjectionScope(store, job, stack, owner, operation_guard)
        await stack.enter_async_context(scope.protected())
        token = _scope.set(scope)
        try:
            yield
        finally:
            _scope.reset(token)


async def check_projection_dispatch() -> None:
    """Recheck the entire attempt after model admission, before any network I/O."""
    scope = _scope.get()
    if scope is None:
        return
    if scope.prepared_revision is None or asyncio.current_task() is not scope.owner:
        raise ProjectionInputsChangedError("Model request outside the owning projection window")
    # A pending exclusive operation can be waiting on another model caller.
    # Bound only guard acquisition while holding capacity, never the lease read.
    async with AsyncExitStack() as stack:
        with move_on_after(_DISPATCH_GUARD_WAIT_SECONDS) as guard_wait:
            await stack.enter_async_context(scope.protected())
        if guard_wait.cancel_called:
            raise ProjectionDispatchContended("Memory guard unavailable at dispatch")
        scope.check_inputs()
        if scope.job.projection_leases:
            await scope.store.projection_jobs.check_running_attempt(scope.job.projection_leases)
            scope.check_inputs()


@asynccontextmanager
async def projection_model_window() -> AsyncIterator[None]:
    """Yield only for a side-effect-free model stage in the owning extraction task."""
    scope = _scope.get()
    if scope is None:
        yield
        return
    if asyncio.current_task() is not scope.owner or scope.prepared_revision is not None:
        raise RuntimeError("Only the projection owner can release its write guard")
    scope.prepared_revision = projection_input_revision(scope.store.db_path)
    await scope.stack.aclose()
    cancelled = False
    try:
        yield
    except asyncio.CancelledError:
        cancelled = True
        raise
    finally:
        # A clear owns the exclusive barrier while cancelling workers. Reentering
        # on cancellation would deadlock it. Provider failures still need fencing.
        if not cancelled:
            await scope.stack.enter_async_context(scope.protected())
            scope.check_inputs()
            leases = scope.job.projection_leases
            if leases and await scope.store.touch_running_projection_jobs(leases) != len(leases):
                raise ProjectionAttemptFencedError("Projection attempt expired during model execution")
            scope.check_inputs()
            scope.prepared_revision = None
