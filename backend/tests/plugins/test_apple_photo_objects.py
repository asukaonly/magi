"""Run the sibling Apple Photos package in its worker with a synthetic Photos DB."""

from dataclasses import replace
from io import BytesIO
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection
from PIL import Image

from _shared.memory_stores import build_memory_store
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.scheduler_contrib import SourceSchedulerContrib
from magi.awareness.source_forgetting import forget_source_evidence
from magi.awareness.source_objects import SourceObjects
from magi.memory.source_ingestion import SourceEventCommitter
from magi.plugins.discovery import load_plugin_manifest
from magi.plugins.process_runtime import ProcessPluginProxy
from magi.plugins.sources import SourceRegistry
from magi.timeline.service import TimelineService


_DEFAULT_REPO = Path(__file__).resolve().parents[4] / "magi-plugins"
_FAKE_PHOTOS = """
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

class PhotosDB:
    def __init__(self, library):
        self.folder = Path(library)
    def photos(self, *, uuid=None, **kwargs):
        if uuid is not None:
            assert uuid == ["PRIVATE-UUID"]
        return [SimpleNamespace(
            uuid="PRIVATE-UUID", path=str(self.folder / "asset.jpg"), latitude=31.2, longitude=121.4,
            date=datetime.fromtimestamp(1710000000, timezone.utc),
            hidden=(self.folder / "hidden").exists(),
        )]
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Photos is macOS only")
@pytest.mark.asyncio
async def test_apple_photos_worker_ingestion_to_timeline_and_forgetting(tmp_path):
    repo = Path(os.environ.get("MAGI_PLUGINS_REPO", _DEFAULT_REPO))
    if not (repo / "plugins/apple-photos").exists():
        pytest.skip("Sibling photo package not checked out")
    for package in ("apple-photos", "photo_library_core"):
        shutil.copytree(
            repo / "plugins" / package, tmp_path / package,
            ignore=shutil.ignore_patterns(".deps", "__pycache__", ".pytest_cache"),
        )
    deps = tmp_path / "apple-photos/.deps"
    deps.mkdir()
    (deps / "osxphotos.py").write_text(_FAKE_PHOTOS)
    library = tmp_path / "Test.photoslibrary"
    library.mkdir()
    file = library / "asset.jpg"
    # Keep a multi-megabyte worker payload while providing a decodable original.
    photo = BytesIO()
    Image.new("RGB", (1200, 900)).save(photo, format="JPEG")
    data = photo.getvalue() + b"x" * 3200000
    file.write_bytes(data)
    manifest = load_plugin_manifest(tmp_path / "apple-photos/plugin.toml", source="external")
    kind = "photo_library_apple_photos"
    connection = PluginConnection(
        connection_id="photos", plugin_id="apple-photos", display_name="Photos", enabled=True,
        settings={"sources": {kind: {
            "enabled": True, "photos_library_path": str(library), "initial_sync_policy": "full",
            "analysis_features": [],
        }}},
    )
    context = PluginContext(connection, tmp_path / "state", tmp_path / "resources", Mock())
    owner = ProcessPluginProxy(manifest, connection, context, dependency_paths=[tmp_path / "photo_library_core"])
    memory = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"), l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False, enable_l1=True, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    try:
        await memory.initialize()
        source_id, source, spec = owner.get_sources()[0]
        registry = SourceRegistry()
        registry.register("apple-photos", source_id, source, replace(spec, metadata={
            **spec.metadata, "connection_id": "photos", "local_source_id": source_id,
        }))
        gateway = SourceIngestionGateway(
            event_bus=SimpleNamespace(publish=AsyncMock(return_value=True)),
            memory_committer=SourceEventCommitter(unified_memory=memory),
        )
        manager = Mock()
        manager.connection_store.get.return_value = connection
        manager.connection_store.collector_binding.return_value = None
        manager.get_package.return_value = SimpleNamespace(manifest=manifest)
        contrib = SourceSchedulerContrib(
            scheduler_service=Mock(), source_registry=registry, plugin_manager=manager,
            runtime_paths=SimpleNamespace(runtime_dir=tmp_path), get_config=lambda: None, ingestion_gateway=gateway,
        )
        objects = SourceObjects(registry, manager.connection_store, contrib.source_store)
        contrib.source_store.on_object_release = objects.release
        await contrib._run_source_sync(
            schedule_id="manual", target_key=f"photos:{kind}", source_type=kind, manual=True,
            target_state=SimpleNamespace(last_cursor=None, last_success_at=None), sync_payload={"connection_id": "photos"},
        )
        event, = await memory.l1.query_events(source_filters=[kind], limit=10)
        assert str(file) not in str(event)
        projection = event["metadata_json"]["projection"]
        assert projection["recall"]["label_en"] == "Photos"
        # The rendered title also carries the action prefix. The package
        # contributes only the original title to searchable details.
        detail, = projection["source_details"]
        assert detail and event["metadata_json"]["activity_snapshot"]["title"].endswith(detail)
        service = TimelineService(memory, source_objects=objects)
        view = await service.get_viewport(scale="day", start=1709999000, end=1710001000, focus="self")
        ref = view["cover"]["asset_ref"]
        assert ref.startswith("source-object://") and "PRIVATE-UUID" not in ref
        assert await service.serve_asset(asset_ref=ref) == (data, "image/jpeg")
        thumb = f"thumbnail://640/{ref}"
        preview = await service.serve_asset(asset_ref=thumb)
        assert preview and preview[1] == "image/jpeg" and len(preview[0]) < len(data)
        with Image.open(BytesIO(preview[0])) as rendered:
            assert rendered.size == (640, 480)
        (library / "hidden").touch()
        assert await service.serve_asset(asset_ref=ref) is None
        assert await service.serve_asset(asset_ref=thumb) is None
        (library / "hidden").unlink()
        assert await service.serve_asset(asset_ref=thumb) == preview
        await forget_source_evidence(contrib.source_store, [event["event_id"]], set())
        assert await service.serve_asset(asset_ref=ref) is None
        assert await service.serve_asset(asset_ref=thumb) is None
        assert file.read_bytes() == data
    finally:
        await owner.shutdown()
        await memory.shutdown()
