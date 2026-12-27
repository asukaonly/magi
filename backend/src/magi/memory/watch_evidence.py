"""Owner-scoped saved-source bindings and incremental observation windows."""

import asyncio
from collections.abc import Callable, Sequence
import hashlib
import json
from typing import Any

from ..core.record_selection import SavedSource
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .l1.maintenance_contracts import EvidenceBackfillQuery
from .privacy_filter import parse_event_metadata
from .reflection_evidence import ReflectionEvidenceReader


class WatchEvidenceReader(ReflectionEvidenceReader):
    """Read saved originals only. Never query or reconnect a source for a watch."""

    def __init__(self, memory: Any, resolve_source: Callable[[str], SavedSource | None]) -> None:
        super().__init__(memory)
        self._resolve_source = resolve_source

    async def _binding(self, name: str, originals: list[dict]) -> str | None:
        origins: set[tuple[str, ...] | None] = set()
        keys = ("source_connection_id", "source_plugin_id", "source_id")
        for event in originals:
            metadata = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
            if not any(key in metadata for key in keys):
                if event.get("event_type") == "SOURCE_EVENT":
                    return None
                origins.add(None)
                continue
            if not all(isinstance(metadata.get(key), str) and metadata[key] for key in keys):
                return None
            origins.add(tuple(metadata[key] for key in keys))
        if len(origins) != 1:
            return None
        origin = origins.pop()
        if origin is None:
            return ""
        current = await asyncio.to_thread(self._resolve_source, name)
        if not current or not current.query_allowed:
            return None
        if origin != (current.identity.connection_id, current.plugin_id, current.local_id):
            return None
        encoded = json.dumps([name, origin, current.identity.connection_revision]).encode()
        return hashlib.sha256(encoded).hexdigest()

    async def watch_sources(
        self, user_id: str, selected: list[str] | None = None, *, events: Sequence[dict] = (),
    ) -> dict[str, str]:
        """Return current bindings for this owner, checking every proposed original."""
        if not user_id or self.memory.l1 is None:
            return {}
        l1 = self.memory.l1
        if selected is None:
            summaries = await l1.summarize_event_sources(cognition_eligible=True)
            selected = sorted({row["source"] for row in summaries if row.get("source")})
        if any(event.get("source") not in selected for event in events):
            return {}
        bindings = {}
        for name in selected:
            rows = [event for event in events if event["source"] == name]
            if not rows:
                rows = await l1.query_events(
                    user_id=user_id, cognition_eligible=True, source_filters=[name], limit=1,
                    include_embedding_fields=False, l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
                )
            if rows and (binding := await self._binding(name, rows)) is not None:
                bindings[name] = binding
        return bindings

    async def watch_position(self) -> int:
        """Freeze the active repository's ingestion boundary before a new window."""
        if self.memory.l1 is None:
            raise RuntimeError("Attention watch memory is unavailable")
        await self.memory.l1.initialize()
        return int(await self.memory.l1.event_repository.event_scan_high_water())

    async def watch_pending(self, user_id: str, sources: list[str], *, after: int) -> bool:
        """Detect arrivals during generation without releasing new material to the provider."""
        through = await self.watch_position()
        if through <= after:
            return False
        return bool(await self.memory.l1.event_repository.scan_evidence_backfill(
            EvidenceBackfillQuery(user_id=user_id, source_filters=tuple(sources)), after=after, through=through, limit=1,
        ))

    async def watch_changes(
        self, user_id: str, sources: list[str], *, started_at: float, after: int,
    ) -> tuple[list[tuple[int, dict]], int, bool]:
        """Scan by durable insertion order while preserving the capture-time grant."""
        if not user_id or not sources:
            raise ValueError("A watch requires an owner and sources")
        through = await self.watch_position()
        if through <= after:
            return [], after, False
        query = EvidenceBackfillQuery(user_id=user_id, source_filters=tuple(sources))
        repository = self.memory.l1.event_repository
        eligible: list[tuple[int, dict]] = []
        # One extra eligible record proves a backlog without consuming it.
        # Bound local work independently from the model's evidence budget.
        for _ in range(8):
            page = await repository.scan_evidence_backfill(query, after=after, through=through, limit=32)
            ids = []
            previous = after
            for item in page:
                if item.record is None or not previous < item.sequence <= through:
                    raise RuntimeError("Cannot establish the watch event position")
                previous = item.sequence
                event = item.record.event
                if event.created_at >= started_at and event.cognition_eligible and event.author_type != "assistant":
                    ids.append(item.event_id)
            current = {row["event_id"]: row for row in await self.current(user_id, ids)} if ids else {}
            for item in page:
                row = current.get(item.event_id)
                if row and row["source"] in sources and row.get("author_type") != "assistant":
                    if len(eligible) == 24:
                        return eligible, after, True
                    eligible.append((item.sequence, row))
                after = item.sequence
            if len(page) < 32 or after == through:
                return eligible, through, False
        return eligible, after, True
