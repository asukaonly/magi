"""Compact, governed memory read models shared by native product clients."""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException, Query, Request
from pydantic import Field

from ....core.client_models import ClientModel
from ....identity import CANONICAL_LOCAL_USER
from ....memory.l2.experiences.authority import experience_cards
from ....memory.personal_history import PersonalHistory
from . import dependencies
from .device_access import owner_device
from .helpers import canonical_self_id
from .portrait_self_routes import _get_self_portrait
from .router import memory_router
from .schemas import RetrievalRequest
from .search_routes import search_memory
from .stories_routes import _list_story_feed


class MemoryLibraryItem(ClientModel):
    id: str
    kind: Literal["fact", "event", "story", "experience"]
    text: str
    title: str = ""
    source: str = ""
    timestamp: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    assertion_id: str | None = None
    correction_value: str | None = None
    correction_options: list[str] | None = None
    updated_at: float | None = None
    needs_review: bool = False
    can_delete: bool = False
    version: str | None = None
    attribution: Literal["user", "record"] | None = None
    has_more_evidence: bool = False
    correction_status: Literal["uncorrected", "later_corrected", "unknown"] | None = None


class MemoryLibraryPage(ClientModel):
    items: list[MemoryLibraryItem]
    total: int
    limit: int
    offset: int
    stale: bool = False


def _event(row: dict) -> MemoryLibraryItem:
    identity = str(row["event_id"])
    source = str(row.get("source") or "")
    return MemoryLibraryItem(
        id=identity, kind="event", text=str(row.get("content") or ""),
        source=source, timestamp=row.get("timestamp"), evidence_ids=[identity],
        can_delete=source != "manual_entry", correction_status=row.get("correction_status"),
    )


def _fact(row: dict, *, review: bool = False) -> MemoryLibraryItem:
    return MemoryLibraryItem(
        id=str(row.get("id") or row["assertion_id"]), kind="fact",
        text=str(row.get("text") or row.get("display_text") or ""),
        source=str(row.get("source") or ""), timestamp=row.get("updated_at"),
        evidence_ids=[str(value) for value in row.get("basis_refs", [])],
        assertion_id=row.get("assertion_id"), correction_value=row.get("correction_value"),
        correction_options=row.get("correction_value_options"),
        updated_at=row.get("updated_at"), needs_review=review,
    )


@memory_router.get("/library", response_model=MemoryLibraryPage)
async def memory_library(
    request: Request,
    view: Literal["about", "events", "stories"] = "about",
    query: str = Query(default="", max_length=500),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> MemoryLibraryPage:
    """Reuse governed domain reads; never export database or embedding payloads."""
    memory = dependencies._resolve_unified_memory()
    if memory is None:
        raise HTTPException(503, "Memory is unavailable")
    history = PersonalHistory(
        memory, user_id=CANONICAL_LOCAL_USER, client_id=owner_device(request),
    )
    if query.strip():
        result = await search_memory(RetrievalRequest(query=query.strip(), limit=100), request)
        event_ids = [row["event_id"] for row in result.get("l1_events", []) if row.get("event_id")]
        originals = await history.originals(event_ids) if event_ids else []
        items = [_event(row) for row in originals]
        items.extend(_fact(row) for row in result.get("l2_assertions", []) if row.get("display_text"))
        cards = await experience_cards(
            history, query=query.strip(), event_ids=[event["event_id"] for event in originals],
            experience_ids=[row["experience_id"] for row in result.get("l2_experiences", []) if row.get("experience_id")],
        )
        for card in cards:
            refs = card["source_event_ids"]
            items.append(MemoryLibraryItem(
                id=card["experience_id"], kind="experience", title=card["title"], text=card["text"],
                timestamp=card["time_start"], version=card["version"], attribution=card["attribution"],
                evidence_ids=refs[:3], has_more_evidence=len(refs) > 3,
            ))
        unique = {(item.kind, item.id): item for item in items}
        items = list(unique.values())
        return MemoryLibraryPage(items=items[offset:offset + limit], total=len(items), limit=limit, offset=offset)
    if view == "about":
        portrait = await _get_self_portrait(canonical_self_id(memory))
        content = portrait["self_view"]
        items = [_fact(row) for group in content["world"]["groups"] for row in group["items"]]
        items.extend(_fact(row) for row in content["recent"]["items"])
        items.extend(_fact(row, review=True) for row in content["review"]["items"])
        if history.client_id != "local-owner":
            visible = await history.derivatives([{"item": item, "source_event_ids": item.evidence_ids} for item in items])
            items = [entry["item"] for entry in visible]
        return MemoryLibraryPage(items=items[offset:offset + limit], total=len(items), limit=limit,
                                 offset=offset, stale=portrait["is_stale"])
    if view == "stories":
        page = await _list_story_feed(limit=limit, offset=offset, surface="all", group=None, history=history)
        items = [MemoryLibraryItem(id=row["summary_id"], kind="story", title=row["title"],
                    text=row["content"], timestamp=row.get("display_timestamp"),
                    needs_review=row.get("review_state") == "pending_confirmation") for row in page["items"]]
        return MemoryLibraryPage(items=items, total=page["total"], limit=limit, offset=offset)
    if memory.l1 is None:
        raise HTTPException(503, "Memory events are unavailable")
    # Native browsing uses an offset. Advance across visible rows only so a hidden
    # page cannot disclose its size or cause the client to keep requesting it.
    consumed = 0
    cursor = None
    while True:
        size = min(100, offset - consumed) if consumed < offset else limit
        rows, cursor, partial = await history.page(limit=size, cursor=cursor)
        if partial:
            raise HTTPException(503, "Memory events are unavailable")
        if consumed >= offset:
            return MemoryLibraryPage(
                items=[_event(row) for row in rows], total=consumed + len(rows) + int(cursor is not None),
                limit=limit, offset=offset,
            )
        consumed += len(rows)
        if not cursor:
            return MemoryLibraryPage(items=[], total=consumed, limit=limit, offset=offset)


@memory_router.get("/library/evidence/{event_id}", response_model=MemoryLibraryItem)
async def memory_library_evidence(request: Request, event_id: str) -> MemoryLibraryItem:
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l1 is None:
        raise HTTPException(503, "Memory events are unavailable")
    history = PersonalHistory(
        memory, user_id=CANONICAL_LOCAL_USER, client_id=owner_device(request),
    )
    rows = await history.originals([event_id])
    if not rows:
        raise HTTPException(404, "Memory evidence is unavailable")
    return _event(rows[0])
