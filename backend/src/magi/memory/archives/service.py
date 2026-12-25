"""Fence historical reads against concurrent forgetting and full memory clears."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
import time
from typing import Literal

from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery

from ..retrieval_budget import DEFAULT_BUDGET
from .progress import ArchiveScan, ArchiveScanTimeout
from .models import ArchiveEventFilter, ArchiveSearchResult
from .ports import ArchiveGovernanceUnavailable, ArchiveSearchRepository


class MemoryArchiveSearch:
    def __init__(
        self,
        *,
        repository: ArchiveSearchRepository,
        operation_guard: Callable[[], AbstractAsyncContextManager[None]],
        operation_epoch: Callable[[], int],
        clear_in_progress: Callable[[], bool],
    ) -> None:
        self._repository = repository
        self._scan_slots = asyncio.Semaphore(DEFAULT_BUDGET.concurrent_scans)
        self._operation_guard = operation_guard
        self._operation_epoch = operation_epoch
        self._clear_in_progress = clear_in_progress

    async def is_empty(self) -> bool:
        epoch = self._operation_epoch()
        self._check_epoch(epoch)
        empty = await self._repository.is_empty()
        self._check_epoch(epoch)
        return empty

    async def history_revision(self) -> bytes:
        return await self._repository.history_revision()

    async def search(
        self,
        *,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
        event_ids: tuple[str, ...] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        layer: Literal["l1", "l3"] | None = None,
        source_filters: tuple[str, ...] | None = None,
        accept_l1: ArchiveEventFilter | None = None,
        match_l1_text: Callable[[str], bool] | None = None,
        scan: ArchiveScan | None = None,
        owner_history: EventHistoryQuery | None = None,
    ) -> ArchiveSearchResult:
        epoch = self._operation_epoch()
        if scan is not None:
            scan.epoch = epoch
        self._check_epoch(epoch)
        # Exact references must not queue behind a long fallback pass.
        slot = self._scan_slots if scan is not None else nullcontext()

        async def read() -> ArchiveSearchResult:
            async with slot, self._operation_guard():
                self._check_epoch(epoch)
                result = await self._repository.search(
                    query=query,
                    limit=limit,
                    offset=offset,
                    event_ids=event_ids,
                    start_time=start_time,
                    end_time=end_time,
                    layer=layer,
                    source_filters=source_filters,
                    accept_l1=accept_l1,
                    match_l1_text=match_l1_text,
                    scan=scan,
                    owner_history=owner_history,
                )
                self._check_epoch(epoch)
                return result

        if scan is None or scan.deadline is None:
            return await read()
        try:
            # Include queueing and the storage operation in the same allowance.
            return await asyncio.wait_for(read(), timeout=scan.deadline - time.monotonic())
        except asyncio.TimeoutError as exc:
            if time.monotonic() < scan.deadline:
                raise
            scan.budget_exhausted = True
            scan.next_cursor = None
            raise ArchiveScanTimeout("Archive scan deadline exceeded") from exc

    def _check_epoch(self, epoch: int) -> None:
        if self._clear_in_progress() or epoch != self._operation_epoch():
            raise ArchiveGovernanceUnavailable("Memory governance changed")
