"""Read and manage links between today's notes and historical originals."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ...timeline.album.reflections import reflect, related_notes, unlink_reflection
from .memory.manual_entries_routes import _resolve_service
from .memory.operation_boundary import memory_operation_boundary
from .timeline_experiences import _result
from .timeline_history import _history


timeline_reflection_router = APIRouter(dependencies=[Depends(memory_operation_boundary)])


class ReflectionAnchor(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    event_id: str = Field(min_length=1, max_length=512)


class ReflectionLink(ReflectionAnchor):
    entry_id: str = Field(min_length=4, max_length=131, pattern=r"^me-[A-Za-z0-9][A-Za-z0-9-]*$")


class WriteReflection(ReflectionLink):
    text: str = Field(min_length=1, max_length=1000)


class ReflectionReceipt(BaseModel):
    entry_id: str
    event_at: float
    memory_status: Literal["ready", "pending"]


class LinkedNote(BaseModel):
    entry_id: str
    original_id: str
    original_at: float
    note_id: str
    note_at: float
    comment: str | None


class LinkedNotes(BaseModel):
    partial: bool
    items: list[LinkedNote]


@timeline_reflection_router.post("/reflections", response_model=ReflectionReceipt)
async def write(request: Request, response: Response, body: WriteReflection) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await _result(
        reflect(
            _history(request),
            _resolve_service(),
            original_id=body.event_id,
            entry_id=body.entry_id,
            text=body.text,
        )
    )


@timeline_reflection_router.post("/reflections/read", response_model=LinkedNotes)
async def read(request: Request, response: Response, body: ReflectionAnchor) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await _result(related_notes(_history(request), body.event_id))


@timeline_reflection_router.post("/reflections/unlink")
async def unlink(request: Request, response: Response, body: ReflectionLink) -> dict[str, bool]:
    history = _history(request)
    response.headers["Cache-Control"] = "no-store"
    await _result(unlink_reflection(history, body.entry_id, body.event_id))
    return {"ok": True}
