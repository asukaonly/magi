"""Production scheduler-to-L1 coverage for connection-scoped source batches."""

from __future__ import annotations

import threading
from pathlib import Path
from _shared.memory_stores import build_memory_store

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import Source, SourceOutputMetadata, SourceSpec

from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.awareness.scheduler_contrib import SourceSchedulerContrib
from magi.awareness.source_store import source_object_identity
from magi.core.sqlite import sqlite_connection_async
from magi.memory.source_ingestion import SourceEventCommitter


class NotesSource(Source):
    source_id = "notes.source"
    source_type = "notes"
    supports_pull_sync = True
    update_key_fields = ("id",)

    def __init__(self, owner, tmp_path):
        super().__init__()
        context = PluginContext(owner, tmp_path / owner.connection_id / "state", tmp_path / owner.connection_id / "resources", Mock())
        context.state_dir.mkdir(parents=True)
        context.resources_dir.mkdir(parents=True)
        self.bind_plugin_context(connection=owner, context=context)
        self.collect_count = 0
        self.fail_object = None
        self.batch = SourceChangeBatch(changes=[
            SourceChange(object_id="one", version="v1", payload={"id": "one", "text": "First note"}),
            SourceChange(object_id="two", version="v1", payload={"id": "two", "text": "Second note"}),
        ], next_cursor="opaque:1")

    async def collect_items(self, context):
        assert context.connection_id == self.connection.connection_id
        assert context.source_type == "notes"
        assert context.runtime_paths.plugin_cache_dir("notes") == self.context.state_dir
        self.collect_count += 1
        return self.batch

    async def build_output(self, item):
        if item["id"] == self.fail_object:
            raise RuntimeError("Transient source enrichment failed")
        return self._build_output(
            source_item_id=item["id"],
            activity=self._build_activity(
                source=self._build_activity_facet(code="notes", i18n_key="notes", fallback="Notes"),
                action=self._build_activity_facet(code="write", i18n_key="write", fallback="Wrote"),
                qualifiers={"count": 2},
            ),
            narration=self._build_narration(body=item["text"]),
            domain_payload={"source_connection_id": "forged", "author_hint": "user"},
        )

    async def extract_metadata(self, item):
        return SourceOutputMetadata(tags=["notes"], fact_hints=[{
            "fact_kind": "interaction", "predicate": "WROTE", "evidence": {"text": item["text"]}
        }])


def owner(name="account-a"):
    return PluginConnection(connection_id=name, plugin_id="notes", display_name=name, enabled=True)


async def setup_runtime(tmp_path, sources):
    memory = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"), l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False, enable_l1=True, enable_l2=False, enable_l3=False, enable_l4=False,
    )
    await memory.initialize()
    bus = SimpleNamespace(publish=AsyncMock(return_value=True))
    gateway = SourceIngestionGateway(event_bus=bus, memory_committer=SourceEventCommitter(unified_memory=memory))
    registry = Mock()
    registry.resolve_source.side_effect = lambda source_type, connection_id: (
        "notes", "notes.source", sources[connection_id], SourceSpec(source_id="notes.source", display_name="Notes")
    )
    manager = Mock()
    manager.connection_store.get.side_effect = lambda cid: sources[cid].connection
    manager.connection_store.collector_binding.return_value = None
    manager.get_package.return_value = SimpleNamespace(manifest=SimpleNamespace(version="0.2.0"))
    contrib = SourceSchedulerContrib(
        scheduler_service=Mock(), source_registry=registry, plugin_manager=manager,
        runtime_paths=SimpleNamespace(runtime_dir=tmp_path), get_config=lambda: None, ingestion_gateway=gateway,
    )
    return memory, contrib, bus


async def sync(contrib, connection_id="account-a", scheduler_cursor=None):
    return await contrib._run_source_sync(
        schedule_id="manual", target_key=f"{connection_id}:notes", source_type="notes", manual=True,
        target_state=SimpleNamespace(last_cursor=scheduler_cursor, last_success_at=None),
        sync_payload={"connection_id": connection_id},
    )


