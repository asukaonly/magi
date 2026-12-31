"""Owner-authorized historical originals, separate from model-bound recall."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
import json
import math
import secrets
import time
from typing import Any, Literal

from magi_plugin_sdk.storage_models.source_facets import SOURCE_LABEL_FACETS

from ..core.persistence_errors import PersistenceUnavailableError
from ..core.sqlite import sqlite_connection_async
from ..events.source_activity_snapshot import activity_snapshot_from_metadata
from ..events.source_titles import compact_source_title
from ..media.source_presentation import source_facts
from .archives.models import ArchivedL1Evidence
from .archives.ports import ArchiveGovernanceUnavailable
from .archives.progress import fingerprint
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .history_governance import governance_revision, governed_history
from .statements import private_statement
from .use_context import current_use, private_original
from .hybrid_retrieval.retained_scope import RetainedSourceScope, current_retained_scope
from .privacy_filter import requires_local_device
from .l1.ports import EventHistoryQuery

Event = dict[str, Any]
Key = tuple[float, str]
Direction = Literal["before", "after"]


class HistoryChanged(ValueError):
    """A continuation no longer belongs to this owner, query or governance state."""


@dataclass(frozen=True)
class _Position:
    binding: bytes
    watermark: int
    key: Key
    expires: float


# Tokens carry no search terms or event identities into HTTP logs.
_positions: OrderedDict[str, _Position] = OrderedDict()


def _position(binding: bytes, watermark: int, key: Key) -> str:
    token = secrets.token_urlsafe(32)
    _positions[token] = _Position(binding, watermark, key, time.monotonic() + 600)
    while len(_positions) > 1024:
        _positions.popitem(last=False)
    return token


def _key(event: Event) -> Key:
    return float(event["timestamp"]), str(event["event_id"])


def _title(event: Event) -> str:
    # Manual notes carry a localized source label in the snapshot title.
    # Their actual text is the only searchable and distinguishing description.
    if event.get("source") == "manual_entry" and event["content"].strip():
        return ""
    metadata = event.get("metadata_json") or {}
    title = activity_snapshot_from_metadata(metadata).get("title") or metadata.get("title")
    return title if isinstance(title, str) else ""


def _matches(event: Event, query: EventHistoryQuery) -> bool:
    key = _key(event)
    if query.seek and (key >= query.seek if query.direction == "before" else key <= query.seek):
        return False
    metadata = event.get("metadata_json") or {}
    return (
        (query.start is None or key[0] >= query.start) and (query.end is None or key[0] < query.end)
        and (query.source_type is None or event["source"] == query.source_type)
        and (query.source_connection_id is None or metadata.get("source_connection_id") == query.source_connection_id)
        and (bool(query.source_label_facets) or _matches_text(event, query.text))
    )


def _matches_text(event: Event, query: str) -> bool:
    text = query.casefold()
    return not text or text in _title(event).casefold() or text in event["content"].casefold()


def _matches_source_record(event: Event, query: str) -> bool:
    """Only match extra fields that are still visible on the governed record."""
    if _matches_text(event, query):
        return True
    facts = source_facts(event)
    if not facts:
        return False
    text = query.casefold()
    return any(value and text in value.casefold() for value in (
        facts.title, facts.artist, facts.album, facts.location, facts.domain,
    ))


def history_event(event: Event, query: str = "") -> Event:
    """Project only readable original fields. Omit raw payloads, URLs and provider metadata."""
    title = _title(event)
    content = event["content"]
    snapshot = activity_snapshot_from_metadata(event.get("metadata_json"))
    summary = snapshot.get("summary")
    if not title and event["source"] == "manual_entry":
        preview = " ".join(content.strip()[:400].split())[:100]
    else:
        preview = title or content[:100]
    compact = compact_source_title(preview, event["source"])
    speaker = None
    if event["source"] == "history_import":
        statement = private_statement(event, owner_id=event.get("user_id") or "")
        if statement:
            speaker = {"role": statement.author_role, "name": statement.label}
    return {
        **({"speaker": speaker} if speaker else {}),
        **({"compact_title": compact} if compact and compact != preview else {}),
        "event_id": event["event_id"], "timestamp": event["timestamp"], "source_type": event["source"],
        "title": preview, "summary": summary if isinstance(summary, str) and summary else content[:400],
        "content": content, "archived": bool(event.get("archived")),
        "match": "time" if not query else "title" if query.casefold() in title.casefold() else "content",
        "correction_status": event["correction_status"], "correction_event_id": event.get("correction_event_id"),
    }


class PersonalHistory:
    """Read from the configured L1 owner plus explicitly requested archives."""

    def __init__(self, memory: Any, *, user_id: str, client_id: str) -> None:
        self.memory = memory
        self.user_id = user_id
        self.client_id = client_id

    def allowed(self, event: Event) -> bool:
        """Apply the host's device and retained scope. Egress flags only govern models."""
        retained = current_retained_scope()
        return self._device_allowed(event) and (retained is None or retained.allows(event))

    def device_scope(self) -> RetainedSourceScope:
        """Constrain host-side ranking before any model call, preserving an existing source scope."""
        inherited = current_retained_scope()
        return RetainedSourceScope(
            ("device", self.user_id, self.client_id, *(inherited.key if inherited else ())),
            lambda event: self._device_allowed(event) and (inherited is None or inherited.allows(event)),
        )

    def _device_allowed(self, event: Event) -> bool:
        use = current_use()
        if not private_original(event, self.user_id) or (use and not use.allows_event(event)):
            return False
        metadata = event.get("metadata_json") or {}
        projected = event.get("metadata") or {}
        if not isinstance(metadata, dict) or not isinstance(projected, dict):
            return False
        return bool(
            self.user_id and event.get("user_id") == self.user_id and event.get("event_id")
            and metadata.get("memory_owner_user_id", self.user_id) == self.user_id
            and event.get("deleted_at") is None and event.get("l1_retrieval_scope") in USER_VISIBLE_L1_RETRIEVAL_SCOPES
            and event.get("memory_domain") not in {"runtime_telemetry", "system_control"}
            and (self.client_id == "local-owner" or not any(
                requires_local_device(layer) for layer in (event, metadata, projected)
            ))
        )

    async def _active(self, ids: list[str], *, reviewing: frozenset[str] = frozenset()) -> list[Event]:
        rows: list[Event] = []
        # Exact active IDs use the provider batch size, independent of the
        # product page limit and the archive reader's 100-ID probe limit.
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            expected = set(batch)
            events = await self.memory.l1.fetch_events(
                batch, user_id=self.user_id, l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            )
            rows.extend(event for event in events if event["event_id"] in expected and self.allowed(event))
        return await governed_history(self.memory, rows, reviewing=reviewing)

    async def _links(self, events: list[Event]) -> None:
        ids = list(dict.fromkeys(item["correction_event_id"] for item in events if item["correction_event_id"]))
        if not ids:
            return
        readable = {event["event_id"] for event in await self._active(ids)}
        for item in events:
            if item["correction_event_id"] not in readable or item["correction_event_id"] == item["event_id"]:
                item["correction_event_id"] = None

    async def originals(self, event_ids: list[str], *, include_archived: bool = False) -> list[Event]:
        """Read precisely the requested originals without releasing unavailable records."""
        return await self._originals(event_ids, include_archived=include_archived, reviewing=frozenset())

    async def _sent_message(self, session_id: str, message_id: str, *, check_seal: bool) -> Event | None:
        ids = await self.memory.l1.list_active_event_ids_by_chat_message(
            user_id=self.user_id, session_id=session_id, message_id=message_id, limit=2
        )
        if len(ids) != 1:
            return None
        rows = await self._originals(
            ids, include_archived=False, reviewing=frozenset(ids) if check_seal else frozenset()
        )
        if len(rows) != 1:
            return None
        row = rows[0]
        if (
            row["source"] != "chat" or row["author_type"] != "user"
            or row.get("source_item_id") != message_id or row.get("session_id") != session_id
            or row.get("event_type") != "UserMessage"
        ):
            return None
        return row

    async def sent_message(self, session_id: str, message_id: str) -> Event | None:
        """Resolve a unique available message sent by the owner."""
        return await self._sent_message(session_id, message_id, check_seal=False)

    async def chat_seal_target(self, session_id: str, message_id: str) -> tuple[str, str | None] | None:
        """Return references only, even when the other side of the turn was sealed."""
        revision = await governance_revision(self.memory)
        row = await self._sent_message(session_id, message_id, check_seal=True)
        if row is None or not row.get("turn_id"):
            return None
        async with sqlite_connection_async(self.memory.memory_db_path, profile="readonly") as db:
            matches = await db.execute_fetchall(
                """SELECT seal_id FROM timeline_seals
                   WHERE owner_id=? AND session_id=? AND turn_id=?""",
                (self.user_id, session_id, row["turn_id"]),
            )
        handles = [str(match[0]) for match in matches]
        if len(handles) > 1:
            return None
        handle = handles[0] if handles else None
        if handle and handle not in await self.sealed_originals([handle]):
            return None
        if revision != await governance_revision(self.memory):
            raise HistoryChanged
        return row["event_id"], handle

    async def sealed_originals(self, seal_ids: list[str]) -> dict[str, Event]:
        """Resolve owner-specific shelf handles without bypassing device or withdrawal checks."""
        if not seal_ids:
            return {}
        revision = await governance_revision(self.memory)
        async with sqlite_connection_async(self.memory.memory_db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT event_id,seal_id FROM timeline_seals WHERE owner_id=?
                   AND seal_id IN (SELECT value FROM json_each(?))""",
                (self.user_id, json.dumps(seal_ids)),
            )
        index = {row[0]: row[1] for row in rows}
        events = await self._originals(list(index), include_archived=True, reviewing=frozenset(index))
        if revision != await governance_revision(self.memory):
            raise HistoryChanged
        return {index[row["event_id"]]: row for row in events}

    async def _originals(
        self, event_ids: list[str], *, include_archived: bool, reviewing: frozenset[str],
    ) -> list[Event]:
        revision = await governance_revision(self.memory)
        ids = list(dict.fromkeys(event_ids))
        events = await self._active(ids, reviewing=reviewing)
        if include_archived and len(events) < len(ids) and getattr(self.memory, "archives", None):
            visible = {row["event_id"] for row in events}
            missing = [ref for ref in ids if ref not in visible]
            for offset in range(0, len(missing), 100):
                batch = missing[offset:offset + 100]
                active = await self.memory.l1.get_raw_event_active_states(batch)
                archived = tuple(ref for ref in batch if not active.get(ref))
                if not archived:
                    continue
                try:
                    result = await self.memory.archives.search(
                        layer="l1", event_ids=archived, limit=len(archived), owner_history=EventHistoryQuery(user_id=self.user_id, watermark=0),
                        accept_l1=self.allowed,
                    )
                except (OSError, ArchiveGovernanceUnavailable):
                    continue
                events.extend(await governed_history(self.memory, [
                    {**item.event, "archived": True, "archived_at": item.archived_at} for item in result.items
                    if isinstance(item, ArchivedL1Evidence) and item.record_id in archived and self.allowed(item.event)
                ], reviewing=reviewing))
        await self._links(events)
        if revision != await governance_revision(self.memory):
            raise HistoryChanged
        return events

    async def derivatives(
        self, rows: list[Event], *, field: str = "source_event_ids",
        accept: Callable[[Event], bool] | None = None,
    ) -> list[Event]:
        """Verify complete lineage while retaining only the identities of eligible originals."""
        candidates = [
            row for row in rows if isinstance(row.get(field), list) and row[field]
            and all(isinstance(ref, str) and ref for ref in row[field])
        ]
        if not candidates:
            return []
        ids = list(dict.fromkeys(ref for row in candidates for ref in row[field]))
        revision = await governance_revision(self.memory) if len(ids) > 100 else None
        allowed: set[str] = set()
        for offset in range(0, len(ids), 100):
            originals = await self.originals(ids[offset:offset + 100], include_archived=True)
            allowed.update(
                row["event_id"] for row in originals
                if row["correction_status"] == "uncorrected" and (accept is None or accept(row))
            )
        if revision is not None and revision != await governance_revision(self.memory):
            raise HistoryChanged
        return [row for row in candidates if allowed.issuperset(row[field])]

    async def _batch(
        self, query: EventHistoryQuery, *, archived: bool, anchor: str | None = None,
    ) -> tuple[list[Event], bool]:
        if not archived:
            rows = await self.memory.l1.query_event_history(query)
            return rows, False
        result = await self.memory.archives.search(
            layer="l1", limit=query.limit, owner_history=query,
            event_ids=(anchor,) if anchor else None, start_time=query.start, end_time=query.end,
            accept_l1=lambda item: self.allowed(item) and _matches(item, query),
        )
        return [{**item.event, "archived": True, "archived_at": item.archived_at} for item in result.items if isinstance(item, ArchivedL1Evidence)], result.partial

    async def _scan(self, query: EventHistoryQuery, *, archived: bool) -> tuple[list[Event], bool]:
        visible: list[Event] = []
        partial = False
        target = query.limit
        # L1 supports the page plus its lookahead in one call. Archive reads
        # have a separate hard limit of 100, even when the target is 101.
        query = replace(query, limit=min(100 if archived else 101, max(32, target)))
        while len(visible) < target:
            rows, incomplete = await self._batch(query, archived=archived)
            partial |= incomplete
            if not rows:
                break
            # Current L1 always masks an archived copy, including an inaccessible revision.
            active = await self.memory.l1.get_raw_event_active_states([row["event_id"] for row in rows]) if archived else {}
            accepted = [row for row in rows if not active.get(row["event_id"]) and self.allowed(row) and _matches(row, query)]
            governed = await governed_history(self.memory, accepted)
            if query.source_label_facets:
                governed = [row for row in governed if _matches_source_record(row, query.text)]
            visible.extend(governed)
            if len(rows) < query.limit:
                break
            key = _key(rows[-1])
            if key == query.seek:
                raise HistoryChanged
            query = replace(query, seek=key)
        return visible[:target], partial

    async def _page(
        self, spec: EventHistoryQuery, *, anchor: str | None, cursor: str | None, include_archived: bool,
    ) -> tuple[list[Event], str | None, bool]:
        try:
            generation, watermark = await self.memory.l1.history_watermark()
        except (AttributeError, NotImplementedError, PersistenceUnavailableError, ValueError):
            return [], None, True
        scope = current_retained_scope()
        revision = await governance_revision(self.memory)
        archive_revision = None
        partial = False
        if include_archived:
            try:
                archive_revision = (await self.memory.archives.history_revision()).hex()
            except (AttributeError, OSError, ArchiveGovernanceUnavailable):
                partial = True
        binding = fingerprint(
            id(self.memory), self.user_id, self.client_id, scope.key if scope else None,
            generation, revision, archive_revision, include_archived, anchor,
            spec.direction, spec.seek, spec.text, spec.source_label_facets, spec.start, spec.end, spec.source_type, spec.source_connection_id,
        )
        if cursor is not None:
            position = _positions.get(cursor)
            if position is None or position.expires <= time.monotonic() or position.binding != binding:
                raise HistoryChanged
            watermark = position.watermark
            spec = replace(spec, seek=position.key)
        spec = replace(spec, watermark=watermark)
        try:
            rows, incomplete = await self._scan(spec, archived=False)
        except (AttributeError, NotImplementedError, PersistenceUnavailableError):
            return [], None, True
        partial |= incomplete
        if archive_revision is not None:
            try:
                saved, incomplete = await self._scan(spec, archived=True)
                if (await self.memory.archives.history_revision()).hex() != archive_revision:
                    raise HistoryChanged
                rows.extend(saved)
                partial |= incomplete
            except (OSError, ArchiveGovernanceUnavailable):
                partial = True
        rows.sort(key=_key, reverse=spec.direction == "before")
        limit = spec.limit - 1
        events = rows[:limit]
        await self._links(events)
        if revision != await governance_revision(self.memory):
            raise HistoryChanged
        token = _position(binding, watermark, _key(events[-1])) if len(rows) > limit else None
        return events, token, partial

    async def page(
        self, *, query: str = "", start: float | None = None, end: float | None = None,
        source_type: str | None = None, source_connection_id: str | None = None,
        limit: int = 20, cursor: str | None = None, include_archived: bool = False,
        include_source_labels: bool = False,
    ) -> tuple[list[Event], str | None, bool]:
        """Return a bounded page of authorized L1 rows, a continuation and partial coverage."""
        if include_source_labels and include_archived:
            raise ValueError("Source labels are only available for active originals")
        spec = EventHistoryQuery(
            source_label_facets=SOURCE_LABEL_FACETS if include_source_labels and query.strip() else (),
            user_id=self.user_id, watermark=0, text=query.strip(), start=start, end=end,
            source_type=source_type, source_connection_id=source_connection_id, limit=limit + 1,
        )
        return await self._page(spec, anchor=None, cursor=cursor, include_archived=include_archived)

    async def find(
        self, *, query: str = "", start: float | None = None, end: float | None = None,
        source_type: str | None = None, source_connection_id: str | None = None,
        limit: int = 20, cursor: str | None = None, include_archived: bool = False,
    ) -> dict[str, Any]:
        query = query.strip()
        rows, token, partial = await self.page(
            query=query, start=start, end=end, source_type=source_type, source_connection_id=source_connection_id,
            limit=limit, cursor=cursor, include_archived=include_archived,
        )
        can_search = bool(getattr(getattr(self.memory, "l2", None), "db_path", None))
        experiences = []
        if can_search:
            from .l2.experiences.authority import search_experiences

            # Title/note matches are independent of the original text page. Only
            # active members can link to a readable experience, even in archive mode.
            scope = EventHistoryQuery(
                user_id=self.user_id, watermark=0, start=start, end=end,
                source_type=source_type, source_connection_id=source_connection_id,
            )
            experiences = await search_experiences(
                self, query=query if cursor is None else "", limit=5,
                event_ids=[row["event_id"] for row in rows if not row.get("archived")],
                member_filter=lambda row: _matches(row, scope),
            )
        return {
            "experience_search": "available" if can_search else "unavailable",
            "events": [history_event(event, query) for event in rows],
            "experiences": experiences, "next_cursor": token, "coverage": "partial" if partial else "complete",
        }

    async def around(
        self, event_id: str, *, before_cursor: str | None = None, after_cursor: str | None = None,
        limit: int = 20, include_archived: bool = False,
        source_type: str | None = None, source_connection_id: str | None = None,
        accept: Callable[[Event], bool] | None = None,
    ) -> dict[str, Any] | None:
        """Reauthorize the anchor per request and read a 30-minute window on either side."""
        revision = await governance_revision(self.memory)
        rows = await self.originals([event_id])
        if not rows and include_archived and not (await self.memory.l1.get_raw_event_active_states([event_id])).get(event_id):
            archived, _ = await self._batch(
                EventHistoryQuery(user_id=self.user_id, watermark=0, limit=1), archived=True, anchor=event_id,
            )
            rows = await governed_history(self.memory, archived)
            await self._links(rows)
        if not rows:
            return None
        anchor = rows[0]
        if accept and not accept(anchor):
            return None
        if not _matches(anchor, EventHistoryQuery(
            user_id=self.user_id, watermark=0, source_type=source_type, source_connection_id=source_connection_id,
        )):
            return None
        key = _key(anchor)
        result: dict[str, Any] = {"anchor": history_event(anchor), "coverage": "complete"}
        pages: dict[Direction, str | None] = {"before": before_cursor, "after": after_cursor}
        for direction, token in pages.items():
            items: list[Event] = []
            continuation = None
            if token or not (before_cursor or after_cursor):
                spec = EventHistoryQuery(
                    user_id=self.user_id, watermark=0, start=key[0] - 1800, end=math.nextafter(key[0] + 1800, math.inf),
                    seek=key, direction=direction, limit=limit + 1,
                    source_type=source_type, source_connection_id=source_connection_id,
                )
                items, continuation, partial = await self._page(
                    spec, anchor=event_id, cursor=token, include_archived=include_archived,
                )
                if partial:
                    result["coverage"] = "partial"
                if direction == "before":
                    items.reverse()
            result[direction] = [history_event(item) for item in items if not accept or accept(item)]
            result[direction + "_cursor"] = continuation
        if revision != await governance_revision(self.memory):
            raise HistoryChanged
        return result
