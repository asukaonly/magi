from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import pytest

from magi.awareness.ingestion_gateway import SourceIngestionResult
from magi.awareness.source_base import Source
from magi.awareness.source_output import (
    ActivityFacet,
    ContentBlock,
    SourceActivity,
    SourceMemoryPolicy,
    SourceNarration,
)
from magi.awareness.scheduler_contrib import SourceSchedulerContrib
from magi.awareness.source_sync import PullSource, SourceSyncContext
from magi.awareness.source_ranges import MissingObservationTimeError, freeze_backfill
from magi.awareness.source_store import SourceStore, SourceCheckpointConflict
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.runtime import PluginConnection, SourceChange, SourceChangeBatch
from types import SimpleNamespace
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.memory.source_ingestion import SourceIngestionBoundary
from magi.plugins.sources import SourceRegistry, SourceSpec
from magi.scheduler.contracts import (
    ScheduleDefinition,
    ScheduledTargetState,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
    build_source_target_key,
)
from magi.scheduler.repository import ScheduleRepository
from magi.utils.runtime import RuntimePaths


class _FakeUnifiedMemory:
    async def ingest_event(self, event_dict):
        pass

    async def upsert_user_graph_edge(self, **kwargs):
        pass


class _FakeTimelineService:
    async def on_source_output(self, *args, **kwargs):
        return None


CONNECTION_ID = "pull-account"
CONNECTION = PluginConnection(
    connection_id=CONNECTION_ID, plugin_id="pull-plugin", display_name="Pull account", enabled=True,
    settings={"sources": {"pull_history": {"enabled": True, "sync_mode": "interval",
        "sync_interval_minutes": 5, "edge_whitelist": ["LIKES"]}}},
)


class _FakePluginManager:
    def __init__(self) -> None:
        self.package = SimpleNamespace(manifest=SimpleNamespace(version="0.2.0"))
        self.connection_store = SimpleNamespace(collector_binding=lambda *_: None)

    def get_package(self, plugin_id: str):
        return self.package if plugin_id == "pull-plugin" else None


class _FakeSchedulerRepository:
    def __init__(self) -> None:
        self.schedules: dict[str, object] = {}

    async def get_schedule(self, schedule_id: str):
        return self.schedules.get(schedule_id)


class _FakeSchedulerService:
    def __init__(self) -> None:
        self.registrations: list[tuple[object, object]] = []
        self.repository = _FakeSchedulerRepository()
        self.interval_calls: list[dict[str, object]] = []
        self.unschedule_calls: list[dict[str, object]] = []
        self.once_calls: list[dict[str, object]] = []
        self.cursor_updates: list[dict[str, object]] = []

    def register_handler(self, target_type, handler) -> None:  # type: ignore[no-untyped-def]
        self.registrations.append((target_type, handler))

    async def schedule_interval(self, **kwargs):  # type: ignore[no-untyped-def]
        self.interval_calls.append(kwargs)
        schedule = type(
            "Schedule", (), {"schedule_id": kwargs["schedule_id"], "job_id": kwargs["schedule_id"]}
        )()
        self.repository.schedules[kwargs["schedule_id"]] = schedule
        return schedule

    async def unschedule(self, schedule_id, **kwargs):  # type: ignore[no-untyped-def]
        self.unschedule_calls.append({"schedule_id": schedule_id, **kwargs})
        self.repository.schedules.pop(schedule_id, None)

    async def schedule_once(self, **kwargs):  # type: ignore[no-untyped-def]
        self.once_calls.append(kwargs)
        return type("Schedule", (), {"schedule_id": kwargs["schedule_id"]})()

    async def update_target_cursor(self, target_type, target_key, *, cursor, watermark_ts=None):  # type: ignore[no-untyped-def]
        self.cursor_updates.append(
            {
                "target_type": target_type,
                "target_key": target_key,
                "cursor": cursor,
                "watermark_ts": watermark_ts,
            }
        )

    async def get_target_state(self, target_type, target_key):
        return ScheduledTargetState(
            target_type=target_type, target_key=target_key,
            last_cursor="scheduler-progress-is-not-source-progress", last_success_at=1700000000.0,
        )


class _PullHistorySource(Source, PullSource):
    source_id = "timeline.pull_history"
    display_name = "Pull History"
    source_type = "pull_history"
    supports_pull_sync = True
    update_key_fields = ("item_id",)
    memory_policy = SourceMemoryPolicy()

    async def collect_items(self, context):
        return self.build_change_batch(
            items=[
                {
                    "item_id": "item-1",
                    "title": "Pulled item",
                    "timestamp": 1710000000.0,
                    "relation_candidates": [],
                }
            ],
            next_cursor="cursor-2",
            watermark_ts=1710000000.0,
            stats={"count": 1},
        )

    async def build_output(self, item):
        return self._build_output(
            source_item_id=str(item["item_id"]),
            activity=SourceActivity(
                source=ActivityFacet(
                    code="test_source",
                    i18n_key="activity.source.test",
                    fallback="test source",
                ),
                action=ActivityFacet(
                    code="pull",
                    i18n_key="activity.action.pull",
                    fallback="pull",
                ),
                object=ActivityFacet(
                    code=str(item["item_id"]),
                    i18n_key="activity.object.item",
                    fallback=str(item["title"]),
                ),
            ),
            narration=SourceNarration(
                title=str(item["title"]),
                body=str(item["title"]),
            ),
            occurred_at=float(item["timestamp"]),
            content_blocks=[ContentBlock(kind="text", value=str(item["title"]))],
        )


class _EpochBoundarySource(_PullHistorySource):
    def __init__(self, *, clear_phase: str, advance_epoch) -> None:  # type: ignore[no-untyped-def]
        super().__init__()
        self._clear_phase = clear_phase
        self._advance_epoch = advance_epoch
        self._clear_triggered = False

    def _trigger_clear(self, phase: str) -> None:
        if self._clear_triggered or self._clear_phase != phase:
            return
        self._clear_triggered = True
        self._advance_epoch()

    async def collect_items(self, context):
        self._trigger_clear("collect_items")
        return self.build_change_batch(
            items=[
                {
                    "item_id": f"item-{index}",
                    "title": f"Pulled item {index}",
                    "timestamp": 1710000000.0 + index,
                    "modified_at": 1710000000.0 + index,
                }
                for index in range(2)
            ],
            next_cursor="cursor-after-clear",
            watermark_ts=1710000001.0,
            stats={"count": 2, "cursor_kind": "modified_at"},
        )

    async def fetch_item(self, item):
        self._trigger_clear("fetch_item")
        return await super().fetch_item(item)

    async def build_output(self, item):
        output = await super().build_output(item)
        self._trigger_clear("build_output")
        return output

    async def extract_metadata(self, item):
        metadata = await super().extract_metadata(item)
        self._trigger_clear("extract_metadata")
        return metadata


