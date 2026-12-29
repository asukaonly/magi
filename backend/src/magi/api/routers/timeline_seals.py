"""Explicitly seal, open or restore an original on an authorized owner device."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ...memory.seal_store import SealStore
from .memory.operation_boundary import memory_operation_boundary
from .timeline_experiences import _result
from .timeline_history import _history


def _store(request: Request, response: Response) -> SealStore:
    response.headers["Cache-Control"] = "no-store"
    return SealStore(_history(request))


timeline_seal_router = APIRouter(dependencies=[Depends(memory_operation_boundary)])
Store = Annotated[SealStore, Depends(_store)]
Handle = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class Command(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class SealRequest(Command):
    event_id: str = Field(min_length=1, max_length=512)


class SealPageRequest(Command):
    before: Handle | None = None


class SealKey(Command):
    seal_id: Handle


class SealItem(SealKey):
    timestamp: float
    source: str


class OpenedSeal(SealItem):
    content: str
    correction_status: Literal["uncorrected", "later_corrected", "unknown"]


class Shelf(BaseModel):
    items: list[SealItem]
    next_cursor: Handle | None


@timeline_seal_router.post("/seals", response_model=SealKey)
async def seal(body: SealRequest, store: Store) -> dict[str, str]:
    return {"seal_id": await _result(store.seal(body.event_id))}


@timeline_seal_router.post("/seals/list", response_model=Shelf)
async def list_seals(body: SealPageRequest, store: Store) -> dict[str, Any]:
    return await _result(store.page(body.before))


@timeline_seal_router.post("/seals/open", response_model=OpenedSeal)
async def open_seal(body: SealKey, store: Store) -> dict[str, Any]:
    return await _result(store.review(body.seal_id))


@timeline_seal_router.post("/seals/release")
async def release(body: SealKey, store: Store) -> dict[str, bool]:
    await _result(store.release(body.seal_id))
    return {"ok": True}
