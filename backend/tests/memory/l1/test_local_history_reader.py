"""In-process history batches stay bound to the selected live storage session."""

from contextlib import closing
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pydantic import ValidationError
import pytest

from _shared.storage_plugins import start, stop
from magi.config.storage_models import StructuredStorageSettings
from magi.core.persistence_errors import PersistenceUnavailableError
from magi.core.read_session import read_session
from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.l1.ports import EventHistoryQuery
from magi.plugins.storage_proxy import StorageProviderProxy
from magi.utils.runtime import RuntimePaths
from magi_plugin_sdk.storage import StorageCall, StorageOpened, StorageResult

from .test_event_repository import command


async def test_selected_plugin_exposes_only_live_event_reads(tmp_path, monkeypatch):
    paths = RuntimePaths(base_dir=tmp_path)
    context, module = await start(paths, StructuredStorageSettings())
    try:
        repository = context.memory.event_repository
        local = repository.local_history
        assert local is not None
        assert not hasattr(local, "append")
        await repository.append(command("first"))
        _, watermark = await repository.history_watermark()
        scope = EventHistoryQuery("local_user", watermark)
        await repository.append(command("late"))
        expected = await repository.scoped_search.scan_event_history(scope)
        assert [row.event_id for row in expected.rows] == ["first"]
        assert expected.rows[0].metadata_json["nested"] == {"accepted": True}

        events = next(s for s in module.sessions if "event_search_v1" in s.opened.capabilities)
        provider = events.entry.provider
        assert provider.local_history_reader("missing") is None
        for session in module.sessions:
            if session is not events:
                assert provider.local_history_reader(session.opened.session_id) is None
        base = events.opened.model_copy(update={"capabilities": frozenset()})
        assert EventRepositoryProxy(provider, base).local_history is None
        for operation in ("history_revisions", "history_relation_revision", "history_segment_revisions"):
            denied = await provider.invoke(StorageCall(
                session_id=events.opened.session_id, repository="event_search", operation=operation,
            ))
            assert denied.error == "invalid"

        with monkeypatch.context() as patch:
            wire = AsyncMock(side_effect=AssertionError("Unexpected wire call"))
            patch.setattr(provider, "invoke", wire)
            async with read_session():
                assert await local.scan_event_history(scope) == expected
                assert len(await local.history_revisions()) == 2
                assert await local.history_relation_revision() == 0
                assert await local.history_segment_revisions(scope)
                with pytest.raises(ValidationError):
                    await local.scan_event_history(EventHistoryQuery("owner", 5, source_type=3))
                with closing(sqlite3.connect(paths.l1_memory_db_path)) as db:
                    db.execute("UPDATE fact_events SET importance_score='broken' WHERE event_id='first'")
                    db.commit()
                with pytest.raises(ValidationError):
                    await local.scan_event_history(scope)
            wire.assert_not_called()
    finally:
        await stop(context, module)
    with pytest.raises(PersistenceUnavailableError):
        await local.scan_event_history(scope)
    with pytest.raises(PersistenceUnavailableError):
        await local.history_revisions()
    with pytest.raises(PersistenceUnavailableError):
        await local.history_relation_revision()
    with pytest.raises(PersistenceUnavailableError):
        await local.history_segment_revisions(scope)


async def test_external_transport_keeps_strict_projection_validation():
    process = SimpleNamespace(invoke=AsyncMock(return_value=StorageResult(
        value={"rows": [], "more": "false"},
    )))
    opened = StorageOpened(
        session_id="selected", target_identity="remote", schema_version="v1",
        capabilities=frozenset({"event_search_v1"}),
    )
    repository = EventRepositoryProxy(StorageProviderProxy(process, "target"), opened)
    assert repository.local_history is None
    with pytest.raises(ValidationError):
        await repository.scoped_search.scan_event_history(EventHistoryQuery("owner", 5))
    process.invoke.assert_awaited_once()