class _OpaqueCursorSource(_PullHistorySource):
    async def collect_items(self, context):
        return self.build_change_batch(
            items=[
                {
                    "item_id": f"item-{idx}",
                    "title": f"Pulled item {idx}",
                    "timestamp": 1710000000.0 + idx,
                    "modified_at": 1710000000.0 + idx,
                    "relation_candidates": [],
                }
                for idx in range(55)
            ],
            next_cursor='{"version":1,"mode":"backfill","page":2}',
            watermark_ts=1710000055.0,
            stats={"count": 55, "cursor_kind": "opaque"},
        )


class _ModifiedCursorSource(_OpaqueCursorSource):
    async def collect_items(self, context):
        result = await super().collect_items(context)
        return result.model_copy(update={"next_cursor": "cursor-final", "stats": {"count": 55}})


class _ContextRecordingSource(_PullHistorySource):
    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[object] = []

    async def collect_items(self, context):
        self.contexts.append(context)
        return self.build_change_batch(
            items=[],
            next_cursor=None,
            watermark_ts=None,
            stats={"count": 0},
        )


def _build_source_registry(tmp_path) -> SourceRegistry:
    return _build_source_registry_with_source(_PullHistorySource(), tmp_path)


def _build_source_registry_with_source(source: Source, tmp_path) -> SourceRegistry:
    context = PluginContext(CONNECTION, tmp_path / "state", tmp_path / "resources", MagicMock())
    context.state_dir.mkdir(parents=True, exist_ok=True)
    context.resources_dir.mkdir(parents=True, exist_ok=True)
    source.bind_plugin_context(connection=CONNECTION, context=context)
    source_registry = SourceRegistry()
    registered_id = f"{CONNECTION_ID}:{source.source_id}"
    source_registry.register(
        "pull-plugin", registered_id, source,
        SourceSpec(
            source_id=registered_id, display_name="Pull History",
            description="Pull-capable source", domain="timeline", surface="timeline", sync_mode="interval",
            metadata={"source_type": "pull_history", "connection_id": CONNECTION_ID,
                      "backfill_scopes": ["last_30_days", "custom"],
                      "local_source_id": source.source_id, "default_settings": CONNECTION.settings["sources"]["pull_history"]},
        ),
    )
    return source_registry


class _FakeIngestionGateway:
    def __init__(
        self,
        *,
        fail_on_attempt: int | None = None,
        reject_on_attempt: int | None = None,
        clear_after_attempt: int | None = None,
    ) -> None:
        self.items: list[object] = []
        self.attempt_count = 0
        self.fail_on_attempt = fail_on_attempt
        self.reject_on_attempt = reject_on_attempt
        self.clear_after_attempt = clear_after_attempt
        self.memory_epoch = 11
        self.clear_generation = 0
        self.clear_cutoff_at = 0.0
        self.memory_epoch_capture_count = 0
        self.expected_epochs: list[int | None] = []
        self.allow_pre_clear_events: list[bool] = []
        self.governed_skip_count = 0

    async def blocked_source_revisions(self, identities):
        return set()

    async def capture_ingestion_boundary(self) -> SourceIngestionBoundary:
        self.memory_epoch_capture_count += 1
        return SourceIngestionBoundary(
            expected_epoch=self.memory_epoch,
            clear_generation=self.clear_generation,
            clear_cutoff_at=self.clear_cutoff_at,
        )

    def advance_memory_epoch(self) -> None:
        self.memory_epoch += 1
        self.clear_generation += 1
        self.clear_cutoff_at = time.time()
        self.items.clear()

    async def ingest(
        self,
        source,
        output,
        metadata,
        *,
        allowed_edge_whitelist=None,
        boundary=None,
        allow_pre_clear_events=False,
        host_idempotency_key=None,
    ):  # type: ignore[no-untyped-def]
        assert host_idempotency_key
        self.attempt_count += 1
        assert boundary is not None
        self.expected_epochs.append(boundary.expected_epoch)
        self.allow_pre_clear_events.append(bool(allow_pre_clear_events))
        if self.fail_on_attempt == self.attempt_count:
            raise OSError("L1 unavailable")
        if self.reject_on_attempt == self.attempt_count:
            return SourceIngestionResult(
                event_id=f"event-{self.attempt_count}",
                ingested=False,
            )
        effective_epoch = int(boundary.expected_epoch)
        older_than_clear = bool(
            boundary.clear_generation > 0
            and not allow_pre_clear_events
            and float(output.occurred_at) <= float(boundary.clear_cutoff_at)
        )
        if effective_epoch == self.memory_epoch and not older_than_clear:
            self.items.append(output)
            result = SourceIngestionResult(
                event_id=f"event-{self.attempt_count}",
                ingested=True,
                stats={"memory_outcome": "persisted", "projection_published": True},
            )
        else:
            self.governed_skip_count += 1
            skip_reason = (
                "memory_clear_epoch_changed"
                if effective_epoch != self.memory_epoch
                else "memory_clear_cutoff"
            )
            result = SourceIngestionResult(
                event_id=f"event-{self.attempt_count}",
                ingested=True,
                stats={
                    "memory_outcome": "governed_skip",
                    "projection_published": False,
                    "skip_reason": skip_reason,
                },
            )
        if self.clear_after_attempt == self.attempt_count:
            self.advance_memory_epoch()
        return result


