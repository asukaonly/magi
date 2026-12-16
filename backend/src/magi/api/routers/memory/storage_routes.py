"""On-demand storage reporting and disposal of reusable history search inputs."""

from fastapi import HTTPException
from pydantic import BaseModel, NonNegativeInt

from ....memory.storage_usage import StorageBreakdown
from . import dependencies
from .router import memory_router


class HistoryCacheUsage(BaseModel):
    used_bytes: NonNegativeInt
    budget_bytes: NonNegativeInt


class MemoryStorageReport(BaseModel):
    disk: StorageBreakdown
    cache: HistoryCacheUsage
    inspected: bool


@memory_router.get("/storage", response_model=MemoryStorageReport)
async def memory_storage_report(inspect_pages: bool = False) -> MemoryStorageReport:
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.storage_usage is None:
        raise HTTPException(status_code=503, detail="Memory storage reporting is unavailable")
    disk = await memory.storage_usage.breakdown(inspect_pages=inspect_pages)
    index = memory.history_index
    return MemoryStorageReport(
        disk=disk, inspected=inspect_pages,
        cache=HistoryCacheUsage(used_bytes=index.used, budget_bytes=index.limit),
    )


@memory_router.delete("/history-cache", response_model=HistoryCacheUsage)
async def clear_history_cache() -> HistoryCacheUsage:
    memory = dependencies._resolve_unified_memory()
    if memory is None:
        raise HTTPException(status_code=503, detail="Memory runtime is unavailable")
    index = memory.history_index
    index.clear()
    return HistoryCacheUsage(used_bytes=index.used, budget_bytes=index.limit)
