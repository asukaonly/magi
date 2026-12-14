"""Strict user commands for Timeline. Identity and asset references are server owned."""

from __future__ import annotations

import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from ...memory.l2.experiences.curation import require_version
from ...timeline.experiences import suggestions as organizer
from ...timeline.experiences.application import Curation
from ...timeline.period_moments import add_comparison
from .memory.asset_uploads import read_uploaded_image
from .memory.operation_boundary import memory_operation_boundary
from .timeline_experiences import _history, _result

timeline_curation_router = APIRouter(dependencies=[Depends(memory_operation_boundary)])
Id = Annotated[str, Field(min_length=1, max_length=512)]
Selection = Annotated[list[Id], Field(min_length=1, max_length=organizer.MAX_SELECTION)]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Start(Command):
    idempotency_key: Id
    event_ids: Selection | None = None
    query_text: str | None = Field(None, max_length=256)
    time_start: float | None = None
    time_end: float | None = None
    target_experience_id: Id | None = None
    suggestion_id: Id | None = None
    input_fingerprint: Id | None = None
    include_related: bool = False


class Discard(Command):
    expected_revision: float | None = None


class Confirm(Discard):
    idempotency_key: Id


class Edit(Confirm):
    manual: bool = False
    event_ids: Selection | None = None
    title: str = Field(default="", max_length=200)
    user_note: str = Field(default="", max_length=10000)
    target_experience_id: Id | None = None
    clear_cover: bool = False


class Annotation(Command):
    expected_revision: str | None = None
    user_label: str | None = Field(None, max_length=200)
    user_note: str | None = Field(None, max_length=10000)
    user_pinned: bool = False
    clear_cover: bool = False


class Chapter(Command):
    chapter_id: Id
    title: str = Field(min_length=1, max_length=200)
    event_ids: Selection
    summary: str = Field(default="", max_length=2000)


class Versioned(Command):
    idempotency_key: Id
    expected_structure_revision: int | None = None
    expected_decision_revision: int | None = None


class Apply(Versioned):
    experience_id: Id
    action: Literal[
        "add", "remove", "restore", "chapters", "complete", "reopen", "hide", "unhide", "delete"
    ]
    event_ids: Selection | None = None
    chapters: list[Chapter] | None = Field(None, max_length=500)
    confirmed: bool = False


def _edits(body: Edit | Annotation) -> dict[str, Any]:
    edits = body.model_dump(exclude_unset=True, exclude={"idempotency_key", "expected_revision"})
    if "event_ids" in edits and edits["event_ids"] is None:
        raise HTTPException(422, "Missing selection")
    if edits.pop("clear_cover", False):
        edits["user_cover_asset_ref"] = None
    return edits


@timeline_curation_router.post("/drafts")
async def start(request: Request, body: Start) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).start(
            body.idempotency_key, body.model_dump(exclude={"idempotency_key"}, exclude_none=True)
        )
    )


@timeline_curation_router.patch("/drafts/{draft_id}")
async def edit(request: Request, draft_id: str, body: Edit) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).edit(
            draft_id, body.expected_revision, _edits(body), body.idempotency_key
        )
    )


@timeline_curation_router.post("/drafts/{draft_id}/commit")
async def confirm(request: Request, draft_id: str, body: Confirm) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).confirm(draft_id, body.expected_revision, body.idempotency_key)
    )


@timeline_curation_router.delete("/drafts/{draft_id}")
async def discard(request: Request, draft_id: str, body: Discard) -> dict[str, Any]:
    return await _result(Curation(_history(request)).discard(draft_id, body.expected_revision))


@timeline_curation_router.patch("/experiences/{experience_id}")
async def annotate(request: Request, experience_id: str, body: Annotation) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).annotate(experience_id, body.expected_revision, _edits(body))
    )


@timeline_curation_router.post("/experiences/apply")
async def apply(request: Request, body: Apply) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).apply(
            body.experience_id,
            body.idempotency_key,
            body.model_dump(exclude={"idempotency_key", "experience_id"}, exclude_none=True),
        )
    )