@pytest.mark.asyncio
async def test_source_schedule_registration_module_registers_handler_and_syncs_schedules(
    monkeypatch, tmp_path
) -> None:
    from magi.awareness.lifecycle import SourceScheduleRegistrationModule
    from magi.scheduler.contracts import ScheduledTargetType, build_source_schedule_id

    context = RuntimeBootstrapContext()
    context.core.runtime_paths = RuntimePaths(tmp_path / "runtime")
    context.plugins.source_store = SourceStore(tmp_path / "sources.db")
    context.plugins.source_registry = _build_source_registry(tmp_path)
    context.plugins.plugin_manager = _FakePluginManager()
    context.timeline.timeline_service = _FakeTimelineService()
    context.scheduler.scheduler_service = _FakeSchedulerService()
    context.memory.unified_memory = _FakeUnifiedMemory()
    context.message_bus.message_bus = MagicMock(publish=AsyncMock())
    context.agent_runtime.source_ingestion_gateway = _FakeIngestionGateway()

    module = SourceScheduleRegistrationModule(context)
    await module.init()

    registrations = context.scheduler.scheduler_service.registrations
    assert len(registrations) == 1
    assert registrations[0][0] == ScheduledTargetType.SOURCE_SYNC
    assert context.scheduler.scheduler_service.interval_calls[0][
        "schedule_id"
    ] == build_source_schedule_id(
        CONNECTION_ID,
        "pull_history",
    )
    assert context.agent_runtime.source_scheduler_contrib is not None

    await module.shutdown()
    assert context.agent_runtime.source_scheduler_contrib is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sync_request,suffix",
    [
        ({}, None),
        (
            {"sync_mode": "backfill", "backfill_scope": "last_30_days", "backfill_days": 30},
            "last_30_days",
        ),
        (
            {
                "sync_mode": "backfill",
                "backfill_scope": "custom",
                "backfill_start_date": "2026-06-01",
                "backfill_end_date": "2026-06-30",
            },
            "custom:2026-06-01:2026-06-30",
        ),
    ],
)
async def test_manual_and_backfill_schedules_preserve_due_time_and_payload(
    tmp_path, monkeypatch, sync_request, suffix
) -> None:
    from magi.awareness.lifecycle import SourceScheduleRegistrationModule

    context = RuntimeBootstrapContext()
    context.core.runtime_paths = RuntimePaths(tmp_path / "runtime")
    context.plugins.source_store = SourceStore(tmp_path / "sources.db")
    context.plugins.source_registry = _build_source_registry(tmp_path)
    context.plugins.plugin_manager = _FakePluginManager()
    context.timeline.timeline_service = _FakeTimelineService()
    context.scheduler.scheduler_service = _FakeSchedulerService()
    context.memory.unified_memory = _FakeUnifiedMemory()
    context.message_bus.message_bus = MagicMock(publish=AsyncMock())
    context.agent_runtime.source_ingestion_gateway = _FakeIngestionGateway()

    monkeypatch.setattr(
        "magi.awareness.scheduler_contrib.time", SimpleNamespace(time=lambda: 1710000000.0)
    )
    module = SourceScheduleRegistrationModule(context)
    await module.init()

    try:
        first = await module.queue_manual_sync(
            "pull_history", connection_id=CONNECTION_ID, **sync_request
        )
        second = await module.queue_manual_sync(
            "pull_history", connection_id=CONNECTION_ID, **sync_request
        )
        if suffix is None:
            assert first.schedule_id.startswith("source-sync-manual:pull-account:pull_history:")
            assert second.schedule_id != first.schedule_id
        else:
            assert (
                first.schedule_id
                == second.schedule_id
                == "source-sync-backfill:pull-account:pull_history:" + suffix
            )
        expected_payload = {
            "plugin_id": "pull-plugin",
            "connection_id": CONNECTION_ID,
            "source_type": "pull_history",
            "manual": True,
        }
        if suffix is not None:
            expected_payload["sync_request"] = {
                "mode": "backfill",
                **{key: value for key, value in sync_request.items() if key != "sync_mode"},
            }
        if "sync_request" in expected_payload:
            expected_payload["sync_request"] = freeze_backfill(
                expected_payload["sync_request"], revision=CONNECTION.revision, confirmed_at=1710000000.0,
            )
        assert len(context.scheduler.scheduler_service.once_calls) == 2
        for call in context.scheduler.scheduler_service.once_calls:
            assert call["run_at"] == 1710000000.0
            assert call["target_key"] == build_source_target_key(CONNECTION_ID, "pull_history")
            assert call["target_payload"] == expected_payload
            assert call["metadata"] == expected_payload
    finally:
        await module.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("source_type", ["chrome_history", "netease_music"])
async def test_missing_time_rejects_entire_page_and_corrected_plugin_resumes(tmp_path, source_type):
    source = _PullHistorySource()
    source.source_type = source_type
    source.bind_plugin_context(connection=CONNECTION, context=PluginContext(
        CONNECTION, tmp_path / "state", tmp_path / "resources", MagicMock(),
    ))
    metadata = {"default_settings": {"initial_sync_policy": "full"}}
    if source_type == "chrome_history":
        metadata["capability_id"] = "browser_history"
    registry = MagicMock()
    registry.resolve_source.return_value = (
        CONNECTION.plugin_id, source.source_id, source,
        SourceSpec(source_id=source.source_id, display_name="History", metadata=metadata),
    )
    gateway = _FakeIngestionGateway()
    contrib = SourceSchedulerContrib(
        scheduler_service=_FakeSchedulerService(), source_registry=registry, plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"), get_config=lambda: None, ingestion_gateway=gateway,
    )

    def record(item_id: str, when: float) -> SourceChange:
        return SourceChange(object_id=item_id, version="v1", occurred_at=when, payload={
            "item_id": item_id, "title": "Test", "timestamp": when, "visit_time": when,
            "url": "https://example.org", "profile": "Default",
        })

    first, second, third = record("a", 100), record("b", 200), record("c", 300)
    source.collect_items = AsyncMock(side_effect=[
        SourceChangeBatch(changes=[first], next_cursor="1", complete=False),
        SourceChangeBatch(changes=[second, third.model_copy(update={"occurred_at": None})], next_cursor="2"),
        SourceChangeBatch(changes=[second, third], next_cursor="2"),
    ])
    job = {
        "source_type": source_type, "target_key": build_source_target_key(CONNECTION_ID, source_type),
        "target_type": ScheduledTargetType.SOURCE_SYNC.value, "schedule_id": "sync", "manual": True,
        "payload": {"connection_id": CONNECTION_ID},
    }
    assert (await contrib.execute_source_sync_job(job)).success
    with pytest.raises(MissingObservationTimeError):
        await contrib.execute_source_sync_job(job)
    checkpoint = await contrib.source_store.checkpoint(CONNECTION, source.source_id, source_type)
    assert checkpoint.cursor == "1"
    assert await contrib.source_store.pending(checkpoint) is None
    assert len(gateway.items) == 1
    assert (await contrib.execute_source_sync_job(job)).success
    assert [call.args[0].last_cursor for call in source.collect_items.await_args_list] == [None, "1", "1"]
    assert (await contrib.source_store.checkpoint(CONNECTION, source.source_id, source_type)).cursor == "2"
    assert len(gateway.items) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("backfill", [False, True])
