"""Owner-approved monthly reading through the authenticated timeline router."""

from __future__ import annotations

from datetime import date
import time
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...memory.period_originals import ReviewPeriod
from ...timeline.album.coverage import check_coverage
from ...timeline.album.editions import EditionIntent, edition_action
from ...timeline.album.imports import import_months
from ...timeline.album.material import Family, Kind, MaterialScope
from ...timeline.album.observations import Section
from ...timeline.album.keeps import chat_keep
from ...timeline.album.reading import Intent, Scope, read_album
from ...timeline.album.review import Intent as ReviewIntent, cancel, review
from ...timeline.album.review_editor import Block
from ..data_epoch import check_expected_data_epoch
from .memory.operation_boundary import memory_operation_boundary
from .timeline_experiences import _history, _result

timeline_album_router = APIRouter()


class ChatReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    session_id: str = Field(min_length=1, max_length=512)
    message_id: str = Field(min_length=1, max_length=512)


class ChatKeep(ChatReference):
    keep: bool


class ChatKeepStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kept: bool


@timeline_album_router.post(
    "/keeps/read",
    response_model=ChatKeepStatus,
    dependencies=[Depends(check_expected_data_epoch), Depends(memory_operation_boundary)],
)
async def keep_status(request: Request, response: Response, body: ChatReference) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "kept": await _result(
            chat_keep(
                _history(request),
                session_id=body.session_id,
                message_id=body.message_id,
                keep=None,
            )
        )
    }


@timeline_album_router.post(
    "/keeps",
    response_model=ChatKeepStatus,
    dependencies=[Depends(check_expected_data_epoch), Depends(memory_operation_boundary)],
)
async def keep_message(request: Request, response: Response, body: ChatKeep) -> dict[str, bool]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "kept": await _result(
            chat_keep(
                _history(request),
                session_id=body.session_id,
                message_id=body.message_id,
                keep=body.keep,
            )
        )
    }


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    job_id: str = Field(min_length=1, max_length=256)
    timezone: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_timezone(self) -> ImportRequest:
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Invalid timezone") from exc
        return self


class ImportMonths(BaseModel):
    months: list[str]
    partial: bool


@timeline_album_router.post(
    "/album/imports", response_model=ImportMonths, dependencies=[Depends(memory_operation_boundary)]
)
async def imports(request: Request, response: Response, body: ImportRequest) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    return await _result(import_months(_history(request), body.job_id, ZoneInfo(body.timezone)))


