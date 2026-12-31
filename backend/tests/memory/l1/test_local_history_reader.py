"""In-process history batches stay bound to the selected live storage session."""

from contextlib import closing
from dataclasses import replace
import json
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
from magi.memory.history_scan import _payload_bytes
from magi.memory.l1.embeddings.history_children import HistoryChildren
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.storage import event_history
from magi.memory.l1.storage.event_queries import _history_statement
from magi.plugins.storage_proxy import StorageProviderProxy
from magi.utils.runtime import RuntimePaths
from magi_plugin_sdk.storage import StorageCall, StorageOpened, StorageResult

from .test_event_repository import command
from .test_event_repository import repository as repository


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
        for operation in ("scan_history_inputs", "history_revisions", "history_relation_revision", "history_segment_revisions"):
            denied = await provider.invoke(StorageCall(
                session_id=events.opened.session_id, repository="event_search", operation=operation,
            ))
            assert denied.error == "invalid"

        with monkeypatch.context() as patch:
            wire = AsyncMock(side_effect=AssertionError("Unexpected wire call"))
            patch.setattr(provider, "invoke", wire)
            async with read_session():
                rows, more = await local.scan_history_inputs(scope)
                assert rows == [row._asdict() for row in expected.rows]
                assert more == expected.more
                assert len(await local.history_revisions()) == 2
                assert await local.history_relation_revision() == 0
                assert await local.history_segment_revisions(scope)
                with pytest.raises(ValidationError):
                    await local.scan_history_inputs(EventHistoryQuery("owner", 5, source_type=3))
                with closing(sqlite3.connect(paths.l1_memory_db_path)) as db:
                    db.execute("UPDATE fact_events SET importance_score='broken' WHERE event_id='first'")
                    db.commit()
                with pytest.raises(ValidationError):
                    await local.scan_history_inputs(scope)
            wire.assert_not_called()
    finally:
        await stop(context, module)
    with pytest.raises(PersistenceUnavailableError):
        await local.scan_history_inputs(scope)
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


async def test_local_batch_charges_stored_utf8_without_reencoding_or_leaking_evidence(repository, monkeypatch):
    repo, path = repository
    metadata = {
        "a": None, "b": "{}", "c": '{"title":"星","n":1e3}',
        "d": r'{"title": "\u661f", "single_parent": "d", "payload_bytes": 0}',
    }
    for key in metadata:
        await repo.append(command(key))
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("UPDATE fact_events SET metadata_json=? WHERE event_id=?",
                       [(value, key) for key, value in metadata.items()])
    scope = EventHistoryQuery("local_user", 4)
    rows, more = await repo.scan_history_inputs(scope)
    assert not more and len(rows) == 4
    for row in rows:
        original = metadata[row["event_id"]]
        assert _payload_bytes(row) == len(row["content"].encode()) + len((original or "").encode())
        assert row["metadata_json"] == (json.loads(original) if original else None)
        assert row.single_parent is None
        assert "single_parent" not in row and "payload_bytes" not in row
    monkeypatch.setattr(event_history, "_HISTORY_TEXT_BYTES", rows[0].payload_bytes)
    async with read_session():
        page, more = await repo.scan_history_inputs(scope)
        assert page == rows[:1] and more
        # Reuse the same reader after the byte cap stopped the previous cursor.
        seek = page[0]["timestamp"], page[0]["event_id"]
        page, _ = await repo.scan_history_inputs(replace(scope, seek=seek))
        assert page[0] == rows[1]
        assert await repo.history_watermark() == (0, 4)


async def test_local_single_child_checks_use_parent_snapshot_and_fallback_for_other_shapes(repository):
    repo, path = repository
    for key in ("single", "multi", "missing", "moved", "wrong-index", "deleted"):
        await repo.append(command(key))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE l1_event_embedding_state SET embedding_chunk_count=(CASE WHEN event_id='multi' THEN 2 ELSE 1 END)")
        db.execute("UPDATE fact_events SET deleted_at=5 WHERE event_id='deleted'")
        db.executemany("""
            INSERT INTO l1_event_chunks(
                chunk_id, event_id, chunk_index, chunk_text, char_start, char_end, token_estimate, created_at, updated_at
            ) VALUES (?, ?, ?, 'text', 0, 4, 1, 1, 1)
        """, [
            ("single::chunk-0", "single", 0), ("multi::chunk-0", "multi", 0),
            ("multi::chunk-1", "multi", 1), ("moved::chunk-0", "multi", 0),
            ("wrong-index::chunk-0", "wrong-index", 1), ("deleted::chunk-0", "deleted", 0),
        ])
        scope = EventHistoryQuery("local_user", 6)
        sql, args = _history_statement(scope, projection="local")
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args)]
        assert any("SEARCH c USING INDEX" in step and "chunk_id=?" in step for step in plan)
        assert not any("TEMP B-TREE" in step for step in plan)
    rows, more = await repo.scan_history_inputs(scope)
    by_id = {row["event_id"]: row for row in rows}
    assert not more and "deleted" not in by_id
    assert [row.single_parent for row in rows if row.single_parent] == ["single"]
    visible = AsyncMock(wraps=repo.visible_embedding_chunk_ids)
    host = SimpleNamespace(
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=visible),
        _chunk_id_for_event=lambda key, i: f"{key}::chunk-{i}",
    )
    assert (await HistoryChildren.prepare(host, [by_id["single"]])).singles
    visible.assert_not_called()
    mixed = await HistoryChildren.prepare(host, [by_id["single"], by_id["multi"]])
    assert mixed and not mixed.singles
    visible.assert_awaited_once_with(["multi::chunk-0", "multi::chunk-1"])
    for key in ("missing", "moved", "wrong-index"):
        assert await HistoryChildren.prepare(host, [by_id[key]]) is None
    # A copied dictionary cannot assert an in-process child proof.
    plain = dict(by_id["single"], single_parent="single")
    assert (await HistoryChildren.prepare(host, [plain])).singles
    visible.assert_awaited_with(["single::chunk-0"])


async def test_sqlite_event_batch_requires_declared_port_and_valid_scope(tmp_path):
    context, module = await start(RuntimePaths(base_dir=tmp_path), StructuredStorageSettings())
    try:
        repository = context.memory.event_repository
        assert repository.batch_writer is not None
        session = next(s for s in module.sessions if "event_batch_v1" in s.opened.capabilities)
        base = session.opened.model_copy(update={"capabilities": frozenset()})
        assert EventRepositoryProxy(session.entry.provider, base).batch_writer is None
        results = await repository.batch_writer.append_batch([
            command("one", key="key"), command("two", key="key"), command("three")
        ])
        assert [(row.event_id, row.inserted) for row in results] == [
            ("one", True), ("one", False), ("three", True)
        ]
        assert (await repository.get("three")).event.session_seq == 1
    finally:
        await stop(context, module)