async def test_pagination_runs_each_batch_with_the_same_connection(tmp_path, backfill):
    class PaginatedSource(_PullHistorySource):
        def __init__(self):
            super().__init__()
            self.contexts = []

        async def collect_items(self, context):
            self.contexts.append(context)
            page = int(context.last_cursor or "0")
            batch = self.build_change_batch(
                items=[{"item_id": f"page-{page}", "title": f"Page {page}", "timestamp": 1710000000.0 + page}],
                next_cursor=str(page + 1), stats={"count": 1},
            )
            batch.changes[0] = batch.changes[0].model_copy(update={"occurred_at": 1710000000.0 + page})
            return batch.model_copy(update={"complete": page == 2})

    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    gateway = _FakeIngestionGateway()
    source = PaginatedSource()
    contributor = SourceSchedulerContrib(
        scheduler_service=SimpleNamespace(get_target_state=repository.get_target_state),
        source_registry=_build_source_registry_with_source(source, tmp_path),
        plugin_manager=_FakePluginManager(), runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None, ingestion_gateway=gateway,
    )
    payload = {"connection_id": CONNECTION_ID, "plugin_id": "pull-plugin", "source_type": "pull_history", "manual": True}
    if backfill:
        payload["sync_request"] = freeze_backfill(
            {"mode": "backfill", "backfill_scope": "last_30_days", "backfill_days": 30},
            revision=CONNECTION.revision, confirmed_at=1710000010.0,
        )
    schedule = ScheduleDefinition(
        schedule_id=f"source-sync:{CONNECTION_ID}:pull_history",
        target_type=ScheduledTargetType.SOURCE_SYNC,
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        trigger=TriggerDefinition(trigger_type=TriggerType.INTERVAL, config={"seconds": 300.0}),
        target_payload=payload,
    )
    await repository.enqueue_source_sync_execution(schedule=schedule, manual=True, started_at=time.time())
    for page in range(3):
        job = await repository.claim_next_source_sync_job(claimed_by="test")
        assert job is not None
        result = await contributor.execute_source_sync_job(job)
        assert result.success
        assert result.stats["has_more"] is (page < 2)
        await repository.settle_source_sync_job_success(
            job["job_id"], result=result, finished_at=time.time(), scheduler_job_id=None,
            continue_sync=result.stats["has_more"],
        )

    assert [context.connection_id for context in source.contexts] == [CONNECTION_ID] * 3
    assert [context.last_cursor for context in source.contexts] == [None, "1", "2"]
    assert len(gateway.items) == 3
    assert await repository.get_outstanding_source_sync_job(schedule.target_type, schedule.target_key) is None
    jobs, total = await repository.list_source_sync_jobs(schedule.target_key)
    assert total == 3
    assert all(job["status"] == "success" for job in jobs)
    checkpoint = await contributor.source_store.checkpoint(CONNECTION, source.source_id, source.source_type)
    assert checkpoint.cursor == (None if backfill else "3")
    if backfill:
        assert all(job["payload"]["sync_request"] == payload["sync_request"] for job in jobs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sync_request,expected_settings",
    [
        (
            {"mode": "backfill", "backfill_scope": "last_30_days", "backfill_days": 30},
            {"initial_sync_policy": "lookback_days", "initial_sync_lookback_days": 30},
        ),
        (
            {
                "mode": "backfill",
                "backfill_scope": "custom",
                "backfill_start_date": "2026-06-01",
                "backfill_end_date": "2026-06-30",
            },
            {
                "initial_sync_policy": "custom_range",
                "initial_sync_start_date": "2026-06-01",
                "initial_sync_end_date": "2026-06-30",
            },
        ),
    ],
)
async def test_source_sync_backfill_request_uses_initial_history_context(
    tmp_path, sync_request, expected_settings
) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    source = _ContextRecordingSource()
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(source, tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    await contrib._run_source_sync(
        schedule_id="source-sync-backfill:pull-account:pull_history:last_30_days",
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        source_type="pull_history",
        manual=True,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.SOURCE_SYNC,
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
            last_cursor="existing-cursor",
            last_success_at=1710000000.0,
        ),
        sync_payload={"connection_id": CONNECTION_ID, "sync_request": freeze_backfill(
            sync_request, revision=CONNECTION.revision, confirmed_at=1710000000.0,
        )},
    )

    assert len(source.contexts) == 1
    context = source.contexts[0]
    assert context.last_cursor is None
    source_settings = context.plugin_settings["sources"]["pull_history"]
    assert {key: source_settings[key] for key in expected_settings} == expected_settings


@pytest.mark.asyncio
async def test_source_sync_backfill_continuation_keeps_backfill_cursor(tmp_path) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    source = _ContextRecordingSource()
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(source, tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    accepted_cursor = '{"version":1,"mode":"backfill","capture_before":1718409600}'
    checkpoint = await contrib.source_store.checkpoint(CONNECTION, source.source_id, source.source_type)
    pending = await contrib.source_store.stage_batch(
        CONNECTION, checkpoint, SourceChangeBatch(changes=[], next_cursor="live-progress"),
    )
    await contrib.source_store.accept_batch(CONNECTION, pending)

    await contrib._run_source_sync(
        schedule_id="source-sync-continuation:pull-account:pull_history:abc123",
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        source_type="pull_history",
        manual=True,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.SOURCE_SYNC,
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
            last_cursor="stale-scheduler-cursor",
            last_success_at=1710000000.0,
        ),
        sync_payload={
            "connection_id": CONNECTION_ID,
            "backfill_page": accepted_cursor,
            "sync_request": freeze_backfill({
                "mode": "backfill",
                "backfill_scope": "custom",
                "backfill_start_date": "2026-06-01",
                "backfill_end_date": "2026-06-30",
            }, revision=CONNECTION.revision, confirmed_at=1710000000.0),
        },
    )

    assert (await contrib.source_store.checkpoint(CONNECTION, source.source_id, source.source_type)).cursor == "live-progress"
    assert len(source.contexts) == 1
    assert (
        source.contexts[0].last_cursor
        == '{"version":1,"mode":"backfill","capture_before":1718409600}'
    )