class PhotoAccount(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source: str = Field(min_length=1, max_length=256)
    connection_id: str = Field(min_length=1, max_length=512)


class AlbumWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    month: str | None = Field(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    recent_through: str | None = Field(None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    timezone: str = Field(min_length=1, max_length=100)

    def interval(self) -> ReviewPeriod:
        zone = ZoneInfo(self.timezone)
        if self.recent_through:
            return ReviewPeriod.recent(date.fromisoformat(self.recent_through), zone)
        return ReviewPeriod.month(date.fromisoformat(f"{self.month}-01"), zone)

    @model_validator(mode="after")
    def valid_calendar(self) -> AlbumWindow:
        if bool(self.month) == bool(self.recent_through):
            raise ValueError("Choose a calendar month or the current rolling window")
        try:
            if not self.interval().current(time.time()):
                raise ValueError("The local day has changed")
        except (ValueError, OverflowError, OSError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Invalid review interval or timezone") from exc
        return self


class AlbumSettings(AlbumWindow):
    include_chat: bool = False
    include_web: bool = False
    compare_history: bool = False
    photos: list[PhotoAccount] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def valid_history(self) -> AlbumSettings:
        if self.recent_through and self.compare_history:
            raise ValueError("Baseline comparison requires a calendar month")
        return self

    def scope(self, import_job_id: str | None = None) -> Scope:
        return Scope(
            self.interval(),
            self.include_chat,
            import_job_id,
            tuple(sorted({(row.source, row.connection_id) for row in self.photos})),
            self.include_web,
            self.compare_history,
        )


ReviewToken = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]


class ReviewRequest(AlbumWindow):
    intent: ReviewIntent
    read: list[Family] = Field(min_length=1, max_length=5)
    share: list[Family] = Field(default_factory=list, max_length=4)
    token: ReviewToken | None = None

    @model_validator(mode="after")
    def permissions(self) -> ReviewRequest:
        if (self.intent in {"open", "select", "resume"}) != bool(self.token):
            raise ValueError("Invalid review handle")
        if self.intent == "open" and (self.recent_through or self.interval().end > time.time()):
            raise ValueError("Choose a completed calendar month")
        if self.intent not in {"open", "resume"} and (self.intent != "read") != bool(self.share):
            raise ValueError("The model requires explicit source grants")
        if len(set(self.read)) != len(self.read) or len(set(self.share)) != len(self.share):
            raise ValueError("Repeated source")
        self.scope()
        return self

    def scope(self) -> MaterialScope:
        return MaterialScope(self.interval(), frozenset(self.read), frozenset(self.share))


class ReviewCancel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    token: ReviewToken


class ReviewCoverage(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    family: Family
    readable: int = Field(ge=0)
    shareable: int = Field(ge=0)
    missing_metadata: int = Field(ge=0)
    partial: bool


class ReviewOriginal(BaseModel):
    event_id: str
    timestamp: float
    source: str
    kind: Kind
    text: str
    detail: str
    origin: str
    album: str


class ReviewOffer(BaseModel):
    token: ReviewToken
    recipient: str
    local: bool
    count: int = Field(gt=0)
    estimated_tokens: int = Field(gt=0)


class ReviewView(BaseModel):
    start: float
    end: float
    coverage: list[ReviewCoverage]
    passages: list[Annotated[list[ReviewOriginal], Field(min_length=1, max_length=5)]] = Field(
        max_length=10
    )
    offer: ReviewOffer | None
    blocked: Block | None
    receipt: ReviewToken | None


class EditionRequest(AlbumWindow):
    intent: EditionIntent
    receipt: ReviewToken | None = None
    previous: ReviewToken | None = None

    @model_validator(mode="after")
    def valid_edition(self) -> EditionRequest:
        if self.recent_through or self.interval().end > time.time():
            raise ValueError("Choose a completed calendar month")
        if (self.intent == "save") != bool(self.receipt):
            raise ValueError("Saving requires a current result")
        if self.intent == "remove" and not self.previous:
            raise ValueError("Removing requires an edition")
        if self.intent == "status" and self.previous:
            raise ValueError("Unexpected edition")
        return self


class EditionDescription(BaseModel):
    version: ReviewToken
    read: list[Family]
    share: list[Family]


class EditionView(BaseModel):
    edition: EditionDescription | None


@timeline_album_router.post(
    "/album/edition", response_model=EditionView, dependencies=[Depends(check_expected_data_epoch)]
)
async def month_edition(
    request: Request, response: Response, body: EditionRequest
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return {
        "edition": await _result(
            edition_action(
                _history(request),
                body.interval(),
                body.intent,
                token=body.receipt,
                previous=body.previous,
            )
        )
    }


@timeline_album_router.post(
    "/album/review", response_model=ReviewView, dependencies=[Depends(check_expected_data_epoch)]
)
async def review_originals(
    request: Request, response: Response, body: ReviewRequest
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return await _result(review(_history(request), body.scope(), body.intent, body.token))


@timeline_album_router.post("/album/review/cancel", status_code=204)
async def cancel_review(request: Request, body: ReviewCancel) -> Response:
    cancel(_history(request), body.token)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


class AlbumRequest(AlbumSettings):
    intent: Intent = "read"
    import_job_id: str | None = Field(None, min_length=1, max_length=256)
    token: str | None = Field(None, min_length=32, max_length=100)

    @model_validator(mode="after")
    def valid_scope(self) -> AlbumRequest:
        if (self.intent in {"select", "compare"}) != bool(self.token):
            raise ValueError("Model selection requires an explicit preview")
        if self.import_job_id and (
            not self.include_chat
            or self.photos
            or self.include_web
            or self.compare_history
            or self.recent_through
        ):
            raise ValueError("Imported originals require a selection")
        return self


class CoverageRequest(AlbumSettings):
    intent: Literal["check"]
    references: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1, max_length=12
    )

    @model_validator(mode="after")
    def distinct(self) -> CoverageRequest:
        if len(set(self.references)) != len(self.references) or any(
            not key.strip() for key in self.references
        ):
            raise ValueError("Choose distinct originals")
        return self


class CoverageCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    references: int
    unavailable: int
    excluded: int
    missed: int
    preview: int
    candidates: int
    selected: int
    permitted: int
    shortlisted: int
    partial: bool


class AlbumPhoto(BaseModel):
    event_id: str
    timestamp: float
    source: str
    connection_id: str
    asset_ref: str


class AlbumPoint(BaseModel):
    event_id: str
    timestamp: float
    label: str = Field(max_length=100)
    section: Section | None


class AlbumLink(BaseModel):
    relation: Literal["return", "change", "span"]
    first: AlbumPoint
    last: AlbumPoint


class AlbumCue(BaseModel):
    kind: Literal["music", "genre", "project", "reading"]
    count: int = Field(ge=2)
    days: int = Field(ge=1, le=31)
    distinct: int = Field(ge=1)
    baseline: Literal["higher", "familiar"] | None
    link: AlbumLink


class AlbumItem(BaseModel):
    event_id: str
    timestamp: float
    source: str
    text: str
    kind: Literal["saved", "note", "words", "experience", "activity"]
    experience_id: str | None
    photo: AlbumPhoto | None
    cue: AlbumCue | None


class AlbumOffer(BaseModel):
    token: str
    recipient: str
    local: bool
    count: int
    rounds: Literal[1, 2]


class AlbumView(BaseModel):
    photo_accounts: list[PhotoAccount]
    start: float
    end: float
    partial: bool
    items: list[AlbumItem]
    comparison: list[AlbumItem] | None
    offer: AlbumOffer | None


@timeline_album_router.post("/album", response_model=AlbumView | CoverageCounts)
async def album(
    request: Request, response: Response, body: AlbumRequest | CoverageRequest
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if isinstance(body, CoverageRequest):
        return await _result(check_coverage(_history(request), body.scope(), set(body.references)))
    return await _result(
        read_album(
            _history(request),
            scope=body.scope(body.import_job_id),
            intent=body.intent,
            token=body.token,
        )
    )
