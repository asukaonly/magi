"""The host uses the registered browser capability to enforce a stable live selection."""

from dataclasses import replace
import os
from pathlib import Path
import shutil
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from magi_plugin_sdk import SourceSpec
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch

from _shared.memory_stores import build_memory_store
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.scheduler_contrib import SourceSchedulerContrib
from magi.memory.source_ingestion import SourceEventCommitter
from magi.plugins.discovery import load_plugin_manifest
from magi.plugins.process_runtime import ProcessPluginProxy
from magi.plugins.sources import SourceRegistry


def _scheduler(tmp_path, registry, connection, gateway):
    manager = Mock()
    manager.connection_store.get.return_value = connection
    manager.connection_store.collector_binding.return_value = None
    manager.get_package.return_value.manifest.version = "1.0.0"
    return SourceSchedulerContrib(
        scheduler_service=Mock(), source_registry=registry, plugin_manager=manager,
        runtime_paths=SimpleNamespace(runtime_dir=tmp_path), get_config=lambda: None, ingestion_gateway=gateway,
    )


async def _pull(scheduler, kind, at, **extra):
    return await scheduler._run_source_sync(
        schedule_id="manual", target_key=f"browser:{kind}", source_type=kind, manual=True,
        target_state=SimpleNamespace(last_success_at=None), sync_payload={"connection_id": "browser", **extra},
        admitted_at=at,
    )


@pytest.mark.asyncio
async def test_scoped_pull_rechecks_time_profile_and_url_before_staging(tmp_path):
    kind = "visit_test"
    owner = PluginConnection(
        connection_id="browser", plugin_id="custom", display_name="Test", enabled=True,
        settings={"sources": {kind: {"enabled": True, "profile": "Work", "initial_sync_policy": "from_now"}}},
    )
    spec = SourceSpec(
        source_id="timeline.test", display_name="Web",
        metadata={"source_type": kind, "capability_id": "browser_history"},
    )
    source = SimpleNamespace(
        connection=owner, source_id=spec.source_id, supports_pull_sync=True,
        collect_items=AsyncMock(), context=SimpleNamespace(state_dir=tmp_path),
    )
    registry = Mock()
    registry.resolve_source.return_value = (owner.plugin_id, source.source_id, source, spec)
    gateway = AsyncMock()
    gateway.capture_ingestion_boundary.return_value = SimpleNamespace(clear_generation=0)
    scheduler = _scheduler(tmp_path, registry, owner, gateway)
    scheduler._source_ingestor.ingest = AsyncMock()
    payload = {"profile": "Work", "url": "https://example.test", "visit_time": 100}
    change = SourceChange(object_id="1", version="v1", occurred_at=100, payload=payload)
    for when, override, error in [
        (99, {"visit_time": 99}, PermissionError), (100, {"visit_time": 99}, PermissionError),
        (100, {"profile": "Home"}, PermissionError), (100, {"url": ""}, ValueError),
    ]:
        bad = change.model_copy(update={"occurred_at": when, "payload": {**payload, **override}})
        source.collect_items.return_value = SourceChangeBatch(changes=[change, bad], next_cursor="1")
        with pytest.raises(error):
            await _pull(scheduler, kind, 100)
        point = await scheduler.source_store.checkpoint(owner, source.source_id, kind)
        assert point.window_start == 100 and point.cursor is None
        assert await scheduler.source_store.pending(point) is None
    with pytest.raises(PermissionError, match="scoped pull"):
        await _pull(scheduler, kind, 100, source_change=change.model_dump(), connection_revision=owner.revision)
    with pytest.raises(PermissionError, match="not authorized"):
        await _pull(scheduler, kind, 100, sync_request={"mode": "backfill", "backfill_scope": "full"})
    scheduler._source_ingestor.ingest.assert_not_awaited()


@pytest.mark.asyncio
async def test_firefox_worker_collects_first_visit_after_empty_start_and_respects_original_bound(tmp_path):
    repo = Path(os.environ.get("MAGI_PLUGINS_REPO", Path(__file__).resolve().parents[4] / "magi-plugins"))
    if not (repo / "plugins/firefox-history").exists():
        pytest.skip("Sibling browser packages not checked out")
    for package in ("firefox-history", "browser_history_core"):
        shutil.copytree(
            repo / "plugins" / package, tmp_path / package,
            ignore=shutil.ignore_patterns(".deps", "__pycache__", ".pytest_cache"),
        )
    root = tmp_path / "synthetic"
    profile = root / "Profiles" / "Work"
    profile.mkdir(parents=True)
    path = profile / "places.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url TEXT, title TEXT);
            INSERT INTO moz_places VALUES (1, 'https://example.org/visits', 'Test visit');
            CREATE TABLE moz_historyvisits(
                id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER, from_visit INTEGER, visit_type INTEGER
            );
        """)
    kind = "firefox_history"
    connection = PluginConnection(
        connection_id="browser", plugin_id="firefox-history", display_name="Firefox", enabled=True,
        settings={"sources": {kind: {
            "enabled": True, "source_path": str(root), "profile": "Work",
            "initial_sync_policy": "from_now", "max_items_per_sync": 1,
        }}},
    )
    manifest = load_plugin_manifest(tmp_path / "firefox-history/plugin.toml", source="external")
    context = PluginContext(connection, tmp_path / "state", tmp_path / "resources", Mock())
    owner = ProcessPluginProxy(manifest, connection, context, dependency_paths=[tmp_path / "browser_history_core"])
    memory = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"), l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False, enable_l1=True, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    try:
        await memory.initialize()
        source_id, source, spec = owner.get_sources()[0]
        registry = SourceRegistry()
        registry.register("firefox-history", source_id, source, replace(spec, metadata={
            **spec.metadata, "connection_id": "browser", "local_source_id": source_id,
        }))
        gateway = SourceIngestionGateway(
            event_bus=SimpleNamespace(publish=AsyncMock(return_value=True)),
            memory_committer=SourceEventCommitter(unified_memory=memory),
        )
        scheduler = _scheduler(tmp_path, registry, connection, gateway)
        start = 1_710_000_000
        empty = await _pull(scheduler, kind, start)
        assert empty.stats["source_change_count"] == 0 and empty.next_cursor
        with sqlite3.connect(path) as db:
            db.executemany(
                "INSERT INTO moz_historyvisits VALUES (?, 1, ?, 0, 1)",
                [(i, (start + offset) * 1_000_000) for i, offset in enumerate([-1, 0, -2, 2], 1)],
            )
        for count in (1, 1, 0):
            page = await _pull(scheduler, kind, start + 86400)
            assert page.stats["source_change_count"] == count
        events = await memory.l1.query_events(source_filters=[kind], limit=10)
        assert sorted(event["timestamp"] for event in events) == [start, start + 2]
    finally:
        await owner.shutdown()
        await memory.shutdown()
