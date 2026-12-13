"""Timeline's owner-scoped experience endpoints."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ...core.client_models import ClientModel
from ...memory.l2.experiences.curation_reader import ExperienceReader
from ...memory.l3.curated_reviews import ReviewStore
from ...memory.personal_history import HistoryChanged, PersonalHistory
from ..services.memory_application import memory_application_result
from .memory.operation_boundary import memory_operation_boundary
from .timeline_history import _history as _personal_history

timeline_experience_router = APIRouter(dependencies=[Depends(memory_operation_boundary)])
_T = TypeVar("_T")


def _history(request: Request) -> PersonalHistory:
    """Authenticate before disclosing whether experience storage is available."""
    history = _personal_history(request)
    if history.memory.l2 is None:
        raise HTTPException(503, "Experience storage is unavailable")
    return history


async def _result(operation: Awaitable[_T]) -> _T:
    try:
        return await memory_application_result(operation)
    except HistoryChanged as exc:
        raise HTTPException(409, "History changed. Reopen this selection.") from exc


class ExperienceEvidence(ClientModel):
    event_id: str
    timestamp: float
    source: str
    content_preview: str
    compact_title: str | None = None
    correction_status: str


class ExperienceEvidencePage(ClientModel):
    items: list[ExperienceEvidence]
    next_cursor: str | None
    previous_cursor: str | None
    version: str


@timeline_experience_router.get("/experiences")
async def experiences(
    request: Request,
    status: Literal["active", "hidden"] = "active",
    progress: Literal["ongoing", "completed"] | None = None,
    limit: int = Query(30, ge=1, le=100),
    cursor: str | None = Query(None, max_length=128),
) -> dict[str, Any]:
    return await _result(
        ExperienceReader(_history(request)).collection(
            drafts=False, status=status, progress=progress, limit=limit, cursor=cursor
        )
    )


@timeline_experience_router.get("/experiences/{experience_id}")
async def experience(
    request: Request,
    experience_id: str,
    include_hidden: bool = False,
    focus_event_id: str | None = Query(None, min_length=1, max_length=512),
) -> dict[str, Any]:
    history = _history(request)
    reader = ExperienceReader(history)
    item = await _result(
        reader.detail(experience_id, hidden=include_hidden, focus_event_id=focus_event_id)
    )
    review = await _result(
        ReviewStore(reader.store.path, reader.store.owner).preview(history, experience_id)
    )
    return {**item, **review}


@timeline_experience_router.get(
    "/experiences/{experience_id}/evidence", response_model=ExperienceEvidencePage
)
async def experience_evidence(
    request: Request,
    experience_id: str,
    include_hidden: bool = False,
    chapter_id: str | None = Query(None, min_length=1, max_length=512),
    unassigned: bool = False,
    focus_event_id: str | None = Query(None, min_length=1, max_length=512),
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, max_length=128),
) -> dict[str, Any]:
    if unassigned and chapter_id is not None:
        raise HTTPException(422, "Choose a chapter or unassigned records")
    if cursor is not None and focus_event_id is not None:
        raise HTTPException(422, "Choose a cursor or a focus record")
    return await _result(
        ExperienceReader(_history(request)).members(
            experience_id,
            hidden=include_hidden,
            limit=limit,
            cursor=cursor,
            chapter_id=chapter_id,
            unassigned=unassigned,
            focus_event_id=focus_event_id,
        )
    )


@timeline_experience_router.get("/drafts")
async def drafts(
    request: Request,
    limit: int = Query(30, ge=1, le=100),
    cursor: str | None = Query(None, max_length=128),
) -> dict[str, Any]:
    return await _result(
        ExperienceReader(_history(request)).collection(drafts=True, limit=limit, cursor=cursor)
    )


@timeline_experience_router.get("/drafts/{draft_id}")
async def draft(request: Request, draft_id: str) -> dict[str, Any]:
    return await _result(ExperienceReader(_history(request)).draft(draft_id))
