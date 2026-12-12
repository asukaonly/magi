"""L2 user-agency and forget API routes."""

from __future__ import annotations

from fastapi import HTTPException, status

from magi.memory.forgetting.source_review import SourcePreviewConflict

from .. import dependencies
from ..helpers import memory_t
from ..router import memory_router
from ..schemas import (
    ConfirmForgetSourceRequest,
    ForgetEntityRequest,
    ForgetEntityResponse,
    ForgetEpisodeRequest,
    ForgetEpisodeResponse,
    ForgetSourcePreview,
    ForgetSourceRequest,
    ForgetSourceResponse,
    ForgetTimeRangeRequest,
)


@memory_router.post("/forget/entity", response_model=ForgetEntityResponse)
async def forget_entity(body: ForgetEntityRequest):
    """Cascade forget: invalidate all L2 records derived from an entity."""
    unified_memory = dependencies._resolve_unified_memory()
    if not unified_memory or not unified_memory.l2:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l2_store_uninitialized", "L2 store not initialized"),
        )
    if body.delete_l1_events and unified_memory.l1 is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l1_store_uninitialized", "L1 store not initialized"),
        )

    return await unified_memory.forget_entity_memory(
        entity_id=body.entity_id,
        delete_l1_events=body.delete_l1_events,
    )


@memory_router.post("/forget/time-range", response_model=ForgetEntityResponse)
async def forget_time_range(body: ForgetTimeRangeRequest):
    """Cascade forget: invalidate L2 records inferred during a time range."""
    if body.end <= body.start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=memory_t(
                "memory.errors.end_must_be_greater_than_start", "end must be greater than start"
            ),
        )

    unified_memory = dependencies._resolve_unified_memory()
    if not unified_memory or not unified_memory.l2:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l2_store_uninitialized", "L2 store not initialized"),
        )
    if body.delete_l1_events and unified_memory.l1 is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l1_store_uninitialized", "L1 store not initialized"),
        )

    return await unified_memory.forget_time_range_memory(
        start=body.start,
        end=body.end,
        delete_l1_events=body.delete_l1_events,
    )


@memory_router.post("/forget/episode", response_model=ForgetEpisodeResponse)
async def forget_episode(body: ForgetEpisodeRequest):
    """Invalidate a specific episode and optionally its member events."""
    unified_memory = dependencies._resolve_unified_memory()
    if not unified_memory or not unified_memory.l2:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l2_store_uninitialized", "L2 store not initialized"),
        )
    if body.delete_events and unified_memory.l1 is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l1_store_uninitialized", "L1 store not initialized"),
        )

    result = await unified_memory.forget_episode_memory(
        episode_id=body.episode_id,
        delete_events=body.delete_events,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=memory_t("memory.errors.episode_not_found", "Episode not found"),
        )

    return result


def _require_source_store():
    unified_memory = dependencies._resolve_unified_memory()
    if not unified_memory or unified_memory.l1 is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.l1_store_uninitialized", "L1 store not initialized"),
        )
    return unified_memory


@memory_router.post("/forget/source/preview", response_model=ForgetSourcePreview)
async def preview_forget_source(body: ForgetSourceRequest) -> ForgetSourcePreview:
    store = _require_source_store()
    preview = await store.preview_source_memory(source_name=body.source_name, connection_id=body.connection_id)
    return ForgetSourcePreview(
        source_name=body.source_name, connection_id=body.connection_id,
        record_count=preview.record_count, preview_token=preview.preview_token,
    )


@memory_router.post("/forget/source", response_model=ForgetSourceResponse)
async def forget_source(body: ConfirmForgetSourceRequest):
    """Cascade forget active and archived records in the confirmed scope."""
    try:
        return await _require_source_store().forget_source_memory(
            source_name=body.source_name, connection_id=body.connection_id, preview_token=body.preview_token,
        )
    except SourcePreviewConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Source deletion requires a fresh preview",
        ) from exc