async def _cover(
    workflow: Curation,
    file: UploadFile,
    expected: str | float | None,
    current: str | float,
    save: Callable[[dict[str, str]], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    require_version(expected, current)
    data, content_type = await read_uploaded_image(file)
    references = workflow.history.memory.asset_references
    async with references.cover_upload(data, content_type=content_type) as ref:
        return await save({"user_cover_asset_ref": ref})


@timeline_curation_router.post("/drafts/{draft_id}/cover")
async def draft_cover(
    request: Request, draft_id: str, file: UploadFile, expected_revision: float | None = Form(None)
) -> dict[str, Any]:
    workflow = Curation(_history(request))
    current = await _result(workflow.reader.draft(draft_id))
    return await _result(
        _cover(
            workflow,
            file,
            expected_revision,
            current["revision"],
            lambda cover: workflow.edit(draft_id, expected_revision, cover),
        )
    )


@timeline_curation_router.post("/experiences/{experience_id}/cover")
async def experience_cover(
    request: Request,
    experience_id: str,
    file: UploadFile,
    expected_revision: str | None = Form(None),
) -> dict[str, Any]:
    workflow = Curation(_history(request))
    current = await _result(workflow.reader.detail(experience_id))
    return await _result(
        _cover(
            workflow,
            file,
            expected_revision,
            current["annotation_revision"],
            lambda cover: workflow.annotate(experience_id, expected_revision, cover),
        )
    )


class Feedback(Command):
    event_ids: Selection
    action: Literal["dismiss", "less", "unrelated", "undo"]
    feedback_kind: Literal["less", "dismiss", "unrelated"] | None = None


class OrganizationEdit(Command):
    enabled: bool | None = None
    model_enabled: bool | None = None
    refresh: bool = False


@timeline_curation_router.get("/suggestions")
async def suggestions(
    request: Request,
    limit: int = Query(3, ge=1, le=3),
    start: float | None = None,
    end: float | None = None,
    dismissed: bool = False,
    timezone: str | None = None,
    target_experience_id: str | None = Query(None, min_length=1, max_length=512),
    cursor: str | None = Query(None, min_length=1, max_length=128),
) -> dict[str, Any]:
    if start is not None and end is not None and start >= end:
        raise HTTPException(422, "Invalid time range")
    history = _history(request)
    if dismissed:
        if target_experience_id:
            raise HTTPException(422, "Feedback is not scoped to an experience")
        return await _result(organizer.feedback_page(history, limit, cursor))
    if cursor is not None:
        raise HTTPException(422, "Only feedback history supports pagination")
    try:
        zone = ZoneInfo(timezone) if timezone else None
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "Invalid timeline timezone") from exc
    items = await _result(
        organizer.suggestions(history, limit=limit, start=start, end=end, target=target_experience_id)
    )
    if zone and start is not None and end is not None and items:
        await _result(add_comparison(history, items, start=start, end=min(end, time.time()), zone=zone))
    return {"items": items, "next_cursor": None}


@timeline_curation_router.post("/revisit-feedback")
async def revisit_feedback(request: Request, body: Feedback) -> dict[str, Any]:
    return await _result(
        organizer.feedback(_history(request), body.action, body.event_ids, body.feedback_kind)
    )


@timeline_curation_router.get("/organization")
async def organization(request: Request) -> dict[str, Any]:
    return await _result(organizer.organization(_history(request)))


@timeline_curation_router.post("/organization")
async def configure(request: Request, body: OrganizationEdit) -> dict[str, Any]:
    history = _history(request)
    if history.client_id != "local-owner":
        raise HTTPException(403, "Only the local owner can configure organization")
    return await _result(organizer.organization(history, body.model_dump(exclude_none=True)))


class Review(Versioned):
    action: Literal["request", "accept", "reject"]
    preview_id: Id | None = None


@timeline_curation_router.post("/experiences/{experience_id}/review")
async def review(request: Request, experience_id: str, body: Review) -> dict[str, Any]:
    return await _result(
        Curation(_history(request)).review(
            experience_id,
            body.idempotency_key,
            body.model_dump(exclude={"idempotency_key"}, exclude_none=True),
        )
    )
