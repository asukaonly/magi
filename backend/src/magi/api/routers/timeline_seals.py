"""Explicitly seal, open or restore an original on an authorized owner device."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...memory.seal_store import SealStore
from ..data_epoch import check_expected_data_epoch
from .memory.operation_boundary import memory_operation_boundary
from .timeline_album import ChatReference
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


class SealSelection(Command):
    event_ids: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=2, max_length=50
    )

    @field_validator("event_ids")
    @classmethod
    def distinct(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("Select distinct originals")
        return ids


class SelectionReceipt(Command):
    selected: int = Field(ge=2, le=50)
    sealed: int = Field(ge=1, le=50)


class SealPageRequest(Command):
    before: Handle | None = None


class SealKey(Command):
    seal_id: Handle


class ChatSealStatus(Command):
    seal_id: Handle | None


class ChatSeal(ChatReference):
    seal: bool
    seal_id: Handle | None

    @model_validator(mode="after")
    def match_intent(self) -> "ChatSeal":
        if self.seal == (self.seal_id is not None):
            raise ValueError("Only restoration requires the current seal handle")
        return self


class SealItem(SealKey):
    timestamp: float
    source: str


class OpenedSeal(SealItem):
    content: str
    correction_status: Literal["uncorrected", "later_corrected", "unknown"]


class Shelf(BaseModel):
    items: list[SealItem]
    next_cursor: Handle | None


@timeline_seal_router.post("/seals", response_model=SealKey | SelectionReceipt)
async def seal(body: SealRequest | SealSelection, store: Store) -> dict[str, Any]:
    if isinstance(body, SealSelection):
        handles = await _result(store.seal_selection(body.event_ids))
        return {"selected": len(body.event_ids), "sealed": len(handles)}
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


@timeline_seal_router.post(
    "/seals/chat/read",
    response_model=ChatSealStatus,
    dependencies=[Depends(check_expected_data_epoch)],
)
async def chat_seal_status(body: ChatReference, store: Store) -> dict[str, str | None]:
    handle = await _result(store.chat_seal(body.session_id, body.message_id, seal=None))
    return {"seal_id": handle}


@timeline_seal_router.post(
    "/seals/chat", response_model=ChatSealStatus, dependencies=[Depends(check_expected_data_epoch)]
)
async def chat_seal(body: ChatSeal, store: Store) -> dict[str, str | None]:
    handle = await _result(
        store.chat_seal(body.session_id, body.message_id, seal=body.seal, handle=body.seal_id)
    )
    return {"seal_id": handle}
