"""Device-authenticated, read-only access to the owner's historical events."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...identity import CANONICAL_LOCAL_USER
from ...memory.history_discovery import AnchorUnavailable, discover
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .memory import dependencies
from .memory.operation_boundary import memory_operation_boundary

timeline_history_router = APIRouter(dependencies=[Depends(memory_operation_boundary)])


class HistoryScope(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)

    query: str = Field(default="", max_length=256, pattern=r"^[^\x00]*$")
    start: float | None = None
    end: float | None = None
    source_type: str | None = Field(default=None, min_length=1, max_length=128)
    source_connection_id: str | None = Field(default=None, min_length=1, max_length=256)
    include_archived: bool = True

    @model_validator(mode="after")
    def check_bounds(self) -> HistoryScope:
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("History time bounds must increase")
        return self


class HistoryFindRequest(HistoryScope):
    cursor: str | None = Field(default=None, min_length=1, max_length=128)
    limit: int = Field(default=20, ge=1, le=100)


class DiscoveryRequest(HistoryScope):
    anchor_event_id: str | None = Field(default=None, min_length=1, max_length=512)
    limit: int = Field(default=20, ge=1, le=30)

    @model_validator(mode="after")
    def check_origin(self) -> DiscoveryRequest:
        if bool(self.query) == bool(self.anchor_event_id):
            raise ValueError("Supply a description or an original event")
        return self


class HistorySpeaker(BaseModel):
    role: Literal["owner", "other", "assistant", "unknown"]
    name: str | None


class HistoryEvent(BaseModel):
    speaker: HistorySpeaker | None = None
    event_id: str
    timestamp: float
    title: str
    compact_title: str | None = None
    summary: str
    source_type: str
    content: str
    match: Literal["title", "content", "time"]
    correction_status: Literal["later_corrected", "uncorrected", "unknown"]
    correction_event_id: str | None
    archived: bool


class DiscoveryCandidate(BaseModel):
    event: HistoryEvent
    can_reject: bool
    reasons: list[Literal[
        "terms", "semantic", "object", "entity", "episode", "nearby", "experience", "possible",
    ]] = Field(min_length=1)

    @model_validator(mode="after")
    def check_reasons(self) -> DiscoveryCandidate:
        signals = set(self.reasons)
        if len(signals) != len(self.reasons) or not signals - {"possible"}:
            raise ValueError("Discovery needs distinct reasons including at least one signal")
        return self


class DiscoveryPage(BaseModel):
    candidates: list[DiscoveryCandidate]
    coverage: Literal["complete", "partial"]
    vectors: Literal["available", "partial", "unavailable", "archive_partial"]


class HistoryExperience(BaseModel):
    experience_id: str
    focus_event_id: str | None
    title: str
    title_correction_status: Literal["later_corrected", "uncorrected", "unknown"]
    time_start: float
    time_end: float


class HistoryResults(BaseModel):
    experience_search: Literal["available", "unavailable"]
    events: list[HistoryEvent]
    experiences: list[HistoryExperience]
    next_cursor: str | None
    coverage: Literal["complete", "partial"]


class HistoryWindow(BaseModel):
    anchor: HistoryEvent
    before: list[HistoryEvent]
    after: list[HistoryEvent]
    before_cursor: str | None
    after_cursor: str | None
    coverage: Literal["complete", "partial"]


def _history(request: Request) -> PersonalHistory:
    # The gateway strips caller-supplied identity and replaces it after authentication.
    client_id = request.headers.get("x-magi-client-id", "").strip()
    if not client_id or "x-magi-collector-source" in request.headers:
        raise HTTPException(403, "An authenticated owner device is required")
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l1 is None:
        raise HTTPException(503, "Memory history is unavailable")
    return PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id=client_id)


@timeline_history_router.post("/discover", response_model=DiscoveryPage)
async def discover_history(request: Request, body: DiscoveryRequest) -> dict[str, Any]:
    try:
        return await discover(_history(request), **body.model_dump())
    except AnchorUnavailable as exc:
        raise HTTPException(404, "Event unavailable") from exc
    except HistoryChanged as exc:
        raise HTTPException(409, "History changed. Restart discovery.") from exc


@timeline_history_router.post("/find", response_model=HistoryResults)
async def find_history(request: Request, body: HistoryFindRequest) -> dict[str, Any]:
    try:
        return await _history(request).find(**body.model_dump())
    except HistoryChanged as exc:
        raise HTTPException(409, "History changed. Restart the search.") from exc


@timeline_history_router.get("/events/{event_id}/around", response_model=HistoryWindow)
async def history_around(
    request: Request, event_id: str,
    before_cursor: str | None = Query(default=None, min_length=1, max_length=128),
    after_cursor: str | None = Query(default=None, min_length=1, max_length=128),
    include_archived: bool = True, limit: int = Query(default=20, ge=1, le=100),
    source_type: str | None = Query(default=None, min_length=1, max_length=128),
    source_connection_id: str | None = Query(default=None, min_length=1, max_length=256),
) -> dict[str, Any]:
    if set(request.query_params) - {"before_cursor", "after_cursor", "include_archived", "limit", "source_type", "source_connection_id"}:
        raise HTTPException(422, "Unsupported history parameter")
    try:
        result = await _history(request).around(
            event_id, before_cursor=before_cursor, after_cursor=after_cursor,
            include_archived=include_archived, limit=limit, source_type=source_type, source_connection_id=source_connection_id,
        )
    except HistoryChanged as exc:
        raise HTTPException(409, "History changed. Reopen the event.") from exc
    if result is None:
        raise HTTPException(404, "Event unavailable")
    return result
