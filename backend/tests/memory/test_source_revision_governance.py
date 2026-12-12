"""End-to-end replay and evidence cleanup across source and memory stores."""

from __future__ import annotations

from functools import partial
import sqlite3
import zipfile

import pytest
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch

from _shared.memory_stores import build_memory_store
from magi.awareness.source_forgetting import forget_source_evidence
from magi.awareness.source_store import SourceStore, source_object_identity
from magi.memory.l3.models import L3Candidate
from magi.memory.portability.backup import build_memory_backup
from magi.memory.portability.crypto import decrypt_backup_payload
from magi.memory.portability.errors import MemoryPortabilityError
from magi.memory.portability.storage import create_memory_snapshot, discard_snapshot
from magi.utils.runtime import RuntimePaths
from magi.memory.event_contracts import IngestTarget, MemoryDomain, MemoryEvent, RetentionClass, TomDepth
from magi.memory.source_event_governance import source_revision_identity
from magi.memory.source_ingestion import SourceEventCommitter
from magi.memory.unified_store import MemoryStoreTuning


def _store(tmp_path):
    paths = RuntimePaths(tmp_path / "runtime")
    return build_memory_store(
        persist_dir=str(paths.memory_dir),
        l1_db_path=str(paths.l1_memory_db_path),
        memory_db_path=str(paths.memory_db_path),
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


async def _forget_first(store):
    scope = {"source_name": "notes", "connection_id": "first"}
    preview = await store.preview_source_memory(**scope)
    return await store.forget_source_memory(**scope, preview_token=preview.preview_token)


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
            await _forget_first(store)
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


@pytest.mark.asyncio
async def test_source_cleanup_resumes_and_scrubs_online_and_future_vault_copies(tmp_path):
    paths = RuntimePaths(tmp_path / "runtime")
    sources = SourceStore(paths.runtime_dir / "plugin_sources.db")
    store = _store(tmp_path)
    await store.initialize(start_workers=False)
    for connection in ("first", "other"):
        owner = PluginConnection(connection_id=connection, plugin_id="notes", display_name="Notes", enabled=True)
        checkpoint = await sources.checkpoint(owner, "notes", "notes")
        item = SourceChange(object_id="object-name", version="v1", payload={"title": f"private-note-{connection}"})
        pending = await sources.stage_batch(owner, checkpoint, SourceChangeBatch(changes=[item]))
        await store.l1.store(_event(connection, connection=connection))
        await sources.record_receipt(pending, item, event_id=connection, outcome="persisted")
        await sources.accept_batch(owner, pending)
    for category, ids in (("day", ["first"]), ("week", ["first", "other"])):
        await store.l3.upsert_candidate(
            candidate=L3Candidate(content="private-note-first", source_event_ids=ids, summary_category=category),
            summary_overrides={
                "period_start": 1_760_000_000.0, "period_end": 1_760_086_400.0,
                "key_topics": ["private-note-first"], "essence_prose": "private-note-first",
            },
        )

    async def unavailable(event_ids, revision_keys):
        raise RuntimeError("source journal busy")

    store.external_source_cleanup = unavailable
    try:
        with pytest.raises(RuntimeError, match="source journal busy"):
            await _forget_first(store)
        assert await store.l1.get_active_event("first") is None
        for vault in (True, False):
            with pytest.raises(MemoryPortabilityError) as blocked:
                await create_memory_snapshot(
                    runtime_paths=paths, archive_dir=paths.memory_dir / "archive", unified_memory=store,
                    include_l0=False, include_vault=vault,
                )
            assert blocked.value.code == "operation_in_progress"
            assert not list(paths.memory_portability_dir.glob("snapshot-*"))
    finally:
        await store.shutdown()

    reopened = _store(tmp_path)
    reopened.external_source_cleanup = partial(forget_source_evidence, sources)
    await reopened.initialize(start_workers=False)
    try:
        assert await reopened.l1.get_event("first") is None
        assert (await reopened.l1.get_active_event("other"))["content"] == "private-note-other"
        with sqlite3.connect(sources.db_path) as journal:
            assert journal.execute("SELECT connection_id FROM source_resources").fetchall() == [("other",)]
            assert journal.execute("SELECT connection_id FROM source_versions").fetchall() == [("other",)]
        with sqlite3.connect(paths.memory_db_path) as memory:
            assert sorted(memory.execute("SELECT derivation_state, content, key_topics, essence_prose FROM summaries")) == [
                ("retired", "", None, None), ("stale", "", None, None),
            ]
        snapshot = await create_memory_snapshot(
            runtime_paths=paths, archive_dir=paths.memory_dir / "archive", unified_memory=reopened, include_l0=False,
        )
        try:
            output, _ = build_memory_backup(
                snapshot=snapshot, output_directory=tmp_path, encryption="password", password="synthetic-password",
            )
            payload_path = tmp_path / "vault.zip"
            decrypt_backup_payload(output, payload_path, "synthetic-password")
            with zipfile.ZipFile(payload_path) as archive:
                assert not any("plugin_sources.db" in name for name in archive.namelist())
                for name in ("l1_events.db", "memory.db"):
                    packaged = tmp_path / name
                    packaged.write_bytes(archive.read(f"databases/{name}"))
                    with sqlite3.connect(packaged) as db:
                        contents = "\n".join(db.iterdump())
                        assert "private-note-first" not in contents
                        if name == "l1_events.db":
                            assert "private-note-other" in contents
        finally:
            discard_snapshot(snapshot)
    finally:
        await reopened.shutdown()


@pytest.mark.asyncio
async def test_pending_withdrawal_preserves_siblings_progress_and_shared_assets(tmp_path):
    store = SourceStore(tmp_path / "sources.db")
    owner = PluginConnection(connection_id="first", plugin_id="notes", display_name="Notes", enabled=True)
    checkpoint = await store.checkpoint(owner, "notes", "notes")
    shared = await store.register_resource(owner, b"shared", media_type="text/plain")
    private = await store.register_resource(owner, b"private", media_type="text/plain")
    a = SourceChange(object_id="a", version="v1", payload={"title": "private"}, resources=[shared, private])
    b = SourceChange(object_id="b", version="v1", payload={"title": "visible"}, resources=[shared])
    batch = SourceChangeBatch(changes=[a, b], next_cursor="p1")
    pending = await store.stage_batch(owner, checkpoint, batch)
    await store.record_receipt(pending, a, event_id="gone", outcome="persisted")
    await forget_source_evidence(store, ["gone"], set())
    await forget_source_evidence(store, ["gone"], set())
    reloaded = await store.pending(checkpoint)
    assert reloaded.batch.changes == [b]
    assert await store.read_resource(owner, shared) == b"shared"
    with pytest.raises(PermissionError):
        await store.read_resource(owner, private)
    await store.record_receipt(reloaded, b, event_id="kept", outcome="persisted")
    assert (await store.accept_batch(owner, reloaded)).cursor == "p1"


@pytest.mark.asyncio
async def test_upgrade_redacts_prior_deletions_from_l1_or_journal_and_retries(tmp_path):
    from _shared.memory_stores import build_l1_store
    from magi.awareness.source_forgetting import source_evidence_revisions
    from magi.db.runner import run_upgrade_database

    paths = RuntimePaths(tmp_path / "runtime")
    run_upgrade_database("memory_shared", paths.memory_db_path, revision="v66_promotion_counter")
    l1 = build_l1_store(db_path=str(paths.l1_memory_db_path), vector_enabled=False)
    await l1.initialize(start_workers=False)
    single = _event("first", key="evidence:original")
    kept = _event("kept", connection="third", key="evidence:kept")
    try:
        await l1.store(single)
        await l1.store(kept)
        await l1.mark_deleted(single.event_id)
    finally:
        await l1.shutdown()

    sources = SourceStore(paths.runtime_dir / "plugin_sources.db")
    owner = PluginConnection(connection_id="second", plugin_id="notes", display_name="Notes", enabled=True)
    checkpoint = await sources.checkpoint(owner, "notes", "notes")
    change = SourceChange(object_id="object-name", version="v1", payload={"title": "journal only"})
    pending = await sources.stage_batch(owner, checkpoint, SourceChangeBatch(changes=[change]))
    await sources.record_receipt(pending, change, event_id="second", outcome="persisted")
    await sources.accept_batch(owner, pending)

    with sqlite3.connect(paths.memory_db_path) as db:
        db.executemany(
            """
            INSERT INTO summaries(
                summary_id, summary_type, summary_category, period_start, period_end,
                content, source_event_ids, source_event_count, derivation_state, created_at, updated_at
            ) VALUES (?, ?, 'day', 1, 2, 'old text', ?, ?, ?, 1, 1)
            """,
            [
                ("mixed", "temporal", '["kept"]', 1, "stale"),
                ("gone", "temporal", "[]", 0, "retired"),
                ("rebuild", "insight", '["kept"]', 1, "stale"),
            ],
        )
        for event_id, selector, ref_type in (
            ("first", "known_events", "source_item"),
            ("second", "source_records", "exact_event"),
            ("kept", "known_events", "source_item"),
        ):
            db.execute(
                """
                INSERT INTO memory_forget_operations(
                    operation_id, selector_kind, selector_hash, selector_json, reason, status, phase, created_at, updated_at
                ) VALUES (?, ?, 'hash', '{}', 'withdrawn', 'completed', 'completed', 1, 1)
                """, (event_id, selector),
            )
            db.execute(
                """INSERT INTO memory_forget_operation_refs VALUES (?, ?, 'barrier', ?, 'previous-hash', 1)""",
                (event_id, event_id, ref_type),
            )
            if event_id != "kept":
                db.execute(
                    "INSERT INTO memory_source_event_tombstones(event_id, reason, created_at) VALUES (?, 'withdrawn', 1)",
                    (event_id,),
                )
    run_upgrade_database("memory_shared", paths.memory_db_path)

    async def interrupted(event_ids, revision_keys):
        assert event_ids == ["first", "second"]
        raise RuntimeError("cleanup interrupted")

    derivative_attempts = []

    async def remove_citations(event_ids):
        derivative_attempts.append(event_ids)

    def open_store(cleanup):
        store = _store(tmp_path)
        store.external_derivation_cleanup = remove_citations
        store.external_source_revisions = partial(source_evidence_revisions, sources)
        store.external_source_cleanup = cleanup
        return store

    failing = open_store(interrupted)
    try:
        with pytest.raises(RuntimeError, match="cleanup interrupted"):
            await failing.initialize(start_workers=False)
        with sqlite3.connect(paths.memory_db_path) as db:
            assert db.execute("SELECT COUNT(*) FROM memory_pending_source_redactions").fetchone() == (2,)
            assert dict(db.execute("SELECT summary_id, content FROM summaries")) == {
                "mixed": "", "gone": "", "rebuild": "old text",
            }
    finally:
        await failing.shutdown()

    repaired = open_store(partial(forget_source_evidence, sources))
    await repaired.initialize(start_workers=False)
    try:
        assert derivative_attempts == [["first", "second"], ["first", "second"]]
        assert await repaired.l1.get_event("first") is None
        assert await repaired.l1.get_event("kept") is not None
        assert await source_evidence_revisions(sources, ["second"]) == []
        with sqlite3.connect(paths.memory_db_path) as db:
            assert db.execute("SELECT COUNT(*) FROM memory_pending_source_redactions").fetchone() == (0,)
        bulk = source_object_identity("second", "notes", "object-name")
        original = single.source_item_id
        assert await SourceEventCommitter(unified_memory=repaired).blocked_source_revisions([
            (item, version) for item in (original, bulk, kept.source_item_id) for version in ("v1", "v2")
        ]) == {(original, "v1"), (original, "v2"), (bulk, "v1")}
    finally:
        await repaired.shutdown()


@pytest.mark.asyncio
async def test_source_confirmation_rechecks_membership_expiry_and_resumes_only_confirmed_ids(tmp_path, monkeypatch):
    from magi.memory.forgetting import source_review

    scope = {"source_name": "notes", "connection_id": "first"}
    store = _store(tmp_path)
    await store.initialize(start_workers=False)
    try:
        await store.l1.store(_event("first"))
        old = await store.preview_source_memory(**scope)
        await store.l1.store(_event("second", version="v2"))
        with pytest.raises(source_review.SourcePreviewConflict):
            await store.forget_source_memory(**scope, preview_token=old.preview_token)

        with monkeypatch.context() as patch:
            patch.setattr(source_review, "_PREVIEW_LIFETIME_SECONDS", -1)
            expired = await store.preview_source_memory(**scope)
            with pytest.raises(source_review.SourcePreviewConflict):
                await store.forget_source_memory(**scope, preview_token=expired.preview_token)
        with sqlite3.connect(store.memory_db_path) as db:
            assert db.execute("SELECT COUNT(*) FROM memory_forget_operations").fetchone() == (0,)

        approved = await store.preview_source_memory(**scope)
        assert approved.record_count == 2
        await store.l1.store(_event("unrelated", connection="other"))

        async def interrupted(operation_id):
            raise RuntimeError("shutdown after confirmation")

        monkeypatch.setattr(store._durable_forget_runner, "execute_prepared", interrupted)
        with pytest.raises(RuntimeError, match="shutdown after confirmation"):
            await store.forget_source_memory(**scope, preview_token=approved.preview_token)
        await store.l1.store(_event("arrived-after-confirmation", version="v3"))
    finally:
        await store.shutdown()

    reopened = _store(tmp_path)
    await reopened.initialize(start_workers=False)
    try:
        assert await reopened.l1.get_event("first") is None
        assert await reopened.l1.get_event("second") is None
        assert await reopened.l1.get_active_event("unrelated")
        assert await reopened.l1.get_active_event("arrived-after-confirmation")
    finally:
        await reopened.shutdown()


@pytest.mark.asyncio
async def test_archive_only_withdrawal_recovers_revision_before_erasing_cold_record(tmp_path):
    store = _store(tmp_path)
    await store.initialize(start_workers=False)
    try:
        original = _event("cold", key="evidence:forgotten-handle")
        await store.l1.store(original)
        await store._archive_l1_event(await store.l1.get_active_event("cold"), archived_at=1_760_100_000)
        await store.l1.mark_deleted("cold")
        assert await store.l1.purge_deleted_events(["cold"]) == 1
        result = await _forget_first(store)
        assert result["archived_events_deleted"] == 1
        committer = SourceEventCommitter(unified_memory=store)
        item = original.source_item_id
        assert await committer.blocked_source_revisions([(item, "v1"), (item, "v2")]) == {(item, "v1")}
        assert (await store.ingest_event(_event("same")))["skip_reason"] == "source_event_forgotten"
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_withdrawal_during_receipt_gap_erases_pending_diagnostics_and_scope(tmp_path):
    from magi_plugin_sdk.runtime import SourceCoverage, SourceCoverageScope

    sources = SourceStore(tmp_path / "plugin_sources.db")
    owner = PluginConnection(connection_id="first", plugin_id="notes", display_name="Notes", enabled=True)
    checkpoint = await sources.checkpoint(owner, "notes", "notes")
    scope = SourceCoverageScope(object_ids=["object-name"], query="private-marker", containers=["private-marker"])
    coverage = SourceCoverage(scope=scope, checked_at=1, completeness="complete")
    preexisting = await sources.stage_batch(owner, checkpoint, SourceChangeBatch(coverage=coverage))
    checkpoint = await sources.accept_batch(owner, preexisting)
    a = SourceChange(object_id="object-name", version="v1", payload={"title": "private-marker"})
    b = SourceChange(object_id="object-name", version="v2", payload={"title": "retained"})
    await sources.stage_batch(owner, checkpoint, SourceChangeBatch(
        changes=[a, b], stats={"snippet": "private-marker"}, coverage=coverage, next_cursor="next",
    ))
    memory = _store(tmp_path)
    memory.external_source_cleanup = partial(forget_source_evidence, sources)
    await memory.initialize(start_workers=False)
    try:
        await memory.l1.store(_event("first"))
        await _forget_first(memory)
        pending = await sources.pending(checkpoint)
        assert pending.batch.changes == [b]
        with sqlite3.connect(sources.db_path) as journal:
            assert "private-marker" not in journal.execute("SELECT body FROM source_batches").fetchone()[0]
            assert "private-marker" not in journal.execute("SELECT coverage_json FROM source_coverage").fetchone()[0]
            assert journal.execute("SELECT version FROM source_versions").fetchall() == [("v2",)]
            assert journal.execute("SELECT content FROM source_resources").fetchall() == [(b'{"title":"retained"}',)]
        await sources.record_receipt(pending, b, event_id="next-event", outcome="persisted")
        assert (await sources.accept_batch(owner, pending)).cursor == "next"
        assert (await sources.coverage(owner, "notes")).completeness == "partial"
    finally:
        await memory.shutdown()