async def events(memory):
    async with sqlite_connection_async(memory.l1_db_path) as db:
        rows = await db.execute_fetchall("SELECT * FROM fact_events ORDER BY source_item_id, idempotency_key")
        return [dict(row) for row in rows]


@pytest.mark.asyncio
@pytest.mark.parametrize("enriched", [False, True])
async def test_scheduler_commits_real_l1_and_connection_identity_without_changing_source_type(
    tmp_path, enriched
):
    sources = {name: NotesSource(owner(name), tmp_path) for name in ("account-a", "account-b")}
    if not enriched:
        for source in sources.values():
            source.extract_metadata = Source.extract_metadata.__get__(source, NotesSource)
    memory, contrib, bus = await setup_runtime(tmp_path, sources)
    try:
        await sync(contrib, "account-a")
        await sync(contrib, "account-b")
        stored = await events(memory)
        assert len(stored) == 4
        assert {row["source"] for row in stored} == {"notes"}
        assert len({row["idempotency_key"] for row in stored}) == 4
        assert source_object_identity("account-a", "notes.source", "one") in {
            row["source_item_id"] for row in stored
        }
        emitted = bus.publish.await_args_list[0].args[0].data
        assert emitted.output_dict["domain_payload"]["source_connection_id"] == "account-a"
        assert emitted.output_dict["domain_payload"]["projection_rule_revision"] == "0.2.0"
        if enriched:
            assert emitted.metadata_dict["fact_hints"][0]["predicate"] == "WROTE"
        else:
            assert emitted.metadata_dict == {
                "entities": [],
                "tags": [],
                "fact_hints": [],
                "relation_candidates": [],
            }
        assert emitted.output_dict["narration"]["body"] == "First note"
        assert emitted.output_dict["source_type"] == "notes"
        assert emitted.policy_dict["ingest_target"] == "l1_only"
        from magi.memory.event_contracts import MemoryDomain, RetentionClass

        assert {
            (
                row["memory_domain"],
                row["retention_class"],
                row["cognition_eligible"],
                row["importance_score"],
            )
            for row in stored
        } == {(int(MemoryDomain.EXTERNAL_ACTIVITY), int(RetentionClass.COMPRESSIBLE), 1, 0.5)}
        assert all("note" in row["content"] for row in stored)
        assert emitted.output_dict["activity"]["qualifiers"]["count"] == 2
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_partial_failure_retries_original_batch_before_advancing_cursor(tmp_path):
    source = NotesSource(owner(), tmp_path)
    source.fail_object = "two"
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        with pytest.raises(RuntimeError, match="Transient"):
            await sync(contrib)
        checkpoint = await contrib.source_store.checkpoint(owner(), "notes.source", "notes")
        assert checkpoint.cursor is None
        assert len(await events(memory)) == 1
        source.fail_object = None
        source.batch = SourceChangeBatch(changes=[], next_cursor="must-not-collect")
        result = await sync(contrib, scheduler_cursor="stale-scheduler-cache")
        assert result.next_cursor == "opaque:1"
        assert source.collect_count == 1
        assert len(await events(memory)) == 2
        assert await contrib.source_store.pending(await contrib.source_store.checkpoint(owner(), "notes.source", "notes")) is None
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_new_object_revision_reaches_l1_and_deletion_does_not_forget_history(tmp_path):
    source = NotesSource(owner(), tmp_path)
    source.batch = SourceChangeBatch(changes=[source.batch.changes[0]], next_cursor="one")
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        await sync(contrib)
        source.batch = SourceChangeBatch(changes=[SourceChange(object_id="one", version="v2", payload={"id": "one", "text": "Revised note"})], next_cursor="two")
        await sync(contrib)
        assert len(await events(memory)) == 2
        source.batch = SourceChangeBatch(changes=[SourceChange(object_id="one", version="v3", operation="delete")], next_cursor="three")
        await sync(contrib)
        assert len(await events(memory)) == 2
        checkpoint = await contrib.source_store.checkpoint(owner(), "notes.source", "notes")
        assert (await contrib.source_store.current_object(checkpoint, "one"))["deleted"] == 1
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,error,match",
    [
        ("untyped", TypeError, "SourceChangeBatch"),
        ("unimplemented", NotImplementedError, "does not implement pull sync"),
    ],
)
async def test_invalid_source_collection_cannot_commit_or_advance_checkpoint(
    tmp_path, case, error, match
):
    source = NotesSource(owner(), tmp_path)
    if case == "unimplemented":
        source.collect_items = Source.collect_items.__get__(source, NotesSource)
    else:
        source.batch = SimpleNamespace(items=[], next_cursor="invalid")
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        with pytest.raises(error, match=match):
            await sync(contrib)
        assert (
            await contrib.source_store.checkpoint(owner(), "notes.source", "notes")
        ).cursor is None
        assert await events(memory) == []
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_scoped_output_resource_is_imported_and_revoked_with_source_delete(tmp_path, monkeypatch):
    source = NotesSource(owner(), tmp_path)
    source.batch = SourceChangeBatch(changes=[source.batch.changes[0]], next_cursor="one")
    thumbnail = source.context.resources_dir / "thumbnail.txt"
    thumbnail.write_text("private content")
    build = source.build_output

    async def with_resource(item):
        output = await build(item)
        output.raw_payload_ref = str(thumbnail)
        return output

    source.build_output = with_resource
    memory, contrib, bus = await setup_runtime(tmp_path, {"account-a": source})
    try:
        loop_thread = threading.get_ident()
        resolve = Path.resolve

        def resolve_off_loop(path, *args, **kwargs):
            if path in {thumbnail, source.context.resources_dir}:
                assert threading.get_ident() != loop_thread
            return resolve(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve_off_loop)
        await sync(contrib)
        from magi_plugin_sdk.runtime import ResourceRef
        output = bus.publish.await_args.args[0].data.output_dict
        ref = ResourceRef.model_validate(output["domain_payload"]["source_resource_refs"][0])
        assert output["raw_payload_ref"] == ref.resource_id
        assert await contrib.source_store.read_resource(owner(), ref) == b"private content"
        source.batch = SourceChangeBatch(changes=[SourceChange(object_id="one", version="v2", operation="delete")], next_cursor="two")
        await sync(contrib)
        with pytest.raises(PermissionError):
            await contrib.source_store.read_resource(owner(), ref)
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_resource_path_outside_connection_is_rejected(tmp_path):
    source = NotesSource(owner(), tmp_path)
    external = tmp_path / "outside.txt"
    external.write_text("another connection secret")
    build = source.build_output

    async def with_resource(item):
        output = await build(item)
        output.raw_payload_ref = str(external)
        return output

    source.build_output = with_resource
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        with pytest.raises(PermissionError, match="host-allocated"):
            await sync(contrib)
        assert not await events(memory)
        assert (await contrib.source_store.checkpoint(owner(), "notes.source", "notes")).cursor is None
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_push_timeline_uses_same_source_acceptance_and_real_l1(tmp_path, monkeypatch):
    from magi.timeline import handler as timeline
    source = NotesSource(owner(), tmp_path)
    memory, contrib, bus = await setup_runtime(tmp_path, {"account-a": source})
    contrib._source_registry.resolve_source.side_effect = lambda source_type, connection_id: (
        "notes", "notes.source", source, SourceSpec(source_id="notes.source", display_name="Notes", domain="timeline")
    )
    monkeypatch.setattr(timeline, "get_runtime_paths", lambda: SimpleNamespace(runtime_dir=tmp_path))
    handler = timeline.build_timeline_handler(None, memory, source_registry=contrib._source_registry, plugin_manager=contrib._plugin_manager, ingestion_gateway=contrib._ingestion_gateway)
    try:
        result = await handler({"source_type": "notes", "connection_id": "account-a", "source_change": source.batch.changes[0].model_dump()})
        assert result["handled"] is True
        assert result["event_id"]
        assert len(await events(memory)) == 1
        checkpoint = await contrib.source_store.checkpoint(owner(), "notes.source", "notes")
        assert checkpoint.cursor is None
        assert (await contrib.source_store.current_object(checkpoint, "one"))["version"] == "v1"
        with pytest.raises(ValueError, match="connection"):
            await handler({"source_type": "notes"})
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_push_only_source_is_queued_without_worker_reentry_then_committed(tmp_path):
    source = NotesSource(owner(), tmp_path)
    source.supports_pull_sync = False
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    contrib._scheduler_service.schedule_once = AsyncMock()
    payload = {"source_type": "notes", "connection_id": "account-a", "source_change": source.batch.changes[0].model_dump()}
    try:
        await contrib.queue_source_change(payload)
        assert source.collect_count == 0
        call = contrib._scheduler_service.schedule_once.await_args.kwargs
        assert call["target_payload"]["connection_id"] == "account-a"
        assert call["target_payload"]["source_type"] == "notes"
        result = await contrib._run_source_sync(
            schedule_id=call["schedule_id"], target_key=call["target_key"], source_type="notes",
            manual=False, target_state=SimpleNamespace(last_success_at=None),
            sync_payload=call["target_payload"],
        )
        assert result.success
        assert source.collect_count == 0
        assert len(await events(memory)) == 1
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_connection_readiness_ignores_other_account_and_deleted_l1(tmp_path):
    from magi.awareness.source_readiness import visible_source_event_ids
    sources = {name: NotesSource(owner(name), tmp_path) for name in ("account-a", "account-b")}
    memory, contrib, _ = await setup_runtime(tmp_path, sources)
    try:
        await sync(contrib, "account-a")
        await sync(contrib, "account-b")
        ids = await visible_source_event_ids(contrib.source_store, memory, connection_id="account-a", source_type="notes")
        assert len(ids) == 2
        await memory.l1.mark_deleted(ids[0])
        remaining = await visible_source_event_ids(contrib.source_store, memory, connection_id="account-a", source_type="notes")
        assert len(remaining) == 1
        assert ids[0] not in remaining
        assert len(await visible_source_event_ids(contrib.source_store, memory, connection_id="account-b", source_type="notes")) == 2
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_remote_observation_uses_normal_l1_pipeline_and_replay_dedup(tmp_path):
    source = NotesSource(owner(), tmp_path)
    memory, contrib, bus = await setup_runtime(tmp_path, {"account-a": source})
    from magi.core.device_models import CollectionCapability
    capability = CollectionCapability.model_validate({'capability_id': 'git_activity.observe', 'protocol': 'source.change.v1', 'schema_id': 'git_activity.session', 'schema_version': 1, 'direction': 'observe', 'supports_resources': False, 'payload_schema': {'type': 'object'}})
    spec = SourceSpec(source_id="notes.source", display_name="Notes", metadata={"remote_collection": capability.model_dump()})
    contrib._source_registry.resolve_source.side_effect = lambda *args, **kwargs: ("notes", "notes.source", source, spec)
    contrib._plugin_manager.connection_store.collector_binding.return_value = "device"
    contrib._scheduler_service.get_target_state = AsyncMock(return_value=SimpleNamespace(last_success_at=None))
    try:
        with pytest.raises(PermissionError, match="paired device"):
            await sync(contrib)
        for _ in range(2):
            await contrib.ingest_collector_change(connection_id="account-a", source_type="notes", client_id="device",
                                                  capability=capability.identity(), change=source.batch.changes[0])
        assert source.collect_count == 0
        assert len(await events(memory)) == 1
        assert bus.publish.await_args_list
        contrib._plugin_manager.connection_store.ingress_epoch.return_value = "new-epoch"
        for identity, epoch in [(capability.identity(), "old-epoch"),
                                 (capability.identity().model_copy(update={"schema_version": 2}), "new-epoch")]:
            with pytest.raises(ValueError, match="changed while claiming"):
                await contrib.claim_collector("account-a", "notes", "device", capability=identity, connection_epoch=epoch)
        spec.metadata["default_settings"] = {"processing_consent": False}
        with pytest.raises(PermissionError, match="collection is not enabled"):
            await contrib.claim_collector("account-a", "notes", "device", capability=capability.identity(), connection_epoch="new-epoch")
        with pytest.raises(PermissionError, match="collection is not enabled"):
            await contrib.ingest_collector_change(
                connection_id="account-a", source_type="notes", client_id="device",
                capability=capability.identity(), change=SourceChange(object_id="one", version="v2", operation="delete"),
            )
        del spec.metadata["default_settings"]
        contrib._plugin_manager.connection_store.bind_collector.assert_not_called()
        with pytest.raises(PermissionError):
            await contrib.ingest_collector_change(connection_id="account-a", source_type="notes", client_id="other",
                                                  capability=capability.identity(), change=source.batch.changes[0])
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_plugin_candidates_require_acceptance_and_survive_refresh_without_overwriting(tmp_path, ensure_db_schema):
    from magi.personal_tasks.models import ItemPatch, TaskMutation
    from magi.personal_tasks.service import PersonalTaskService, bind_personal_task_service
    from magi.personal_tasks.store import PersonalTaskStore
    from magi_plugin_sdk.transport import encode, decode

    path = tmp_path / 'personal.db'
    ensure_db_schema('personal_tasks', path)
    service = PersonalTaskService(PersonalTaskStore(str(path)))
    bind_personal_task_service(service)
    source = NotesSource(owner(), tmp_path)
    memory, contrib, _ = await setup_runtime(tmp_path, {'account-a': source})
    try:
        await sync(contrib)
        assert (await service.store.query('local_user', view='all')).total == 0

        async def metadata(item):
            return decode(encode(SourceOutputMetadata(task_proposals=[{
                'key': 'follow-up', 'title': 'Imported candidate', 'body_md': item['text'],
            }])))

        source.extract_metadata = metadata
        async def revision(version):
            source.batch = SourceChangeBatch(changes=[SourceChange(object_id='one', version=version,
                payload={'id':'one', 'text':'Imported follow-up'})], next_cursor=version)
            await sync(contrib)

        await revision('v2')
        candidate = (await service.store.query('local_user', view='all')).items[0]
        assert candidate.status == 'inbox' and candidate.origin == 'source' and candidate.remind_at is None
        assert {ref.kind for ref in candidate.references} == {'memory', 'source'}
        await service.mutate('local_user', TaskMutation(request_id='accept', action='update', item_id=candidate.id,
            expected_version=1, fields=ItemPatch(status='active', body_md='User constraints')), actor='user')
        await revision('v3')
        current = (await service.store.get('local_user', candidate.id)).item
        assert current.version == 2 and current.body_md == 'User constraints'
        await service.mutate('local_user', TaskMutation(request_id='delete', action='delete', item_id=current.id,
            expected_version=current.version), actor='user')
        await revision('v4')
        assert (await service.store.query('local_user', view='all')).total == 0
    finally:
        bind_personal_task_service(None)
        await memory.shutdown()


