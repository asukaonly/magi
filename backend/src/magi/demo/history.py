"""Materialize a local, immutable L1 history and a separate editable L2 store."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from secrets import randbits
from typing import Any

from ..core.async_cleanup import finish_cleanup
from ..db.runner import run_upgrade_database
from ..identity import CANONICAL_LOCAL_USER
from ..memory.archives.models import ArchiveSearchResult
from ..memory.archives.ports import ArchiveSearchRepository
from ..memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from ..memory.event_contracts import (
    AuthorType,
    ContentType,
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from ..memory.evidence import (
    EVIDENCE_RULE_VERSION,
    EvidenceClass,
    EvidenceStatus,
    L1RetrievalScope,
    classify_event_evidence,
    resolve_l2_policy,
)
from ..memory.l1.event_store import L1EventStore
from ..memory.l1.storage.events import SqliteMemoryEventRepository
from ..memory.l1.storage_snapshot import EventStorageSnapshot, FactSnapshot
from ..memory.l2.store import L2CognitionStore
from ..memory.personal_history import PersonalHistory
from ..memory.portability.event_snapshot import materialize_event_snapshot
from ..utils.calendar_timezone import with_calendar_timezone

Row = dict[str, Any]
_EDITION_ZONES = {timedelta(hours=8): "Asia/Shanghai", timedelta(hours=9): "Asia/Tokyo"}
_SOURCE_FIELDS = {
    "browser": ("site", "title"),
    "music": ("artist", "title", "kind"),
    "git": ("repo", "title"),
    "calendar": ("title", "start", "minutes"),
    "photo": ("place",),
    "chat": (),
    "note": (),
}


def _content(record: Row) -> str:
    """Whitelist original fields only. No shot descriptions, scripts or editorial keys."""
    source = record["source"]
    if source in ("chat", "note"):
        text = record["text"]
    elif source == "photo":
        text = record.get("place", "")
    elif source == "calendar":
        text = record["title"]
    else:
        field = {"music": "artist", "git": "repo", "browser": "site"}[source]
        text = f"{record[field]} · {record['title']}"
    if not isinstance(text, str):
        raise ValueError("Invalid original text")
    return text


def _fact(position: int, record: Row) -> FactSnapshot:
    key, source = record["id"], record["source"]
    authored = source in ("note", "chat")
    author = AuthorType.USER if authored else AuthorType.SOURCE
    kind = ContentType.TEXT if authored else ContentType.OBSERVATION
    at = datetime.fromisoformat(record["at"])
    offset = at.utcoffset()
    if offset is None or offset not in _EDITION_ZONES:
        raise ValueError("Unsupported sample time zone")
    event = MemoryEvent(
        event_id=key,
        correlation_id=key,
        source_item_id=key,
        user_id=CANONICAL_LOCAL_USER,
        source=source,
        event_type="UserMessage" if source == "chat" else f"demo.{source}",
        memory_domain=MemoryDomain.USER_AUTHORED if authored else MemoryDomain.EXTERNAL_ACTIVITY,
        timestamp=at.timestamp(),
        created_at=at.timestamp(),
        content=_content(record),
        author_type=author.label,
        content_type=kind.label,
        session_id=record.get("thread"),
        turn_id=key if source == "chat" else None,
        task_id=None,
        retention_class=RetentionClass.PERMANENT,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=False,
        tom_depth=TomDepth.NONE,
        importance_score=0.5,
        level=20,
    )
    classification = classify_event_evidence(event)
    policy = resolve_l2_policy(classification)
    metadata: Row = {"_evidence": {"reason_code": classification.reason_code}, "local_only": True}
    metadata.update({name: record[name] for name in _SOURCE_FIELDS[source] if name in record})
    return FactSnapshot(
        id=position,
        event_id=key,
        source=source,
        event_type=event.event_type,
        source_item_id=key,
        idempotency_key=key,
        user_id=event.user_id,
        timestamp=event.timestamp,
        created_at=event.created_at,
        content=event.content,
        author_type=author,
        content_type=kind,
        memory_domain=event.memory_domain,
        retention_class=event.retention_class,
        session_id=event.session_id,
        turn_id=event.turn_id,
        session_seq=None,
        media_path=None,
        deleted_at=None,
        cognition_eligible=0,
        importance_score=event.importance_score,
        metadata=with_calendar_timezone(metadata, calendar_timezone_id=_EDITION_ZONES[offset]),
        evidence_status=EvidenceStatus.CLASSIFIED,
        evidence_rule_version=EVIDENCE_RULE_VERSION,
        evidence_class=EvidenceClass.from_value(classification.evidence_class),
        l1_retrieval_scope=L1RetrievalScope.from_value(policy.l1_retrieval_scope),
    )


class _NoArchives:
    """All edition originals live in L1. Never consult the user's retained archives."""

    async def is_empty(self) -> bool:
        return True

    async def history_revision(self) -> bytes:
        return b""

    async def search(self, *, limit: int = 20, offset: int = 0, **_: object) -> ArchiveSearchResult:
        return ArchiveSearchResult(items=[], total=0, limit=limit, offset=offset)


@dataclass(frozen=True)
class _HistoryOwner:
    """Expose only the stores used by PersonalHistory and timeline curation."""

    l1: L1EventStore
    l2: L2CognitionStore
    epoch: int
    archives: ArchiveSearchRepository = field(default_factory=_NoArchives)

    @property
    def memory_db_path(self) -> str:
        return self.l2.db_path

    def memory_operation_epoch(self) -> int:
        # Reset discards the entire owner. Continuations never span two editions.
        return self.epoch

    def memory_operation_guard(self) -> AbstractAsyncContextManager[None]:
        # Workspace.access holds the generation lock for the entire request.
        return nullcontext()

    def governed_l1_write_guard(self) -> AbstractAsyncContextManager[None]:
        """The edition has immutable L1 originals and serializes shared curation per workspace."""
        return self.memory_operation_guard()


def _create_shared_store(path: Path) -> None:
    with path.open("xb"):
        pass
    path.chmod(0o600)
    run_upgrade_database("memory_shared", path)


@asynccontextmanager
async def open_history(root: Path, records: list[Row]) -> AsyncIterator[PersonalHistory]:
    """Seed a new worker's private databases before exposing any readers."""
    directory = root / "memory"
    directory.mkdir(mode=0o700, exist_ok=False)
    events, shared = directory / "l1_events.db", directory / "memory.db"
    originals = (r for r in records if r["source"] != "chat" or r["role"] == "user")
    facts = [_fact(i, record) for i, record in enumerate(originals, 1)]
    snapshot = EventStorageSnapshot(
        event_sequence=len(facts), entity_link_generation=0, facts=facts
    )
    await materialize_event_snapshot(events, snapshot)
    await finish_cleanup(asyncio.to_thread(_create_shared_store, shared))
    vectors = SqliteVectorIndexFactory(l1_db_path=str(events), memory_db_path=str(shared))
    l1 = L1EventStore(
        event_repository=SqliteMemoryEventRepository(str(events)),
        vector_index_factory=vectors,
        vector_enabled=False,
        async_embeddings=False,
    )
    l2 = L2CognitionStore(
        db_path=str(shared),
        evidence_record_resolver=l1.get_evidence_records,
        evidence_timestamp_resolver=l1.get_event_timestamps,
    )
    try:
        await l1.initialize(start_workers=False)
        await l2.initialize()
        yield PersonalHistory(
            _HistoryOwner(l1, l2, randbits(63)),
            user_id=CANONICAL_LOCAL_USER,
            client_id="local-owner",
        )
    finally:
        await l1.shutdown()
        await vectors.close()
