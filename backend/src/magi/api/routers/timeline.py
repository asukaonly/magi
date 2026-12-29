"""Timeline query API router."""

from __future__ import annotations

from typing import Literal, Optional
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from ... import i18n as core_i18n
from ..runtime_dependencies import get_api_runtime_dependencies
from ...timeline.cover_preferences import TimelineCoverAssetSource
from ...timeline.service import TimelineService
from ...timeline.period_review import calendar_boundaries

from .memory.asset_uploads import attachment_access
from .memory.device_access import owner_device
from .memory.operation_boundary import memory_operation_boundary, stable_seal_read
from .timeline_album import timeline_album_router
from .timeline_reflections import timeline_reflection_router
from .timeline_seals import timeline_seal_router
from .timeline_curation import timeline_curation_router
from .timeline_experiences import timeline_experience_router
from .timeline_history import timeline_history_router

timeline_router = APIRouter()
timeline_router.include_router(timeline_album_router)
timeline_router.include_router(timeline_reflection_router)
timeline_router.include_router(timeline_seal_router)
timeline_router.include_router(timeline_history_router)
timeline_router.include_router(timeline_curation_router)
timeline_router.include_router(timeline_experience_router)
_STABLE_READ = Depends(stable_seal_read, scope="function")


class TimelineEventContextRequest(BaseModel):
    event_ids: list[str] = Field(min_length=1, max_length=5000)


@timeline_router.post("/context", dependencies=[_STABLE_READ])
async def get_timeline_event_context(request: Request, payload: TimelineEventContextRequest):
    return await get_timeline_service().get_event_context_bundle(payload.event_ids, client_id=owner_device(request))


class TimelineCoverPreferenceRequest(BaseModel):
    scale: Literal["month", "week", "day", "hour"]
    start: float
    end: float
    mode: Literal["auto", "asset", "hidden"]
    asset_ref: Optional[str] = None
    source: TimelineCoverAssetSource = "current_period"
    locale: str = "en"


def get_timeline_service() -> TimelineService:
    service = get_api_runtime_dependencies().timeline_service
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=core_i18n.t("timeline.errors.service_unavailable", fallback="Timeline service unavailable"),
        )
    return service


@timeline_router.get("/viewport", dependencies=[_STABLE_READ])
async def get_timeline_viewport(
    request: Request,
    scale: str = Query(pattern="^(month|week|day|hour)$"),
    start: float = Query(...),
    end: float = Query(...),
    query: Optional[str] = Query(default=None, max_length=256, pattern=r"^[^\x00]*$"),
    timezone: Optional[str] = Query(default=None),
    locale: str = Query(default="en"),
    focus: str = Query(default="self", pattern="^self$"),
):
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise HTTPException(status_code=422, detail="Timeline window must be finite and increasing")
    if scale in ('week', 'month') and end - start > 32 * 86400:
        raise HTTPException(status_code=422, detail="Period reviews support at most 32 days")
    if timezone:
        try:
            ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Invalid timeline timezone") from exc
    if scale in ('week', 'month'):
        try:
            boundaries = calendar_boundaries(start, end, timezone)
            if scale == 'week' and len(boundaries) > 8:
                raise ValueError("Week reviews support at most seven calendar days")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    service = get_timeline_service()
    return await service.get_viewport(
        client_id=owner_device(request),
        scale=scale,
        start=start,
        end=end,
        query=query,
        timezone=timezone,
        locale=locale,
        focus=focus,
    )


@timeline_router.post("/cover", dependencies=[Depends(memory_operation_boundary), _STABLE_READ])
async def set_timeline_cover_preference(request: Request, payload: TimelineCoverPreferenceRequest):
    refs = [payload.asset_ref] if payload.mode == "asset" and payload.asset_ref else []
    try:
        async with attachment_access(request, refs):
            return await get_timeline_service().set_cover_preference(
                client_id=owner_device(request),
                scale=payload.scale,
                start=payload.start,
                end=payload.end,
                mode=payload.mode,
                asset_ref=payload.asset_ref,
                source=payload.source,
                locale=payload.locale,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


@timeline_router.get("/standout", dependencies=[_STABLE_READ])
async def get_standout_endpoint(
    request: Request,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    period_start: Optional[float] = Query(default=None),
    period_end: Optional[float] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    locale: Optional[str] = Query(default=None),
    timezone: Optional[str] = Query(default=None),
):
    from datetime import datetime, timezone as dt_timezone

    ps: Optional[float] = period_start
    pe: Optional[float] = period_end
    if ps is None and pe is None and month:
        try:
            year, mo = (int(p) for p in month.split("-", 1))
            start_dt = datetime(year, mo, 1, tzinfo=dt_timezone.utc)
            end_dt = (
                datetime(year + 1, 1, 1, tzinfo=dt_timezone.utc)
                if mo == 12
                else datetime(year, mo + 1, 1, tzinfo=dt_timezone.utc)
            )
            ps = start_dt.timestamp()
            pe = end_dt.timestamp()
        except (ValueError, OverflowError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"invalid month: {month}",
            ) from exc

    service = get_timeline_service()
    items = await service.list_standout(
        client_id=owner_device(request),
        period_start=ps,
        period_end=pe,
        limit=limit,
        locale=locale,
        timezone=timezone,
    )
    return {"month": month, "items": items}


@timeline_router.get("/mood-calendar", dependencies=[_STABLE_READ])
async def get_mood_calendar_endpoint(
    request: Request,
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
):
    service = get_timeline_service()
    return await service.list_mood_calendar(month=month, client_id=owner_device(request))


@timeline_router.get("/asset/{asset_ref:path}", dependencies=[Depends(memory_operation_boundary), _STABLE_READ])
async def get_timeline_asset(request: Request, asset_ref: str) -> Response:
    """Serve an authorized image through its opaque timeline reference."""
    service = get_timeline_service()
    result = await service.serve_asset(asset_ref=asset_ref, client_id=owner_device(request))
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t("timeline.errors.asset_not_found", fallback="Asset not found"),
        )
    body, content_type = result
    return Response(
        content=body, media_type=content_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@timeline_router.get("/context/{anchor_id}", dependencies=[_STABLE_READ])
async def get_timeline_context_bundle(request: Request, anchor_id: str):
    service = get_timeline_service()
    bundle = await service.get_context_bundle(anchor_id, client_id=owner_device(request))
    if bundle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=core_i18n.t(
                "timeline.errors.context_not_found", fallback="Timeline context not found"
            ),
        )
    return bundle