@pytest.mark.asyncio
async def test_privacy_drop_filters_before_queue_stage_and_enrichment(tmp_path, monkeypatch):
    from magi.config.memory_models import PrivacyFilterSettings

    cfg = PrivacyFilterSettings(default_action="drop")
    monkeypatch.setattr("magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda settings=None: cfg)
    source = NotesSource(owner(), tmp_path)
    hidden = SourceChange(object_id="hidden", version="v1", payload={
        "id": "hidden", "text": "raw-private-marker", "canonical_url": "https://secure.chase.com/home",
    })
    source.batch.changes.insert(1, hidden)
    source.extract_metadata = AsyncMock(wraps=source.extract_metadata)
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    contrib._scheduler_service.schedule_once = AsyncMock()
    try:
        await contrib.queue_source_change({
            "source_type": "notes", "connection_id": "account-a", "source_change": hidden.model_dump(),
        })
        contrib._scheduler_service.schedule_once.assert_not_awaited()
        source.fail_object = "two"
        with pytest.raises(RuntimeError, match="Transient"):
            await sync(contrib)
        async with sqlite_connection_async(contrib.source_store.db_path) as db:
            for table in ("source_batches", "source_versions", "source_resources"):
                rows = await db.execute_fetchall(f"SELECT * FROM {table}")
                assert "raw-private-marker" not in str([tuple(row) for row in rows])
        source.fail_object = None
        result = await sync(contrib)
        assert result.stats["privacy_dropped"] == 1
        assert len(await events(memory)) == 2
        assert [c.args[0]["id"] for c in source.extract_metadata.await_args_list] == ["one", "two"]
        source.batch = SourceChangeBatch(changes=[hidden], next_cursor="all-excluded")
        assert (await sync(contrib)).next_cursor == "all-excluded"
        assert len(await events(memory)) == 2
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["drop", "local_only"])
async def test_privacy_decision_after_build_precedes_external_callbacks(tmp_path, monkeypatch, action):
    from magi.config.memory_models import PrivacyFilterSettings

    cfg = PrivacyFilterSettings(default_action=action)
    monkeypatch.setattr("magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda settings=None: cfg)
    source = NotesSource(owner(), tmp_path)
    original = source.build_output

    async def build(item):
        output = await original(item)
        if item["id"] == "one":
            output.provenance["canonical_url"] = "https://secure.chase.com"
        return output

    source.build_output = build
    source.extract_metadata = AsyncMock(wraps=source.extract_metadata)
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        assert (await sync(contrib)).next_cursor == "opaque:1"
        source.extract_metadata.assert_awaited_once()
        assert source.extract_metadata.await_args.args[0]["id"] == "two"
        assert len(await events(memory)) == (1 if action == "drop" else 2)
        checkpoint = await contrib.source_store.checkpoint(owner(), "notes.source", "notes")
        version = await contrib.source_store.version(checkpoint, source.batch.changes[0])
        if action == "drop":
            assert version["receipt"] == {"event_id": None, "outcome": "privacy_dropped"}
            assert version["evidence_ref"] is None
            cfg.enabled = False
            await sync(contrib)
            assert len(await events(memory)) == 1
        else:
            assert any("exclude_from_llm" in row["metadata_json"] for row in await events(memory))
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_forgotten_replay_never_enters_source_journal_or_enrichment(tmp_path):
    from magi.awareness.source_store import source_object_identity

    source = NotesSource(owner(), tmp_path)
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    try:
        blocked = {(source_object_identity("account-a", source.source_id, "one"), "v1")}
        contrib._ingestion_gateway.blocked_source_revisions = AsyncMock(return_value=blocked)
        source.extract_metadata = AsyncMock(wraps=source.extract_metadata)
        contrib._scheduler_service.schedule_once = AsyncMock()
        await contrib.queue_source_change({
            "source_type": "notes", "connection_id": "account-a", "source_change": source.batch.changes[0].model_dump(),
        })
        contrib._scheduler_service.schedule_once.assert_not_awaited()
        assert (await sync(contrib)).next_cursor == "opaque:1"
        assert [c.args[0]["id"] for c in source.extract_metadata.await_args_list] == ["two"]
        async with sqlite_connection_async(contrib.source_store.db_path) as db:
            assert [r[0] for r in await db.execute_fetchall("SELECT object_id FROM source_versions")] == ["two"]
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_old_push_grant_cannot_be_accepted_after_settings_change(tmp_path):
    source = NotesSource(owner(), tmp_path)
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    contrib._scheduler_service.schedule_once = AsyncMock()
    try:
        await contrib.queue_source_change({
            "connection_id": "account-a", "source_type": "notes", "source_change": source.batch.changes[0].model_dump(),
        })
        call = contrib._scheduler_service.schedule_once.await_args.kwargs
        payload = call["target_payload"]
        assert payload["connection_revision"] == source.connection.revision
        source.connection = source.connection.model_copy(update={"revision": source.connection.revision + 1})
        with pytest.raises(PermissionError, match="permissions changed"):
            await contrib._run_source_sync(
                schedule_id=call["schedule_id"], target_key=call["target_key"], source_type="notes",
                manual=False, target_state=SimpleNamespace(last_success_at=None), sync_payload=payload,
            )
        assert not await events(memory)
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_forget_clear_cache_restart_and_reimport_only_new_versions(tmp_path):
    from functools import partial
    from magi.awareness.source_forgetting import forget_source_evidence, source_evidence_revisions

    first, second = (NotesSource(owner(name), tmp_path) for name in ("account-a", "account-b"))
    sources = {"account-a": first, "account-b": second}
    memory, contrib, _ = await setup_runtime(tmp_path, sources)
    store = contrib.source_store
    memory.external_source_revisions = partial(source_evidence_revisions, store)
    memory.external_source_cleanup = partial(forget_source_evidence, store)
    try:
        await sync(contrib, "account-a")
        await sync(contrib, "account-b")
        scope = {"source_name": "notes", "connection_id": "account-a"}
        preview = await memory.preview_source_memory(**scope)
        assert preview.record_count == 2
        result = await memory.forget_source_memory(**scope, preview_token=preview.preview_token)
        assert result["l1_events_deleted"] == 2
        async with sqlite_connection_async(store.db_path) as db:
            assert not await db.execute_fetchall("SELECT 1 FROM source_versions WHERE connection_id='account-a'")
            assert len(await db.execute_fetchall("SELECT 1 FROM source_versions WHERE connection_id='account-b'")) == 2
        await store.clear_user_content(connection_id="account-a")
    finally:
        await memory.shutdown()

    memory, contrib, _ = await setup_runtime(tmp_path, sources)
    try:
        first.extract_metadata = AsyncMock(wraps=first.extract_metadata)
        result = await sync(contrib, "account-a")
        assert result.stats["privacy_dropped"] == 2
        first.extract_metadata.assert_not_awaited()
        first.batch.changes[0] = SourceChange(
            object_id="one", version="v2", payload={"id": "one", "text": "Revised note"},
        )
        result = await sync(contrib, "account-a")
        assert result.stats["count"] == 1
        assert first.extract_metadata.await_count == 1
        active = [row for row in await events(memory) if row["deleted_at"] is None]
        assert len(active) == 3
        assert len([row for row in active if "Revised note" in row["content"]]) == 1
    finally:
        await memory.shutdown()


def test_resource_name_uses_the_same_source_privacy_rules(monkeypatch):
    from magi_plugin_sdk.runtime import ResourceRef
    from magi.awareness.source_privacy import change_privacy
    from magi.memory import privacy_filter

    cfg = privacy_filter.PrivacyFilterSettings(default_action="drop", blocked_path_patterns=["*.pem"])
    monkeypatch.setattr(privacy_filter, "resolve_privacy_filter_settings", lambda settings=None: cfg)
    resource = ResourceRef(resource_id="secret", connection_id="account-a", version="v", size_bytes=1,
                           media_type="application/octet-stream", display_name="sensitive.pem")
    change = SourceChange(object_id="note", version="one", resources=[resource])
    assert change_privacy(change).action == "drop"
