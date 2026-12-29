"""Owner-approved monthly reading through the authenticated timeline router."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...timeline.album.candidates import Month
from ...timeline.album.reading import Intent, Scope, read_album
from .timeline_experiences import _history, _result

timeline_album_router = APIRouter()


class AlbumRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    timezone: str = Field(min_length=1, max_length=100)
    intent: Intent = "read"
    include_chat: bool = False
    imports_only: bool = False
    photos: bool = False
    token: str | None = Field(None, min_length=32, max_length=100)

    @model_validator(mode="after")
    def valid_scope(self) -> AlbumRequest:
        if (self.intent in {"select", "compare"}) != bool(self.token):
            raise ValueError("Model selection requires an explicit preview")
        if self.imports_only and not self.include_chat:
            raise ValueError("Imported originals require a selection")
        try:
            self.scope()
        except (ValueError, OverflowError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Invalid calendar month or timezone") from exc
        return self

    def scope(self) -> Scope:
        month = Month.at(date.fromisoformat(self.month + "-01"), ZoneInfo(self.timezone))
        return Scope(month, self.include_chat, self.imports_only, self.photos)


class AlbumPhoto(BaseModel):
    event_id: str
    timestamp: float
    source: str
    connection_id: str
    asset_ref: str


class AlbumItem(BaseModel):
    event_id: str
    timestamp: float
    source: str
    text: str
    kind: Literal["saved", "note", "words", "experience", "activity"]
    experience_id: str | None
    photo: AlbumPhoto | None


class AlbumOffer(BaseModel):
    token: str
    recipient: str
    local: bool
    count: int


class AlbumView(BaseModel):
    start: float
    end: float
    partial: bool
    items: list[AlbumItem]
    comparison: list[AlbumItem] | None
    offer: AlbumOffer | None


@timeline_album_router.post("/album", response_model=AlbumView)
async def album(request: Request, response: Response, body: AlbumRequest) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await _result(
        read_album(_history(request), scope=body.scope(), intent=body.intent, token=body.token)
    )
