from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection
from magi_plugin_sdk.sources import SourceRecall, SourceSpec

from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.source_base import Source
from magi.awareness.source_store import source_object_identity
from magi.memory.source_event_governance import source_revision_identity
from magi.awareness.source_output import (
    ActivityFacet,
    ContentBlock,
    SourceActivity,
    SourceMemoryPolicy,
    SourceNarration,
    SourceOutputMetadata,
)
from magi.config import AppConfig
from magi.events.in_memory_backend import InMemoryMessageBusBackend
from _shared.memory_stores import build_memory_store
from magi.memory.source_ingestion import SourceEventCommitter
from magi.timeline.handler import build_timeline_handler


class _FakePhotoLibrarySource(Source):
    source_id = "timeline.photo_library"
    source_type = "photo_library"
    memory_policy = SourceMemoryPolicy(
        retention_class="compressible",
        cognition_eligible=True,
        importance_bias=0.6,
    )

    async def build_output(self, payload):
        source_item_id = str(payload["source_item_id"])
        summary = str(payload["summary"])
        return self._build_output(
            recall=SourceRecall(include_title=True),
            source_item_id=source_item_id,
            activity=SourceActivity(
                source=ActivityFacet(
                    code="photo_library",
                    i18n_key="activity.source.photo_library",
                    fallback="Photo Library",
                ),
                action=ActivityFacet(
                    code="capture",
                    i18n_key="activity.action.capture",
                    fallback="Captured",
                ),
            ),
            narration=SourceNarration(body=summary, title=str(payload["title"])),
            occurred_at=float(payload["timestamp"]),
            content_blocks=[ContentBlock(kind="text", value=summary)],
            tags=["photo_library"],
            domain_payload={"media_object": {"kind": "image", "role": "photo"}},
        )

    async def extract_metadata(self, payload):
        return SourceOutputMetadata(
            entities=[],
            tags=["photo_library"],
            relation_candidates=list(payload.get("relation_candidates", [])),
        )


class _FakeSourceRegistry:
    def __init__(self, tmp_path: Path) -> None:
        connection = PluginConnection(
            connection_id="photos-main", plugin_id="photo-library", display_name="Photos",
            enabled=True,
        )
        context = PluginContext(connection, tmp_path / "state", tmp_path / "resources", Mock())
        context.state_dir.mkdir(parents=True)
        context.resources_dir.mkdir(parents=True)
        self.source = _FakePhotoLibrarySource()
        self.source.bind_plugin_context(connection=connection, context=context)

    def resolve_source(self, source_type: str, *, connection_id: str):
        if source_type != "photo_library" or connection_id != "photos-main":
            return None
        return (
            "photo-library",
            "timeline.photo_library",
            self.source,
            SourceSpec(
                source_id="timeline.photo_library",
                display_name="Photos",
                domain="timeline",
                metadata={"default_settings": {"enabled": True, "edge_whitelist": ["LIKES"]}},
            ),
        )


class _FakePluginManager:
    def get_package(self, plugin_id: str):
        if plugin_id != "photo-library":
            return None
        return SimpleNamespace(manifest=SimpleNamespace(version="0.2.0"))


@pytest.mark.asyncio
async def test_photo_retry_commits_one_event_with_governed_relation_candidates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve retries through the real source store and inspect persisted evidence."""
    monkeypatch.setattr(
        "magi.timeline.handler.get_runtime_paths",
        lambda: SimpleNamespace(runtime_dir=tmp_path),
    )
    memory = build_memory_store(
        persist_dir=str(tmp_path), enable_l0=False, enable_l3=False, enable_l4=False,
    )
    await memory.initialize(start_workers=False)
    bus = InMemoryMessageBusBackend()
    await bus.start()
    bus.bind_memory_operation_epoch(memory.memory_operation_epoch)

    gateway = SourceIngestionGateway(
        event_bus=bus,
        memory_committer=SourceEventCommitter(unified_memory=memory),
    )
    handler = build_timeline_handler(
        AppConfig(),
        memory,
        source_registry=_FakeSourceRegistry(tmp_path),
        plugin_manager=_FakePluginManager(),
        ingestion_gateway=gateway,
    )

    try:
        request = {
            "target_task_agent_id": "timeline-main",
            "connection_id": "photos-main",
            "source_type": "photo_library",
            "source_change": {
                "object_id": "photo-1",
                "version": "v1",
                "occurred_at": 1710000000.0,
                "payload": {
                    "source_item_id": "photo-1",
                    "title": "Asuka photo",
                    "summary": "I still like Asuka best.",
                    "timestamp": 1710000000.0,
                    "relation_candidates": [
                        {
                            "subject_id": "user:self",
                            "subject_type": "user",
                            "predicate": "LIKES",
                            "object_id": "person:asuka",
                            "object_type": "person",
                            "confidence": 0.91,
                        }
                    ],
                },
            },
        }
        result = await handler(request)
        assert await handler(request) == result
        assert await memory.l1.count_events() == 1
        stored = await memory.l1.get_event(result["event_id"])
        assert await memory.l2.find_edges_by_event_ids([result["event_id"]]) == []
    finally:
        await bus.stop()
        await memory.shutdown()

    assert result["handled"] is True
    assert result["source_type"] == "photo_library"
    assert stored is not None
    assert result["event_id"] == stored["event_id"]
    assert result["connection_id"] == "photos-main"
    metadata = stored["metadata_json"]
    assert metadata["source_id"] == "timeline.photo_library"
    assert metadata["source_connection_id"] == "photos-main"
    assert stored["idempotency_key"] == source_revision_identity(stored["source_item_id"], "v1")
    assert stored["idempotency_key"] != metadata["source_evidence_ref"]["resource_id"]
    assert stored["source_item_id"] == source_object_identity(
        "photos-main", "timeline.photo_library", "photo-1"
    )
    provenance = metadata["activity_snapshot"]["provenance"]
    assert provenance["source_id"] == "timeline.photo_library"
    assert provenance["source_connection_id"] == "photos-main"
    assert stored["source"] == "photo_library"
    # Personal history can find a photo by the source title even when the
    # narration omits it. Preserve the activity prefix and the full body.
    assert stored["content"].splitlines() == [
        "Photo Library Captured I still like Asuka best.",
        "Asuka photo",
    ]
    assert metadata["projection"]["source_details"] == ["Asuka photo"]
    hints = metadata.get("structured_graph_hints") or []
    assert len(hints) == 1
    assert hints[0]["predicate"] == "LIKES"
    assert hints[0]["object_ref"] == "person:asuka"
    assert hints[0]["origin_mode"] == "source_structured"
