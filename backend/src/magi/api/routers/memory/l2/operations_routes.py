"""L2 pipeline operation API routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import dependencies
from ..helpers import memory_t
from ..router import memory_router
from ..post_turn_status import resolve_post_turn_service, PostTurnProcessingStatus


@memory_router.post("/l2/projection-flush")
async def trigger_l2_projection_flush():
    """Immediately claim pending durable L2 projection jobs."""
    unified_memory = dependencies._resolve_unified_memory()
    if not unified_memory:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.system_uninitialized", "Memory system not initialized"),
        )

    batch_count = await unified_memory.flush_l2_projection_jobs()
    return {"queued": batch_count > 0, "batch_count": batch_count}


class RetryFailedProcessingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=100, ge=1, le=100)


class RetryFailedExtractionsBody(RetryFailedProcessingBody):
    model_config = ConfigDict(extra="forbid", strict=True)

    event_ids: list[Annotated[str, Field(min_length=1, max_length=512)]] | None = Field(
        default=None, min_length=1, max_length=100
    )

    @field_validator("event_ids")
    @classmethod
    def validate_event_ids(cls, value: list[str] | None) -> list[str]:
        if value is None:
            raise ValueError("Omit event_ids to retry all eligible failures")
        if any(event_id != event_id.strip() for event_id in value):
            raise ValueError("Event IDs must not contain surrounding whitespace")
        return list(dict.fromkeys(value))


class RetryFailedExtractionsResponse(BaseModel):
    queued_count: int = Field(ge=0)
    remaining_count: int = Field(ge=0)


@memory_router.post("/l2/retry-failed", response_model=RetryFailedExtractionsResponse)
async def retry_failed_l2_extractions(body: RetryFailedExtractionsBody):
    """Retry a bounded batch after the user has repaired the failure cause."""
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l2 is None or memory.l2_pipeline is None:
        raise HTTPException(status_code=503, detail="Memory extraction is unavailable")
    return await memory.retry_failed_l2_extractions(limit=body.limit, event_ids=body.event_ids)


@memory_router.post("/post-turn/retry-failed", response_model=RetryFailedExtractionsResponse)
async def retry_failed_post_turn_processing(body: RetryFailedProcessingBody):
    """Resume bounded conversation batches without repeating settled effects."""
    service = resolve_post_turn_service()
    if service is None:
        raise HTTPException(status_code=503, detail="Conversation processing is unavailable")
    queued = await service.retry_failed(limit=body.limit)
    processing = PostTurnProcessingStatus.model_validate(await service.get_status())
    return {"queued_count": queued, "remaining_count": processing.failed}
