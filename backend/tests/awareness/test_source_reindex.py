"""Exercise the offline projection job from retained journal to an actual SQLite MATCH."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from _shared.memory_stores import build_memory_store
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import Source
import pytest

from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.source_ingestion import SourceBatchIngestor
from magi.awareness.source_store import SourceStore
from magi.bootstrap.source_reindex import run_page
from magi.bootstrap.storage_selection import binding_file
from magi.db.storage_bindings import StorageBinding, StorageTarget
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l1.storage.events import SqliteMemoryEventRepository
from magi.memory.source_ingestion import SourceEventCommitter
from magi.plugins.connections import PluginConnectionStore
from magi.utils.runtime import RuntimePaths
from magi.utils.worker_instance import WorkerInstance


class GitSource(Source):
    source_id = "timeline.git_activity"
    source_type = "git_activity"
    update_key_fields = ("id",)

    async def build_output(self, item):
        return self._build_output(
            source_item_id=item["id"],
            activity=self._build_activity(
                source=self._build_activity_facet(code=self.source_type, i18n_key="fixture", fallback="Fixture"),
                action=self._build_activity_facet(code="commit", i18n_key="commit", fallback="Commit"),
            ),
            narration=self._build_narration(body="Worked in paper"),
            tags=["paper", "commit"],
            provenance=item,
        )


class CalendarSource(GitSource):
    source_id = "timeline.calendar"
    source_type = "calendar"


@pytest.fixture
async def retained(tmp_path, monkeypatch, request):
    calendar = getattr(request, "param", "") == "calendar"
    plugin_id = "calendar" if calendar else "git-activity"
    source = CalendarSource() if calendar else GitSource()
    paths = RuntimePaths(tmp_path)
    manifest = tmp_path / "external" / plugin_id / "plugin.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(f"""[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
projection_sources = ["{source.source_type}"]
id = "{plugin_id}"
name = "Git"
version = "0.3.9"
description = "Fixture"
author = "Tests"
entry_module = "plugin"
entry_class = "SourcePlugin"
contribution_types = ["source"]
""")
    manifest.with_name("plugin.py").write_text("raise RuntimeError('Must not import a plugin')")
    (paths.config_dir / "agent.yaml").write_text(json.dumps({
        "plugins": {"scan_paths": [str(manifest.parent.parent)]},
    }))
    packages = paths.config_dir / "plugins" / "index.yaml"
    packages.parent.mkdir(exist_ok=True)
    packages.write_text(json.dumps({"packages": {plugin_id: {
        "trusted": True, "source": "external", "manifest_path": str(manifest), "consented_capabilities": [],
    }}}))
    registry = PluginConnectionStore(
        runtime_paths=paths, require_package=lambda _id: True, authorize_enable=lambda connection: True,
        validate_settings=lambda connection: None,
    )
    storage = registry.create("storage-sqlite", display_name="SQLite", enabled=True)
    binding_file(paths, "memory_events").write(StorageBinding(center_id="local", active=StorageTarget(
        kind="sqlite", plugin_id="storage-sqlite", identity="local-sqlite-v1", connection_id=storage.connection_id,
    )))
    grant = ({"enabled": True, "authorization_configured": True, "selected_calendar_ids": ["paper"]}
             if calendar else {"enabled": True, "repos": [str(tmp_path / "paper")]})
    owner = registry.create(plugin_id, display_name="Fixture", enabled=True, settings={
        "sources": {source.source_type: grant},
    })
    journal = SourceStore(paths.runtime_dir / "plugin_sources.db")
    source.bind_plugin_context(
        connection=owner, context=PluginContext(owner, tmp_path / "state", tmp_path / "resources", Mock()),
    )
    changes = [SourceChange(
        object_id=str(index), version="v1", occurred_at=1760000000 + index,
        payload=({"id": str(index), "calendar_id": repo, "location": message, "notes": "forbidden"}
                 if calendar else {"id": str(index), "repo_name": "paper", "repo_path": str(tmp_path / repo),
                                   "representative_messages": [message], "sensitive_redacted": False}),
    ) for index, (repo, message) in enumerate((
        ("paper", "adjust yellow chart"), ("paper", "missing evidence"), ("other", "withdrawn repository"),
        ("paper", "erased memory"), ("paper", "move indigo legend"), ("paper", "restricted memo"),
    ))]
    checkpoint = await journal.checkpoint(owner, source.source_id, source.source_type)
    pending = await journal.stage_batch(owner, checkpoint, SourceChangeBatch(changes=changes))
    store = build_memory_store(
        memory_db_path=str(paths.memory_db_path), l1_db_path=str(paths.l1_memory_db_path),
        enable_l0=False, enable_l1=True, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    await store.initialize()
    try:
        gateway = SourceIngestionGateway(
            event_bus=SimpleNamespace(publish=AsyncMock(return_value=True)),
            memory_committer=SourceEventCommitter(unified_memory=store),
        )
        # Reproduce the old projection using the real host receipts, activity snapshots and event writer.
        monkeypatch.setattr("magi.awareness.source_projection.source_clues", lambda *a, **kw: [])
        await SourceBatchIngestor(store=journal, gateway=gateway).ingest(
            connection=owner, source=source, pending=pending,
            boundary=await gateway.capture_ingestion_boundary(), rule_revision="0.3.9", allowed_edge_whitelist=[],
        )
    finally:
        await store.shutdown()
    with closing(sqlite3.connect(journal.db_path)) as db, db:
        db.execute("DELETE FROM source_resources WHERE resource_id IN (SELECT evidence_id FROM source_versions WHERE object_id='1')")
    with closing(sqlite3.connect(paths.l1_memory_db_path)) as db, db:
        rows = db.execute("SELECT event_id,content,user_id FROM fact_events ORDER BY id").fetchall()
        assert len(rows) == 6 and rows[0][2] == CANONICAL_LOCAL_USER and "yellow" not in rows[0][1]
        db.execute("UPDATE fact_events SET metadata_json=json_set(metadata_json,'$.exclude_from_llm',1) WHERE event_id=?", (rows[5][0],))
    with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
        db.execute("INSERT INTO memory_source_event_tombstones(event_id,reason,created_at) VALUES (?, 'deleted', 1)", (rows[3][0],))
    return paths, owner, registry, rows


@pytest.mark.asyncio
async def test_preview_apply_resume_and_repeat_scoped_fts(retained):
    paths, owner, registry, rows = retained
    repo = SqliteMemoryEventRepository(str(paths.l1_memory_db_path))
    opts = dict(user_id=CANONICAL_LOCAL_USER, connection_id=owner.connection_id, limit=3)
    before = await run_page(paths, **opts, after_id=0, apply=False)
    assert before["counts"] == {"would_update": 1, "unavailable_revision": 1, "out_of_scope": 1}, before
    assert not await repo.bm25_search("yellow")
    with closing(sqlite3.connect(paths.l1_memory_db_path)) as db, db:
        vectors = db.execute("SELECT * FROM l1_event_embedding_state ORDER BY event_id").fetchall()
    first = await run_page(paths, **opts, after_id=0, apply=True)
    assert first["counts"] == {"updated": 1, "unavailable_revision": 1, "out_of_scope": 1}
    assert first["next_after_id"] == before["next_after_id"] and first["next_after_id"] is not None
    assert [item[0] for item in await repo.bm25_search("adjust yellow chart", strict=True)] == [rows[0][0]]
    assert not await repo.bm25_search("indigo")
    second = await run_page(paths, **opts, after_id=first["next_after_id"], apply=True)
    assert second["counts"] == {"updated": 1, "governed": 1, "private": 1}
    assert second["next_after_id"] is None
    assert [item[0] for item in await repo.bm25_search("indigo")] == [rows[4][0]]
    for term in ("withdrawn", "missing", "erased", "restricted"):
        assert not await repo.bm25_search(term)
    repeat = await run_page(paths, **opts, after_id=0, apply=True)
    assert repeat["counts"]["already_projected"] == 1
    with closing(sqlite3.connect(paths.l1_memory_db_path)) as db, db:
        assert db.execute("SELECT * FROM l1_event_embedding_state ORDER BY event_id").fetchall() == vectors
        assert db.execute("SELECT event_id,content,user_id FROM fact_events ORDER BY id").fetchall() == rows
        assert db.execute("SELECT count(*) FROM l1_events_fts").fetchone()[0] == len(rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("retained", ["calendar"], indirect=True)
async def test_calendar_location_only_for_selected_calendars(retained):
    paths, owner, registry, rows = retained
    page = await run_page(
        paths, user_id=CANONICAL_LOCAL_USER, connection_id=owner.connection_id, after_id=0, limit=100, apply=True,
    )
    assert page["counts"]["updated"] == 2
    assert page["counts"]["out_of_scope"] == 1
    repo = SqliteMemoryEventRepository(str(paths.l1_memory_db_path))
    assert [item[0] for item in await repo.bm25_search("yellow")] == [rows[0][0]]
    assert not await repo.bm25_search("forbidden")
    assert not await repo.bm25_search("withdrawn")


@pytest.mark.asyncio
async def test_maintenance_rechecks_identity_consent_and_storage_before_every_page(retained):
    paths, owner, registry, rows = retained
    opts = dict(user_id=CANONICAL_LOCAL_USER, connection_id=owner.connection_id, limit=10, after_id=0, apply=True)
    assert (await run_page(paths, **{**opts, "user_id": "another"}))["scanned"] == 0
    assert (await run_page(paths, **{**opts, "connection_id": "other"}))["reason"] == "missing_connection"
    packages = paths.config_dir / "plugins" / "index.yaml"
    original = packages.read_text()
    packages.write_text("{}")
    assert (await run_page(paths, **opts))["reason"] == "unverified_consent"
    packages.write_text(original)
    registry.update(owner.connection_id, expected_revision=owner.revision, enabled=False)
    assert (await run_page(paths, **opts))["reason"] == "disabled_connection"
    file = binding_file(paths, "memory_events")
    binding = file.read_or_create()
    binding.active = binding.active.model_copy(update={"kind": "mysql"})
    file.write(binding)
    assert (await run_page(paths, **opts))["reason"] == "unverified_local_owner"
    assert not await SqliteMemoryEventRepository(str(paths.l1_memory_db_path)).bm25_search("yellow")


@pytest.mark.asyncio
async def test_offline_cli_honors_worker_lease_and_exposes_only_counts(retained):
    paths, owner, registry, rows = retained
    command = [
        sys.executable, str(Path(__file__).resolve().parents[3] / "scripts" / "reindex-source-clues.py"),
        "--root", str(paths.base_dir), "--user-id", CANONICAL_LOCAL_USER,
        "--connection-id", owner.connection_id, "--limit", "2", "--apply",
    ]
    with WorkerInstance(paths.base_dir):
        blocked = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert blocked.returncode == 1 and json.loads(blocked.stdout)["reason"] == "offline_lease_unavailable"
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(done.stdout)["counts"] == {"updated": 1, "unavailable_revision": 1}
    assert "yellow" not in done.stdout + done.stderr and owner.connection_id not in done.stdout + done.stderr
    assert await SqliteMemoryEventRepository(str(paths.l1_memory_db_path)).bm25_search("yellow")


@pytest.mark.asyncio
@pytest.mark.parametrize("retained", ["git_activity", "calendar"], indirect=True)
async def test_reopened_search_and_original_show_only_admitted_details(retained):
    from magi.memory.hybrid_retrieval.models import RetrievalQuery
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.retrieval_projection import project_historical_recall

    paths, owner, _, rows = retained
    await run_page(paths, user_id=CANONICAL_LOCAL_USER, connection_id=owner.connection_id,
                   limit=3, after_id=0, apply=True)
    store = build_memory_store(
        memory_db_path=str(paths.memory_db_path), l1_db_path=str(paths.l1_memory_db_path),
        enable_l0=False, enable_l1=True, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    await store.initialize()
    try:
        service = HybridRetrievalService(store)
        for direct_id in [None, rows[0][0]]:
            request = RetrievalQuery(query="adjust yellow chart", user_id=CANONICAL_LOCAL_USER,
                                     read_event_id=direct_id, limit=1)
            payload = await service.query(request)
            recall = project_historical_recall(payload=payload, request=request)
            assert recall.findings[0]["memory_ref"] == rows[0][0]
            statement = recall.findings[0]["statement"]
            assert statement.count("adjust yellow chart") == 1
            assert "forbidden" not in statement and "restricted memo" not in statement
    finally:
        await store.shutdown()
