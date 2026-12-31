"""Compose native SQLite adapters for the bundled storage contribution."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable
from uuid import uuid4

from pydantic import TypeAdapter

from magi_plugin_sdk.storage import StorageCall, StorageCapability, StorageOpen, StorageOpened, StorageResult
from magi_plugin_sdk.storage_dispatch import (
    RepositoryDispatcher, CHANNEL_REPOSITORY_CONTRACTS, CHANNEL_REPOSITORY_METHODS,
    EVENT_BATCH_CONTRACTS, EVENT_BATCH_METHODS,
    EVENT_SEARCH_CONTRACTS, EVENT_SEARCH_METHODS, EVENT_RETENTION_CONTRACTS, EVENT_RETENTION_METHODS,
    EVENT_REPOSITORY_CONTRACTS, EVENT_REPOSITORY_METHODS, CHAT_REPOSITORY_CONTRACTS, CHAT_REPOSITORY_METHODS,
)
from magi_plugin_sdk.storage_transfer import SnapshotTransport
from magi_plugin_sdk.storage_models.channels import ChannelStorageSnapshot
from magi_plugin_sdk.storage_models.event_snapshot import EventStorageSnapshot
from magi_plugin_sdk.storage_models.chat_snapshot import ChatStorageSnapshot
from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery
from magi_plugin_sdk.storage_models.event_search import LocalHistoryEvent
from magi_plugin_sdk.storage_ports.event_search import LocalHistoryReader
from magi_chat_storage.relational_store import RelationalChatRepository
from magi_chat_storage.isolated_reads import IsolatedChatReads
from magi_chat_storage.snapshots import RelationalChatStateTransfer
from ..channels.binding_settings_store import ChannelBindingSettingsStore
from ..channels.receipts_store import DeliveryReceiptsStore
from ..channels.persistence.session_mappings import SqliteChannelSessionRepository
from ..channels.persistence.snapshots import SqliteChannelStateTransfer
from ..chat.storage.host import LocalChatStorageHost
from ..chat.storage.sqlite_database import SqliteChatDatabase, SqliteChatReadDatabase
from ..core.async_cleanup import finish_cleanup
from ..core.persistence_errors import PersistenceUnavailableError
from ..db.runner import MIGRATION_TARGETS, run_upgrade_head
from ..memory.l1.storage.events import SqliteMemoryEventRepository
from ..memory.l1.storage.snapshots import SqliteEventStateTransfer
from ..outreach.stores import OutreachOutboxStore, OutreachDeliveryLogStore
from ..utils.runtime import RuntimePaths

_HISTORY_SCOPE = TypeAdapter(EventHistoryQuery)


@dataclass
class SqliteStorageSession:
    dispatcher: RepositoryDispatcher
    snapshots: SnapshotTransport
    history: LocalHistoryReader | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _HistoryLease:
    """Expose only the typed reads and check the owning session on every call."""

    _sessions: Mapping[str, SqliteStorageSession]
    _session_id: str

    def _reader(self) -> LocalHistoryReader:
        session = self._sessions.get(self._session_id)
        if session is None or session.history is None:
            raise PersistenceUnavailableError("History storage session is no longer open")
        return session.history

    async def scan_history_inputs(self, scope: EventHistoryQuery) -> tuple[list[LocalHistoryEvent], bool]:
        return await self._reader().scan_history_inputs(_HISTORY_SCOPE.validate_python(scope, strict=True))

    async def history_revisions(self) -> tuple[int, int]:
        return await self._reader().history_revisions()

    async def history_relation_revision(self) -> int:
        return await self._reader().history_relation_revision()

    async def history_segment_revisions(self, scope: EventHistoryQuery) -> list[tuple[int, int]]:
        return await self._reader().history_segment_revisions(_HISTORY_SCOPE.validate_python(scope, strict=True))


class SqliteStorageProvider:
    target_identity = "local-sqlite-v1"

    def __init__(self, paths: RuntimePaths) -> None:
        self.paths = paths
        self.sessions: dict[str, SqliteStorageSession] = {}

    async def open(self, request: StorageOpen) -> StorageOpened:
        if len(self.sessions) >= 8:
            raise ValueError("Too many active SQLite storage sessions")
        target_name = {"channels": "channels", "memory_events": "l1", "chat": "chat"}[request.domain]
        target = next(value for value in MIGRATION_TARGETS if value.name == target_name)
        if request.migrate:
            await finish_cleanup(asyncio.to_thread(run_upgrade_head, self.paths, targets=(target,)))
        if not target.db_path(self.paths).exists():
            raise RuntimeError("Selected SQLite storage has not been initialized")
        capabilities: frozenset[StorageCapability] = frozenset()
        history: LocalHistoryReader | None = None
        methods: Mapping[str, tuple[str, ...]]
        contracts: Mapping[str, type]
        transfer: SqliteChannelStateTransfer | SqliteEventStateTransfer | RelationalChatStateTransfer
        snapshot: type[ChannelStorageSnapshot | EventStorageSnapshot | ChatStorageSnapshot]
        if request.domain == "channels":
            path = str(self.paths.channels_db_path)
            repositories = {
                "sessions": SqliteChannelSessionRepository(path), "receipts": DeliveryReceiptsStore(db_path=path),
                "binding_settings": ChannelBindingSettingsStore(db_path=path),
                "outbox": OutreachOutboxStore(db_path=path), "delivery_log": OutreachDeliveryLogStore(db_path=path),
            }
            methods, contracts = CHANNEL_REPOSITORY_METHODS, CHANNEL_REPOSITORY_CONTRACTS
            transfer, snapshot = SqliteChannelStateTransfer(path), ChannelStorageSnapshot
        elif request.domain == "memory_events":
            path = str(self.paths.l1_memory_db_path)
            events = SqliteMemoryEventRepository(path)
            history = events
            repositories = {
                "events": events, "event_search": events.scoped_search,
                "event_retention": events.retention, "event_batch": events,
            }
            methods = {**EVENT_REPOSITORY_METHODS, **EVENT_SEARCH_METHODS, **EVENT_RETENTION_METHODS, **EVENT_BATCH_METHODS}
            contracts = {**EVENT_REPOSITORY_CONTRACTS, **EVENT_SEARCH_CONTRACTS, **EVENT_RETENTION_CONTRACTS, **EVENT_BATCH_CONTRACTS}
            capabilities = frozenset({"event_search_v1", "event_retention_v1", "event_batch_v1"})
            transfer, snapshot = SqliteEventStateTransfer(path), EventStorageSnapshot
        else:
            writes = SqliteChatDatabase(self.paths.chat_db_path)
            reads = SqliteChatReadDatabase(self.paths.chat_db_path)
            host = LocalChatStorageHost(self.paths)
            repositories = {"chat": RelationalChatRepository(database=writes, host=host),
                            "reads": IsolatedChatReads(reads, host)}
            methods, contracts = CHAT_REPOSITORY_METHODS, CHAT_REPOSITORY_CONTRACTS
            transfer, snapshot = RelationalChatStateTransfer(writes), ChatStorageSnapshot
        dispatcher = RepositoryDispatcher(repositories, methods, contracts)
        from ..core.sqlite import sqlite_connection_async
        async with sqlite_connection_async(target.db_path(self.paths)) as db:
            row = await (await db.execute("SELECT version_num FROM alembic_version")).fetchone()
            if row is None:
                raise RuntimeError("SQLite schema revision is missing")
            version = str(row[0])
        identifier = uuid4().hex
        self.sessions[identifier] = SqliteStorageSession(dispatcher, SnapshotTransport(transfer, snapshot), history)
        return StorageOpened(
            session_id=identifier, target_identity=self.target_identity, schema_version=version,
            capabilities=capabilities,
        )

    def local_history_reader(self, session_id: str) -> LocalHistoryReader | None:
        session = self.sessions.get(session_id)
        if session is None or session.history is None:
            return None
        return _HistoryLease(self.sessions, session_id)

    async def invoke(self, request: StorageCall) -> StorageResult:
        session = self.sessions.get(request.session_id)
        if session is None:
            return StorageResult(error="invalid")
        if request.repository == "transfer":
            return await session.snapshots.invoke(request)
        return await session.dispatcher.invoke(request)

    async def invoke_with_host(self, request: StorageCall, handler: Callable[..., Any]) -> StorageResult:
        return await self.invoke(request)

    def invoke_sync_with_host(self, request: StorageCall, handler: Callable[..., Any]) -> StorageResult:
        return asyncio.run(self.invoke(request))

    async def close(self, session_id: str) -> None:
        session = self.sessions.pop(session_id, None)
        if session is not None:
            session.snapshots.close()

    async def shutdown(self) -> None:
        for session_id in tuple(self.sessions):
            await self.close(session_id)
