"""End-to-end replay and evidence cleanup across source and memory stores."""

from __future__ import annotations

import pytest

from _shared.memory_stores import build_memory_store
from magi.awareness.source_store import source_object_identity
from magi.memory.event_contracts import IngestTarget, MemoryDomain, MemoryEvent, RetentionClass, TomDepth
from magi.memory.source_event_governance import source_revision_identity
from magi.memory.source_ingestion import SourceEventCommitter
from magi.memory.unified_store import MemoryStoreTuning


def _store(tmp_path):
    return build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"),
        enable_l2=False, enable_l4=False, enable_l0=False,
        tuning=MemoryStoreTuning(
            enable_l1_vectors=False, enable_l3_vectors=False,
            enable_l3_llm_summary=False, async_embeddings=False,
        ),
    )


def _event(event_id, *, connection="first", version="v1", key=None):
    item = source_object_identity(connection, "notes", "object-name")
    return MemoryEvent(
        event_id=event_id, correlation_id=event_id, timestamp=1_760_000_100.0, created_at=1_760_000_100.0,
        event_type="SOURCE_EVENT", source="notes", source_item_id=item, memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
        ingest_target=IngestTarget.L1_ONLY, cognition_eligible=False, tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.COMPRESSIBLE, session_id=None, turn_id=None, user_id="local_user", task_id=None,
        content=f"private-note-{event_id}", author_type="external", content_type="observation", importance_score=0.5,
        level=1, metadata_json={"source_connection_id": connection, "source_object_version": version},
        idempotency_key=key or source_revision_identity(item, version),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("single", [False, True])
@pytest.mark.parametrize("prior_key", [None, "evidence:unavailable"])
async def test_barriers_before_and_after_collection_survive_restart(tmp_path, single, prior_key):
    store = _store(tmp_path)
    await store.initialize(start_workers=False)
    event = _event("first", key=prior_key)
    try:
        await store.l1.store(event)
        if single:
            await store.forget_known_source_events(["first"], reason="test_source_delete")
        else:
            await store.forget_source_memory(source_name="notes", connection_id="first")
    finally:
        await store.shutdown()

    reopened = _store(tmp_path)
    await reopened.initialize(start_workers=False)
    try:
        committer = SourceEventCommitter(unified_memory=reopened)
        original = (event.source_item_id, "v1")
        updated = (event.source_item_id, "v2")
        other = (_event("other", connection="other").source_item_id, "v1")
        blocked = await committer.blocked_source_revisions([original, updated, other])
        assert blocked == ({original, updated} if single else {original})
        assert (await reopened.ingest_event(_event("replay")))["skip_reason"] == "source_event_forgotten"
        assert (await reopened.ingest_event(_event("changed", version="v2")))["l1_written"] is (not single)
        assert (await reopened.ingest_event(_event("other", connection="other")))["l1_written"]
    finally:
        await reopened.shutdown()
