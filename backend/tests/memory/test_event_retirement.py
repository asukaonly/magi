"""Check retention through native storage, live provider and real archive transactions."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from magi.config.storage_models import StructuredStorageSettings
from magi.core.persistence_errors import PersistenceConflictError
from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.event_contracts import RetentionClass
from magi.memory.l1.storage.retention import SqliteEventRetention, _RETIREMENT_PROBE
from magi.utils.runtime import RuntimePaths
from magi_plugin_sdk.storage_ports.event_retention import stored_retirement_digest
from _shared.memory_stores import l1_database_path
from _shared.storage_plugins import start, stop

from .l1.test_event_repository import command
from .test_retention_scan import _cover_events, _memory, _seed_events


async def test_retirement_probes_event_ids_before_scanning_a_retention_class(tmp_path):
    memory = _memory(tmp_path)
    await memory.initialize()
    try:
        ids = await _seed_events(memory, 32)
        with closing(sqlite3.connect(l1_database_path(memory.l1))) as db:
            params = (json.dumps(ids), int(RetentionClass.COMPRESSIBLE))
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + _RETIREMENT_PROBE, params)]
            assert any("SEARCH e " in step and "event_id=?" in step for step in plan)
            db.row_factory = sqlite3.Row
            assert {row["event_id"] for row in db.execute(_RETIREMENT_PROBE, params)} == set(ids)
    finally:
        await memory.shutdown()


async def test_retention_capability_preserves_replay_keys_and_rejects_stale_batches(tmp_path):
    paths = RuntimePaths(base_dir=tmp_path)
    context, module = await start(paths, StructuredStorageSettings())
    try:
        owner = context.memory.event_repository
        session = next(s for s in module.sessions if "event_retention_v1" in s.opened.capabilities)
        base = session.opened.model_copy(update={"capabilities": frozenset()})
        assert EventRepositoryProxy(session.entry.provider, base).retention is None
        entry = command("target", key="deduplicated")
        entry.event.retention_class = RetentionClass.COMPRESSIBLE
        entry.event.media_path = "private-path"
        entry = replace(entry, metadata={**entry.metadata, "source_connection_id": "alpha", "source_object_version": "v1"})
        await owner.append(entry)
        await owner.append(command("permanent"))
        before = await owner.get("target")
        expected = stored_retirement_digest(before)
        for invalid in ({"target": "changed"}, {"target": expected, "permanent": "not-eligible"}):
            with pytest.raises(PersistenceConflictError):
                await owner.retention.retire_events(invalid, deleted_at=10)
            assert await owner.get("target") == before
        assert await owner.retention.retire_events({"target": expected}, deleted_at=10) == 1
        marker = await owner.get("target")
        assert marker.event.content == "" and marker.event.media_path is None and marker.deleted_at == 10
        assert marker.event.metadata_json == {"source_connection_id": "alpha", "source_object_version": "v1"}
        assert await owner.get("target", visibility="active") is None
        assert (await owner.append(entry)).inserted is False
        assert (await owner.append(command("different-id", key="deduplicated"))).event_id == "target"
        with closing(sqlite3.connect(paths.l1_memory_db_path)) as db:
            for table in ("l1_event_payload", "l1_source_facets", "l1_event_embedding_state", "l1_events_fts"):
                assert db.execute(f"SELECT event_id FROM {table}").fetchall() == [("permanent",)]
        assert await owner.retention.reclaim_retired_space() == 0
    finally:
        await stop(context, module)


async def test_archive_commit_verification_blocks_retirement_and_replay_after_policy_switch(tmp_path, monkeypatch):
    memory = _memory(tmp_path)
    await memory.initialize()
    try:
        ids = await _seed_events(memory, 1)
        await _cover_events(memory, ids)
        storage = memory._archive_storage
        with monkeypatch.context() as patch:
            patch.setattr(storage, "write_events", AsyncMock())
            with pytest.raises(OSError, match="missing"):
                await memory.cleanup_l1_data()
        assert (await memory.l1.get_active_event(ids[0]))["content"] == "Synthetic evidence"
        with monkeypatch.context() as patch:
            # Simulate the process exiting between the independent durable commits.
            patch.setattr(memory.l1, "mark_deleted_many", AsyncMock(side_effect=OSError("interrupted")))
            with pytest.raises(OSError, match="interrupted"):
                await memory.cleanup_l1_data()
        assert await memory.l1.get_active_event(ids[0])
        batch = next(memory._archive_dir.glob("*.db"))
        with closing(sqlite3.connect(batch)) as db:
            assert db.execute("SELECT count(*) FROM archived_l1_events").fetchone()[0] == 1
        assert (await memory.cleanup_l1_data(history_behavior="delete"))["deleted_events"] == 1
        assert (await memory.l1.get_event(ids[0]))["content"] == ""
        with closing(sqlite3.connect(batch)) as db:
            assert not db.execute("SELECT * FROM archived_l1_events").fetchall()
    finally:
        await memory.shutdown()


async def test_retention_requires_readable_matching_payload_then_allows_forgetting(tmp_path, monkeypatch):
    memory = _memory(tmp_path)
    await memory.initialize()
    try:
        ids = await _seed_events(memory, 1)
        await _cover_events(memory, ids)
        write = memory._archive_storage.write_events

        async def damage(*args, **kwargs):
            await write(*args, **kwargs)
            with closing(sqlite3.connect(next(memory._archive_dir.glob("*.db")))) as db, db:
                db.execute("UPDATE archived_l1_events SET payload_json='{}'")

        with monkeypatch.context() as patch:
            patch.setattr(memory._archive_storage, "write_events", damage)
            with pytest.raises(OSError, match="verification"):
                await memory.cleanup_l1_data()
        assert await memory.l1.get_active_event(ids[0])
        assert (await memory.cleanup_l1_data())["archived_events"] == 1
        assert (await memory.l1.get_event(ids[0]))["content"] == ""
        batch = next(memory._archive_dir.glob("*.db"))
        with closing(sqlite3.connect(batch)) as db:
            payload = json.loads(db.execute("SELECT payload_json FROM archived_l1_events").fetchone()[0])
            assert payload["content"] == "Synthetic evidence"
        await memory.forget_source_events(ids)
        with closing(sqlite3.connect(batch)) as db:
            assert not db.execute("SELECT * FROM archived_l1_events").fetchall()
    finally:
        await memory.shutdown()


async def test_space_reclamation_defers_under_pressure_and_preserves_surviving_originals(tmp_path, monkeypatch):
    memory = _memory(tmp_path)
    await memory.initialize()
    try:
        ids = await _seed_events(memory, 2)
        path = l1_database_path(memory.l1)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE fact_events SET content=? WHERE event_id=?", ("x" * 2_000_000, ids[0]))
        await _cover_events(memory, [ids[0]])
        with monkeypatch.context() as patch:
            patch.setattr("magi.memory.l1.storage.retention._MIN_FREE_BYTES", 1)
            with patch.context() as disk:
                disk.setattr("magi.memory.l1.storage.retention.shutil.disk_usage",
                             lambda _: type("Disk", (), {"free": 0})())
                assert (await memory.cleanup_l1_data(history_behavior="delete"))["reclaimed_file_bytes"] == 0
            assert await SqliteEventRetention(str(path)).reclaim_retired_space() > 0
        assert (await memory.l1.get_active_event(ids[1]))["content"] == "Synthetic evidence"
        assert (await memory.l1.get_event(ids[0]))["content"] == ""
    finally:
        await memory.shutdown()


async def test_archive_releases_only_transferred_rows_from_a_mixed_batch(tmp_path, monkeypatch):
    memory = _memory(tmp_path)
    await memory.initialize()
    try:
        ids = await _seed_events(memory, 4)
        await _cover_events(memory, ids)
        path = l1_database_path(memory.l1)
        source = "source:" + "a" * 64
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE fact_events SET source_item_id=? WHERE event_id=?", (source, ids[1]))
        # The projection worker can hold a write transaction on this event loop.
        async with aiosqlite.connect(memory.memory_db_path) as shared:
            await shared.execute(
                "INSERT INTO memory_source_event_tombstones(event_id, reason, created_at) VALUES (?, 'withdrawn', 1)",
                (source,),
            )
            await shared.commit()
        original = memory.l1.list_compressible_event_page

        async def change_after_selection(**kwargs):
            page = await original(**kwargs)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE fact_events SET timestamp=? WHERE event_id=?", (kwargs["older_than"], ids[2]))
                db.execute("UPDATE fact_events SET retention_class=? WHERE event_id=?",
                           (int(RetentionClass.PERMANENT), ids[3]))
            return page

        monkeypatch.setattr(memory.l1, "list_compressible_event_page", change_after_selection)
        report = await memory.cleanup_l1_data()
        assert report["archived_events"] == report["deleted_events"] == 1
        with closing(sqlite3.connect(next(memory._archive_dir.glob("*.db")))) as db:
            assert db.execute("SELECT event_id FROM archived_l1_events").fetchall() == [(ids[0],)]
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT event_id FROM fact_events WHERE content=''").fetchall() == [(ids[0],)]
    finally:
        await memory.shutdown()