@pytest.mark.asyncio
async def test_source_sync_opaque_cursor_skips_mid_batch_checkpoint(tmp_path, monkeypatch) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(_OpaqueCursorSource(), tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    entered, release = asyncio.Event(), asyncio.Event()
    ingest = ingestion_gateway.ingest

    async def pause_after_fifty(*args, **kwargs):
        if ingestion_gateway.attempt_count == 50:
            entered.set()
            await release.wait()
        return await ingest(*args, **kwargs)

    monkeypatch.setattr(ingestion_gateway, "ingest", pause_after_fifty)
    task = None
    try:
        task = asyncio.create_task(
            contrib._run_source_sync(
                schedule_id="source-sync:pull-account:pull_history",
                target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
                source_type="pull_history",
                manual=False,
                target_state=ScheduledTargetState(
                    target_type=ScheduledTargetType.SOURCE_SYNC,
                    target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
                    last_cursor=None,
                    last_success_at=None,
                ),
                sync_payload={"connection_id": CONNECTION_ID},
            )
        )
        async with asyncio.timeout(5):
            await entered.wait()
            checkpoint = await contrib.source_store.checkpoint(
                CONNECTION, "timeline.pull_history", "pull_history"
            )
            assert checkpoint.cursor is None
            pending = await contrib.source_store.pending(checkpoint)
            assert pending is not None
            versions = [
                await contrib.source_store.version(checkpoint, change)
                for change in pending.batch.changes
            ]
            assert sum(version["receipt"] is not None for version in versions) == 50
            release.set()
            result = await task
        assert result.next_cursor == '{"version":1,"mode":"backfill","page":2}'
        assert len(ingestion_gateway.items) == 55
        accepted = await contrib.source_store.checkpoint(
            CONNECTION, "timeline.pull_history", "pull_history"
        )
        assert accepted.cursor == result.next_cursor
        assert accepted.revision == checkpoint.revision + 1
        assert await contrib.source_store.pending(accepted) is None
    finally:
        release.set()
        if task is not None:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode,fail_at", [("raise", 50), ("reject", 50), ("raise", 51)])
async def test_source_sync_does_not_checkpoint_unconfirmed_item(
    tmp_path,
    failure_mode: str,
    fail_at: int,
) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway(
        fail_on_attempt=fail_at if failure_mode == "raise" else None,
        reject_on_attempt=fail_at if failure_mode == "reject" else None,
    )
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(_ModifiedCursorSource(), tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    with pytest.raises((OSError, RuntimeError)):
        await contrib._run_source_sync(
            schedule_id="source-sync:pull-account:pull_history",
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
            source_type="pull_history",
            manual=False,
            target_state=ScheduledTargetState(
                target_type=ScheduledTargetType.SOURCE_SYNC,
                target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
                last_cursor="cursor-before-run",
                last_success_at=1710000000.0,
            ),
            sync_payload={"connection_id": CONNECTION_ID},
        )

    assert ingestion_gateway.attempt_count == fail_at
    assert len(ingestion_gateway.items) == fail_at - 1
    checkpoint = await contrib.source_store.checkpoint(
        CONNECTION, "timeline.pull_history", "pull_history"
    )
    assert checkpoint.cursor is None
    pending = await contrib.source_store.pending(checkpoint)
    assert pending is not None
    versions = [
        await contrib.source_store.version(checkpoint, change) for change in pending.batch.changes
    ]
    assert sum(version["receipt"] is not None for version in versions) == fail_at - 1
    assert versions[fail_at - 1]["receipt"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "clear_phase",
    ["collect_items", "fetch_item", "build_output", "extract_metadata"],
)
async def test_source_sync_discards_stale_batch_when_clear_crosses_source_phase(
    tmp_path,
    clear_phase: str,
) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    initial_epoch = ingestion_gateway.memory_epoch
    source = _EpochBoundarySource(
        clear_phase=clear_phase,
        advance_epoch=ingestion_gateway.advance_memory_epoch,
    )
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(source, tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    with pytest.raises(SourceCheckpointConflict, match="Memory was cleared"):
        await contrib._run_source_sync(
            schedule_id="source-sync:pull-account:pull_history",
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
            source_type="pull_history",
            manual=False,
            target_state=ScheduledTargetState(
                target_type=ScheduledTargetType.SOURCE_SYNC,
                target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
                last_cursor="cursor-before-clear",
                last_success_at=1710000000.0,
            ),
            sync_payload={"connection_id": CONNECTION_ID},
        )

    checkpoint = await contrib.source_store.checkpoint(CONNECTION, source.source_id, source.source_type)
    assert checkpoint.cursor is None
    assert scheduler_service.cursor_updates == []
    assert ingestion_gateway.memory_epoch_capture_count == 1
    assert ingestion_gateway.expected_epochs == [initial_epoch]
    assert ingestion_gateway.governed_skip_count == 1
    assert ingestion_gateway.items == []


@pytest.mark.asyncio
async def test_source_sync_keeps_batch_epoch_between_item_iterations(tmp_path) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway(clear_after_attempt=1)
    initial_epoch = ingestion_gateway.memory_epoch
    source = _EpochBoundarySource(
        clear_phase="never",
        advance_epoch=ingestion_gateway.advance_memory_epoch,
    )
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(source, tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    with pytest.raises(SourceCheckpointConflict, match="Memory was cleared"):
        await contrib._run_source_sync(
            schedule_id="source-sync:pull-account:pull_history",
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
            source_type="pull_history",
            manual=False,
            target_state=ScheduledTargetState(
                target_type=ScheduledTargetType.SOURCE_SYNC,
                target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
                last_cursor="cursor-before-clear",
                last_success_at=1710000000.0,
            ),
            sync_payload={"connection_id": CONNECTION_ID},
        )

    checkpoint = await contrib.source_store.checkpoint(CONNECTION, source.source_id, source.source_type)
    assert checkpoint.cursor is None
    assert scheduler_service.cursor_updates == []
    assert ingestion_gateway.memory_epoch_capture_count == 1
    assert ingestion_gateway.expected_epochs == [initial_epoch, initial_epoch]
    assert ingestion_gateway.governed_skip_count == 1
    assert ingestion_gateway.items == []


@pytest.mark.asyncio
async def test_automatic_source_sync_advances_past_pre_clear_history(tmp_path) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    ingestion_gateway.clear_generation = 2
    ingestion_gateway.clear_cutoff_at = 1_800_000_000.0
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(_PullHistorySource(), tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    result = await contrib._run_source_sync(
        schedule_id="source-sync:pull-account:pull_history",
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        source_type="pull_history",
        manual=False,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.SOURCE_SYNC,
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        ),
        admitted_at=1_800_000_001.0,
        sync_payload={"connection_id": CONNECTION_ID},
    )

    assert result.success is True
    assert result.next_cursor == "cursor-2"
    assert ingestion_gateway.items == []
    assert ingestion_gateway.governed_skip_count == 1
    assert ingestion_gateway.allow_pre_clear_events == [False]


class _WatchHistorySource(_PullHistorySource):
    supports_pull_sync = False
    supports_watch_mode = True

    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[SourceSyncContext] = []
        self.events: list[str] = []
        self.start_entered = asyncio.Event()
        self.stop_entered = asyncio.Event()
        self.start_gate: asyncio.Event | None = None
        self.stop_gate: asyncio.Event | None = None
        self.watch_task: asyncio.Task[None] | None = None

    async def start_watch(self, context: SourceSyncContext) -> None:
        assert self.watch_task is None
        self.contexts.append(context)
        self.start_entered.set()
        if self.start_gate is not None:
            await self.start_gate.wait()
        self.watch_task = asyncio.create_task(self._watch())
        await asyncio.sleep(0)
        self.events.append("started")

    async def _watch(self) -> None:
        try:
            await asyncio.Future()
        finally:
            self.events.append("cancelled")

    async def stop_watch(self) -> None:
        self.stop_entered.set()
        if self.watch_task is not None:
            self.watch_task.cancel()
            await asyncio.gather(self.watch_task, return_exceptions=True)
            self.watch_task = None
        if self.stop_gate is not None:
            await self.stop_gate.wait()
        self.events.append("drained")


@pytest.fixture
async def watch_runtime(tmp_path):
    source = _WatchHistorySource()
    registry = _build_source_registry_with_source(source, tmp_path)
    connection = CONNECTION.model_copy(deep=True)
    connection.settings["sources"]["pull_history"].update(
        sync_mode="watch", max_items_per_sync=37, nested={"folder": "before"}
    )
    source.bind_plugin_context(connection=connection, context=replace(source.context, connection=connection))
    context = RuntimeBootstrapContext()
    context.core.runtime_paths = RuntimePaths(tmp_path / "runtime")
    context.plugins.source_store = SourceStore(tmp_path / "sources.db")
    context.plugins.source_registry = registry
    context.plugins.plugin_manager = _FakePluginManager()
    context.scheduler.scheduler_service = _FakeSchedulerService()
    context.agent_runtime.source_ingestion_gateway = _FakeIngestionGateway()
    contributor = SourceSchedulerContrib(
        scheduler_service=context.scheduler.scheduler_service,
        source_registry=registry,
        plugin_manager=context.plugins.plugin_manager,
        runtime_paths=context.core.runtime_paths,
        get_config=lambda: None,
        ingestion_gateway=context.agent_runtime.source_ingestion_gateway,
        source_store=context.plugins.source_store,
    )
    context.agent_runtime.source_scheduler_contrib = contributor
    runtime = SimpleNamespace(
        source=source, registry=registry, contributor=contributor, context=context,
        scheduler=context.scheduler.scheduler_service,
        spec=registry.get_spec(f"{CONNECTION_ID}:{source.source_id}"),
    )
    try:
        yield runtime
    finally:
        await contributor.stop_watches()


@pytest.mark.asyncio
async def test_watch_activates_from_lifecycle_with_host_context(watch_runtime, monkeypatch) -> None:
    from magi.awareness.lifecycle import SourceScheduleRegistrationModule

    runtime = watch_runtime
    source = runtime.source
    store = runtime.context.plugins.source_store
    checkpoint = await store.checkpoint(source.connection, source.source_id, source.source_type)
    batch = await store.stage_batch(
        source.connection, checkpoint, SourceChangeBatch(changes=[], next_cursor="accepted-progress")
    )
    await store.accept_batch(source.connection, batch)
    monkeypatch.setattr("magi.awareness.scheduler_contrib.get_preferred_language", lambda: "zh-CN")
    module = SourceScheduleRegistrationModule(runtime.context)
    try:
        await module.init()
        assert len(source.contexts) == 1
        context = source.contexts[0]
        assert context.connection_id == CONNECTION_ID
        assert context.source_type == "pull_history"
        assert context.manual is False
        assert context.last_cursor == "accepted-progress"
        assert context.last_success_at == 1700000000.0
        assert context.limit == 37
        assert context.plugin_settings["locale"] == "zh-CN"
        assert context.runtime_paths.connection_id == CONNECTION_ID
        assert context.runtime_paths.plugin_cache_dir("pull-plugin") == source.context.state_dir
        with pytest.raises(PermissionError):
            context.runtime_paths.plugin_cache_dir("other-plugin")
        assert source.watch_task is not None and not source.watch_task.done()
        assert runtime.scheduler.interval_calls == []
        source.connection.settings["sources"]["pull_history"]["nested"]["folder"] = "after"
        assert context.plugin_settings["sources"]["pull_history"]["nested"]["folder"] == "before"
    finally:
        await module.shutdown()
    assert source.events == ["started", "cancelled", "drained"]


@pytest.mark.asyncio
async def test_concurrent_watch_refreshes_start_once(watch_runtime) -> None:
    runtime = watch_runtime
    runtime.source.start_gate = asyncio.Event()
    first = asyncio.create_task(runtime.contributor.sync_schedules())
    await runtime.source.start_entered.wait()
    following = [asyncio.create_task(runtime.contributor.sync_schedules()) for _ in range(8)]
    runtime.source.start_gate.set()
    await asyncio.wait_for(asyncio.gather(first, *following), timeout=2)
    assert len(runtime.source.contexts) == 1
    assert runtime.source.events == ["started"]
    assert runtime.scheduler.interval_calls == []


@pytest.mark.asyncio
async def test_watch_refresh_preserves_persisted_ingress_status(watch_runtime, tmp_path) -> None:
    from magi.awareness.lifecycle import SourceScheduleRegistrationModule
    from magi.scheduler.service import SchedulerService

    runtime = watch_runtime
    scheduler = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    runtime.context.scheduler.scheduler_service = scheduler
    module = SourceScheduleRegistrationModule(runtime.context)
    await scheduler.start(paused=True)
    try:
        await module.init()
        contributor = runtime.context.agent_runtime.source_scheduler_contrib
        target_type = ScheduledTargetType.SOURCE_SYNC
        target_key = build_source_target_key(CONNECTION_ID, "pull_history")
        await scheduler.repository.record_target_failure(
            target_type, target_key, error="Ingress failed", scheduler_job_id="source-ingress:failed"
        )
        failed = await scheduler.get_target_state(target_type, target_key)
        await contributor.sync_schedules()
        assert await scheduler.get_target_state(target_type, target_key) == failed
        assert await scheduler.repository.acquire_target_lock(target_type, target_key)
        running = await scheduler.get_target_state(target_type, target_key)
        await contributor.sync_schedules()
        assert await scheduler.get_target_state(target_type, target_key) == running
        assert len(runtime.source.contexts) == 1
    finally:
        await module.shutdown()
        await scheduler.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["source_disabled", "connection_disabled", "manual", "interval", "removed"])
async def test_watch_stops_and_drains_when_no_longer_desired(watch_runtime, change) -> None:
    runtime = watch_runtime
    source = runtime.source
    source.supports_pull_sync = True
    await runtime.contributor.sync_schedules()
    settings = source.connection.settings["sources"]["pull_history"]
    if change == "source_disabled":
        settings["enabled"] = False
    elif change == "connection_disabled":
        connection = source.connection.model_copy(update={"enabled": False})
        source.bind_plugin_context(
            connection=connection, context=replace(source.context, connection=connection)
        )
    elif change == "removed":
        runtime.registry.unregister(runtime.spec.source_id, plugin_id="pull-plugin")
    else:
        settings["sync_mode"] = change
    source.stop_gate = asyncio.Event()
    refresh = asyncio.create_task(runtime.contributor.sync_schedules())
    await source.stop_entered.wait()
    await asyncio.sleep(0)
    assert not refresh.done()
    assert runtime.scheduler.interval_calls == []
    source.stop_gate.set()
    await asyncio.wait_for(refresh, timeout=2)
    await runtime.contributor.sync_schedules()
    assert source.events == ["started", "cancelled", "drained"]
    assert source.watch_task is None
    assert bool(runtime.scheduler.interval_calls) is (change == "interval")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["settings", "revision", "spec", "instance", "owned_path"])
async def test_watch_restarts_after_instance_or_configuration_changes(watch_runtime, tmp_path, change) -> None:
    runtime = watch_runtime
    source = runtime.source
    await runtime.contributor.sync_schedules()
    if change == "settings":
        source.connection.settings["sources"]["pull_history"]["nested"]["folder"] = "updated"
    elif change == "revision":
        connection = source.connection.model_copy(update={"revision": 1})
        source.bind_plugin_context(
            connection=connection, context=replace(source.context, connection=connection)
        )
    elif change == "spec":
        runtime.spec.metadata["default_settings"] = {"enabled": True, "new_option": "changed"}
    elif change == "owned_path":
        source.bind_plugin_context(connection=source.connection, context=PluginContext(
            source.connection, tmp_path / "replacement-state", source.context.resources_dir, MagicMock()
        ))
    else:
        replacement = _WatchHistorySource()
        replacement.events = source.events
        replacement.bind_plugin_context(connection=source.connection, context=source.context)
        runtime.registry.unregister(runtime.spec.source_id, plugin_id="pull-plugin")
        runtime.registry.register("pull-plugin", runtime.spec.source_id, replacement, runtime.spec)
        runtime.source = replacement
    await runtime.contributor.sync_schedules()
    await runtime.contributor.sync_schedules()
    assert source.events == ["started", "cancelled", "drained", "started"]
    assert len(runtime.source.contexts) == (1 if change == "instance" else 2)


@pytest.mark.asyncio
async def test_watch_unregister_blocks_queued_refresh_and_resume(watch_runtime) -> None:
    runtime = watch_runtime
    await runtime.contributor.register_schedules(runtime.scheduler)
    runtime.source.stop_gate = asyncio.Event()
    unregister = asyncio.create_task(runtime.contributor.unregister_schedules(runtime.scheduler))
    await runtime.source.stop_entered.wait()
    refresh = asyncio.create_task(runtime.contributor.sync_schedules())
    runtime.source.stop_gate.set()
    await asyncio.wait_for(asyncio.gather(unregister, refresh), timeout=2)
    await runtime.contributor.resume_watches()
    assert runtime.source.events == ["started", "cancelled", "drained"]
    await runtime.contributor.register_schedules(runtime.scheduler)
    assert len(runtime.source.contexts) == 2


@pytest.mark.asyncio
async def test_watch_clear_stop_holds_across_refresh_until_explicit_resume(watch_runtime) -> None:
    from magi.plugins.operation_execution import plugin_user_content_clear_boundary

    runtime = watch_runtime
    await runtime.contributor.sync_schedules()
    await runtime.contributor.stop_watches()
    async with plugin_user_content_clear_boundary():
        refresh = asyncio.create_task(runtime.contributor.sync_schedules())
        await asyncio.sleep(0)
        assert not refresh.done()
        assert runtime.source.events == ["started", "cancelled", "drained"]
    await asyncio.wait_for(refresh, timeout=2)
    assert len(runtime.source.contexts) == 1
    await runtime.contributor.resume_watches()
    assert len(runtime.source.contexts) == 2


@pytest.mark.asyncio
async def test_watch_start_failure_drains_partial_start_and_can_retry(watch_runtime, monkeypatch) -> None:
    runtime = watch_runtime
    start = runtime.source.start_watch

    async def fail_after_start(context):
        await start(context)
        raise RuntimeError("Watch activation failed")

    with monkeypatch.context() as patch:
        patch.setattr(runtime.source, "start_watch", fail_after_start)
        with pytest.raises(RuntimeError, match="Watch activation failed"):
            await runtime.contributor.sync_schedules()
    assert runtime.source.events == ["started", "cancelled", "drained"]
    await runtime.contributor.sync_schedules()
    assert len(runtime.source.contexts) == 2


@pytest.mark.asyncio
async def test_watch_stop_failure_preserves_owner_and_blocks_replacement(watch_runtime, monkeypatch) -> None:
    runtime = watch_runtime
    await runtime.contributor.sync_schedules()
    runtime.source.connection.settings["sources"]["pull_history"]["nested"]["folder"] = "updated"
    with monkeypatch.context() as patch:
        patch.setattr(runtime.source, "stop_watch", AsyncMock(side_effect=TimeoutError("Watch drain failed")))
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await runtime.contributor.sync_schedules()
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await runtime.contributor.stop_watches()
        assert len(runtime.source.contexts) == 1
    await runtime.contributor.stop_watches()
    await runtime.contributor.sync_schedules()
    assert len(runtime.source.contexts) == 1
    await runtime.contributor.resume_watches()
    assert len(runtime.source.contexts) == 2


@pytest.mark.asyncio
async def test_watch_resume_retries_failed_drain_without_configuration_change(watch_runtime, monkeypatch) -> None:
    runtime = watch_runtime
    await runtime.contributor.sync_schedules()
    stop = runtime.source.stop_watch

    async def fail_after_cancel():
        await stop()
        raise TimeoutError("Watch drain failed")

    with monkeypatch.context() as patch:
        patch.setattr(runtime.source, "stop_watch", fail_after_cancel)
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await runtime.contributor.stop_watches()
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await runtime.contributor.resume_watches()
        assert len(runtime.source.contexts) == 1
    await runtime.contributor.resume_watches()
    assert len(runtime.source.contexts) == 2
    assert runtime.source.watch_task is not None


@pytest.mark.asyncio
async def test_watch_stop_serializes_with_activation_in_progress(watch_runtime) -> None:
    runtime = watch_runtime
    runtime.source.start_gate = asyncio.Event()
    refresh = asyncio.create_task(runtime.contributor.sync_schedules())
    await runtime.source.start_entered.wait()
    stop = asyncio.create_task(runtime.contributor.stop_watches())
    following = asyncio.create_task(runtime.contributor.sync_schedules())
    runtime.source.start_gate.set()
    await asyncio.wait_for(asyncio.gather(refresh, stop, following), timeout=2)
    assert runtime.source.events == ["started", "cancelled", "drained"]


@pytest.mark.asyncio
async def test_watch_failed_unregister_stays_stopped_and_can_retry(watch_runtime, monkeypatch) -> None:
    runtime = watch_runtime
    await runtime.contributor.register_schedules(runtime.scheduler)
    with monkeypatch.context() as patch:
        patch.setattr(runtime.source, "stop_watch", AsyncMock(side_effect=TimeoutError("Watch drain failed")))
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await runtime.contributor.unregister_schedules(runtime.scheduler)
    await runtime.contributor.sync_schedules()
    await runtime.contributor.resume_watches()
    assert len(runtime.source.contexts) == 1
    await runtime.contributor.unregister_schedules(runtime.scheduler)
    assert runtime.source.watch_task is None


@pytest.mark.asyncio
@pytest.mark.parametrize("supports_pull", [False, True])
async def test_unsupported_watch_falls_back_only_when_pull_supported(watch_runtime, supports_pull) -> None:
    runtime = watch_runtime
    runtime.source.supports_watch_mode = False
    runtime.source.supports_pull_sync = supports_pull
    runtime.source.connection.settings["sources"]["pull_history"]["sync_interval_minutes"] = 0.1
    await runtime.contributor.sync_schedules()
    assert runtime.source.contexts == []
    assert len(runtime.scheduler.interval_calls) == int(supports_pull)
    if supports_pull:
        assert runtime.scheduler.interval_calls[0]["seconds"] == 60


@pytest.mark.asyncio
async def test_pull_interval_is_preserved_then_removed_when_watch_selected(watch_runtime) -> None:
    runtime = watch_runtime
    runtime.source.supports_pull_sync = True
    settings = runtime.source.connection.settings["sources"]["pull_history"]
    settings["sync_mode"] = "interval"
    await runtime.contributor.sync_schedules()
    assert runtime.source.contexts == []
    assert runtime.scheduler.interval_calls[0]["seconds"] == 300
    assert runtime.scheduler.repository.schedules
    settings["sync_mode"] = "watch"
    await runtime.contributor.sync_schedules()
    assert len(runtime.source.contexts) == 1
    assert len(runtime.scheduler.interval_calls) == 1
    assert runtime.scheduler.repository.schedules == {}


@pytest.mark.asyncio
async def test_executor_shutdown_drains_watches_before_stopping_jobs(watch_runtime) -> None:
    from magi.awareness.lifecycle import SourceSyncExecutorModule

    runtime = watch_runtime
    await runtime.contributor.sync_schedules()

    async def stop_executor():
        assert runtime.source.events == ["started", "cancelled", "drained"]

    executor = SimpleNamespace(stop=AsyncMock(side_effect=stop_executor))
    module = SourceSyncExecutorModule(runtime.context)
    module._executor = executor
    runtime.context.agent_runtime.source_sync_executor = executor
    await module.shutdown()
    executor.stop.assert_awaited_once()
    assert runtime.context.agent_runtime.source_sync_executor is None


@pytest.mark.asyncio
async def test_executor_shutdown_preserves_runtime_when_watch_stop_fails(watch_runtime, monkeypatch) -> None:
    from magi.awareness.lifecycle import SourceSyncExecutorModule

    runtime = watch_runtime
    await runtime.contributor.sync_schedules()
    executor = SimpleNamespace(stop=AsyncMock())
    module = SourceSyncExecutorModule(runtime.context)
    module._executor = executor
    runtime.context.agent_runtime.source_sync_executor = executor
    with monkeypatch.context() as patch:
        patch.setattr(runtime.source, "stop_watch", AsyncMock(side_effect=TimeoutError("Watch drain failed")))
        with pytest.raises(TimeoutError, match="Watch drain failed"):
            await module.shutdown()
    executor.stop.assert_not_awaited()
    assert runtime.context.agent_runtime.source_sync_executor is executor
    assert module._executor is executor
    await module.shutdown()
    executor.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_registration_shutdown_stops_watch_without_scheduler_binding(watch_runtime) -> None:
    from magi.awareness.lifecycle import SourceScheduleRegistrationModule

    runtime = watch_runtime
    module = SourceScheduleRegistrationModule(runtime.context)
    await module.init()
    runtime.context.scheduler.scheduler_service = None
    await module.shutdown()
    assert runtime.source.events == ["started", "cancelled", "drained"]
    assert runtime.context.agent_runtime.source_scheduler_contrib is None


@pytest.mark.asyncio
async def test_manual_source_sync_requested_after_clear_can_restore_history(tmp_path) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    ingestion_gateway.clear_generation = 2
    ingestion_gateway.clear_cutoff_at = 1_800_000_000.0
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(_PullHistorySource(), tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    await contrib._run_source_sync(
        schedule_id="source-sync-manual:pull-account:pull_history:test",
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        source_type="pull_history",
        manual=True,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.SOURCE_SYNC,
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        ),
        admitted_at=1_800_000_001.0,
        sync_payload={"connection_id": CONNECTION_ID},
    )

    assert len(ingestion_gateway.items) == 1
    assert ingestion_gateway.allow_pre_clear_events == [True]


@pytest.mark.asyncio
async def test_manual_source_sync_queued_before_clear_cannot_restore_history(tmp_path) -> None:
    scheduler_service = _FakeSchedulerService()
    ingestion_gateway = _FakeIngestionGateway()
    ingestion_gateway.clear_generation = 2
    ingestion_gateway.clear_cutoff_at = 1_800_000_000.0
    contrib = SourceSchedulerContrib(
        scheduler_service=scheduler_service,
        source_registry=_build_source_registry_with_source(_PullHistorySource(), tmp_path),
        plugin_manager=_FakePluginManager(),
        runtime_paths=RuntimePaths(tmp_path / "runtime"),
        get_config=lambda: None,
        ingestion_gateway=ingestion_gateway,
    )

    await contrib._run_source_sync(
        schedule_id="source-sync-manual:pull-account:pull_history:test",
        target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        source_type="pull_history",
        manual=True,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.SOURCE_SYNC,
            target_key=build_source_target_key(CONNECTION_ID, "pull_history"),
        ),
        admitted_at=1_799_999_999.0,
        sync_payload={"connection_id": CONNECTION_ID},
    )

    assert ingestion_gateway.items == []
    assert ingestion_gateway.governed_skip_count == 1
    assert ingestion_gateway.allow_pre_clear_events == [False]
