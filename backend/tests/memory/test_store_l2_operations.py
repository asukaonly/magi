"""Tests for unified memory L2 operation facade methods."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from magi.core.operation_barrier import AsyncOperationBarrier
from magi.memory.store_l2_operations import UnifiedMemoryL2OperationsMixin


class _Harness(UnifiedMemoryL2OperationsMixin):
    def __init__(self, l2, *, l2_pipeline=None) -> None:  # type: ignore[no-untyped-def]
        self.l2 = l2
        self.l2_pipeline = l2_pipeline
        self._memory_barrier = AsyncOperationBarrier()

    def memory_operation_guard(self):
        return self._memory_barrier.operation()


@pytest.mark.asyncio
async def test_flush_only_drains_the_pending_queue():
    l2 = AsyncMock()
    pipeline = AsyncMock()
    pipeline.flush_pending_projection_jobs.return_value = 2
    harness = _Harness(l2, l2_pipeline=pipeline)

    assert await harness.flush_l2_projection_jobs() == 2
    pipeline.flush_pending_projection_jobs.assert_awaited_once_with()
    assert not l2.mock_calls
    assert await _Harness(l2).flush_l2_projection_jobs() == 0
