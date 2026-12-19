from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from contextlib import suppress

import pytest
from magi.plugins.process_runtime import PluginPermissionError

from magi.awareness.lifecycle import SourceSyncExecutorModule
from magi.awareness.source_ranges import MissingObservationTimeError
from magi.awareness.source_sync_executor import (
    SourceSyncExecutor,
    SourceSyncExecutorState,
)
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.scheduler import (
    ScheduleDefinition,
    ScheduledExecutionResult,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)
from magi.scheduler.repository import ScheduleRepository


def _build_source_schedule(
    *,
    plugin_id: str = "test-plugin",
    source_type: str = "test-source",
    target_payload: dict[str, object] | None = None,
) -> ScheduleDefinition:
    payload = {
        "plugin_id": plugin_id,
        "connection_id": "test-account",
        "source_type": source_type,
        "manual": False,
    }
    if target_payload:
        payload.update(target_payload)
    return ScheduleDefinition(
        schedule_id=f"source-sync:{payload['connection_id']}:{source_type}",
        target_type=ScheduledTargetType.SOURCE_SYNC,
        target_key=f"{payload['connection_id']}:{source_type}",
        trigger=TriggerDefinition(
            trigger_type=TriggerType.INTERVAL,
            config={"seconds": 300.0},
        ),
        target_payload=payload,
        metadata={"plugin_id": plugin_id, "source_type": source_type},
    )


async def _enqueue_job(repository: ScheduleRepository, schedule: ScheduleDefinition) -> str:
    await repository.upsert_schedule(schedule)
    admitted = await repository.enqueue_source_sync_execution(
        schedule=schedule,
        manual=False,
        started_at=time.time(),
    )
    assert admitted is not None
    return admitted.job_id


async def _wait_for_job_status(
    repository: ScheduleRepository,
    job_id: str,
    expected_status: str,
    *,
    timeout_seconds: float = 2.0,
) -> dict[str, object]:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        job = await repository.get_source_sync_job(job_id)
        if job is not None and job["status"] == expected_status:
            return job
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for source sync job {job_id} to reach {expected_status}")


async def _wait_for_worker_exit(worker_thread: threading.Thread) -> None:
    # Keep the owner loop available while the worker commits and closes its loop.
    await asyncio.to_thread(worker_thread.join, 10.0)
    assert not worker_thread.is_alive(), "Source sync worker did not finish after release"


async def _cleanup_released_executor(executor: SourceSyncExecutor) -> None:
    worker_thread = executor._thread
    with suppress(TimeoutError):
        await executor.stop()
    if worker_thread is not None:
        await asyncio.to_thread(worker_thread.join, 10.0)
        # Preserve the original test failure if cleanup also cannot finish.
        if worker_thread.is_alive():
            return
    await executor.stop()


def _load_execution_status(db_path, execution_id: str) -> tuple[str, str | None]:
    connection = sqlite3.connect(str(db_path))
    row = connection.execute(
        """
        SELECT status, result_message
        FROM schedule_executions
        WHERE execution_id = ?
        """,
        (execution_id,),
    ).fetchone()
    connection.close()
    assert row is not None
    return str(row[0]), str(row[1]) if row[1] is not None else None


class _StoppingExecutor:
    def __init__(self) -> None:
        self.state = SourceSyncExecutorState.STOPPING
        self.timeout = True

    async def stop(self) -> None:
        if self.timeout:
            raise TimeoutError("worker still running")
        self.state = SourceSyncExecutorState.STOPPED


@pytest.mark.asyncio
@pytest.mark.parametrize(("error", "code"), [
    (PermissionError(1, "Operation not permitted", "/protected/History"), "file_access_denied"),
    (PluginPermissionError("PermissionError: access denied", code="file_access_denied"), "file_access_denied"),
    (MissingObservationTimeError("Missing event time"), "missing_observation_time"),
])
async def test_terminal_failure_preserves_history_and_allows_a_new_sync(tmp_path, error, code):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    should_fail = True

    async def run_job(_job):
        if should_fail:
            raise error
        return ScheduledExecutionResult(success=True, message="completed")

    executor = SourceSyncExecutor(repository=repository, run_job=run_job, poll_interval_seconds=0.01)
    await executor.start()
    try:
        failed = await _wait_for_job_status(repository, job_id, "failed")
        assert failed["attempt_count"] == 1
        assert failed["stats"]["failure"]["code"] == code
        should_fail = False
        retry_id = await _enqueue_job(repository, schedule)
        await _wait_for_job_status(repository, retry_id, "success")
        rows, total = await repository.list_source_sync_jobs(schedule.target_key, limit=1)
        assert total == 2
        assert rows[0]["job_id"] == retry_id
        rows, _ = await repository.list_source_sync_jobs(schedule.target_key, limit=1, offset=1)
        assert rows[0]["status"] == "failed"
        assert rows[0]["stats"]["failure"]["code"] == code
        assert rows[0]["error"] == str(error)
        assert await repository.list_source_sync_jobs("another-connection") == ([], 0)
    finally:
        await executor.stop()


@pytest.mark.asyncio
async def test_source_sync_executor_claims_and_completes_queued_job(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    job = await repository.get_source_sync_job(job_id)
    assert job is not None
    execution_id = str(job["execution_id"])

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        assert job_record["job_id"] == job_id
        return ScheduledExecutionResult(
            success=True,
            message="source_sync_completed",
            next_cursor="cursor-2",
            watermark_ts=321.0,
            stats={"items": 1},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    target_state = await repository.get_target_state(schedule.target_type, schedule.target_key)
    execution_status, execution_message = _load_execution_status(db_path, execution_id)

    assert completed_job["result_message"] == "source_sync_completed"
    assert completed_job["next_cursor"] == "cursor-2"
    assert completed_job["watermark_ts"] == 321.0
    assert target_state.running is False
    assert target_state.last_cursor == "cursor-2"
    assert target_state.watermark_ts == 321.0
    assert execution_status == "success"
    assert execution_message == "source_sync_completed"


@pytest.mark.asyncio
async def test_source_sync_executor_paused_start_cannot_claim_before_resume(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    run_calls = 0

    async def run_job(_job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal run_calls
        run_calls += 1
        return ScheduledExecutionResult(success=True, message="resumed")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    await executor.start(paused=True)
    await asyncio.sleep(0.05)

    queued_job = await repository.get_source_sync_job(job_id)
    assert queued_job is not None
    assert queued_job["status"] == "queued"
    assert run_calls == 0

    executor.resume()
    await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    assert run_calls == 1


@pytest.mark.asyncio
async def test_source_sync_executor_runs_jobs_on_owner_loop(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    owner_loop = asyncio.get_running_loop()
    observed_loop_ids: list[int] = []

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        assert job_record["job_id"] == job_id
        observed_loop_ids.append(id(asyncio.get_running_loop()))
        return ScheduledExecutionResult(success=True, message="source_sync_completed")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    assert observed_loop_ids == [id(owner_loop)]


@pytest.mark.asyncio
async def test_source_sync_stop_timeout_retains_worker_and_blocks_restart(tmp_path, monkeypatch):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    run_started = asyncio.Event()
    release_run = asyncio.Event()
    settle_started = threading.Event()
    release_settle = threading.Event()
    run_calls = 0
    settle_success = repository.settle_source_sync_job_success

    async def gated_settle_success(*args, **kwargs):
        settle_started.set()
        await asyncio.to_thread(release_settle.wait)
        return await settle_success(*args, **kwargs)

    monkeypatch.setattr(repository, "settle_source_sync_job_success", gated_settle_success)

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal run_calls
        assert job_record["job_id"] == job_id
        run_calls += 1
        run_started.set()
        await release_run.wait()
        return ScheduledExecutionResult(success=True, message="released")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
        stop_timeout_seconds=0.2,
    )
    await executor.start()
    worker_thread = executor._thread
    assert worker_thread is not None
    worker_loop = executor._loop
    owner_loop = executor._owner_loop

    try:
        await asyncio.wait_for(run_started.wait(), timeout=10.0)
        with pytest.raises(TimeoutError, match="existing worker is still running"):
            await executor.stop()

        assert executor.state is SourceSyncExecutorState.STOPPING
        assert executor._thread is worker_thread
        assert worker_thread is not None and worker_thread.is_alive()
        assert executor._loop is worker_loop
        assert executor._owner_loop is owner_loop

        with pytest.raises(RuntimeError, match="still stopping"):
            await executor.start()
        assert run_calls == 1

        release_run.set()
        assert await asyncio.to_thread(settle_started.wait, 10.0)
        unsettled_job = await repository.get_source_sync_job(job_id)
        assert unsettled_job is not None and unsettled_job["status"] == "running"

        # Returning from run_job is not completion: settlement still owns the worker.
        with pytest.raises(TimeoutError, match="existing worker is still running"):
            await executor.stop()
        assert executor.state is SourceSyncExecutorState.STOPPING
        assert executor._thread is worker_thread and worker_thread.is_alive()
        assert executor._loop is worker_loop
        assert executor._owner_loop is owner_loop
        with pytest.raises(RuntimeError, match="still stopping"):
            await executor.start()
        assert run_calls == 1

        release_settle.set()
        await _wait_for_worker_exit(worker_thread)
        await executor.stop()
    finally:
        release_run.set()
        release_settle.set()
        await _cleanup_released_executor(executor)

    completed_job = await _wait_for_job_status(repository, job_id, "success")
    assert completed_job["result_message"] == "released"
    assert run_calls == 1
    assert executor.state is SourceSyncExecutorState.STOPPED
    assert executor._thread is None
    assert executor._loop is None
    assert executor._owner_loop is None


@pytest.mark.asyncio
async def test_source_sync_executor_can_restart_after_timed_out_worker_exits(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    executions = []
    run_started = asyncio.Event()
    release_run = asyncio.Event()

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        executions.append(job_record["job_id"])
        run_started.set()
        await release_run.wait()
        return ScheduledExecutionResult(success=True, message="released")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
        stop_timeout_seconds=0.2,
    )
    await executor.start()
    worker_thread = executor._thread
    assert worker_thread is not None
    try:
        await asyncio.wait_for(run_started.wait(), timeout=10.0)
        with pytest.raises(TimeoutError):
            await executor.stop()

        release_run.set()
        await _wait_for_worker_exit(worker_thread)
        first = await repository.get_source_sync_job(job_id)
        assert first is not None and first["status"] == "success"
        assert first["result_message"] == "released"

        # start() must reap the exited worker even without another stop() call.
        assert executor._thread is worker_thread
        second_job_id = await _enqueue_job(repository, schedule)
        await executor.start()
        assert executor.state is SourceSyncExecutorState.RUNNING
        assert executor._thread is not worker_thread
        second = await _wait_for_job_status(repository, second_job_id, "success")
        assert second["result_message"] == "released"
        assert executions == [job_id, second_job_id]
    finally:
        release_run.set()
        await _cleanup_released_executor(executor)
    assert executor.state is SourceSyncExecutorState.STOPPED
    await executor.stop()
    assert executor.state is SourceSyncExecutorState.STOPPED


@pytest.mark.asyncio
async def test_executor_module_keeps_timed_out_worker_for_later_shutdown() -> None:
    context = RuntimeBootstrapContext()
    module = SourceSyncExecutorModule(context)
    executor = _StoppingExecutor()
    module._executor = executor
    context.agent_runtime.source_sync_executor = executor

    with pytest.raises(TimeoutError, match="worker still running"):
        await module.shutdown()

    assert module._executor is executor
    assert context.agent_runtime.source_sync_executor is executor

    executor.timeout = False
    await module.shutdown()

    assert module._executor is None
    assert context.agent_runtime.source_sync_executor is None


@pytest.mark.asyncio
async def test_executor_module_rejects_restart_while_previous_worker_is_stopping() -> None:
    context = RuntimeBootstrapContext()
    module = SourceSyncExecutorModule(context)
    executor = _StoppingExecutor()
    module._executor = executor
    context.agent_runtime.source_sync_executor = executor

    with pytest.raises(RuntimeError, match="has not stopped"):
        await module.init()

    assert module._executor is executor
    assert context.agent_runtime.source_sync_executor is executor


@pytest.mark.asyncio
async def test_source_sync_success_triggers_l3_backfill(tmp_path, monkeypatch):
    """After a successful sync, the executor best-effort backfills L3 over the
    synced source's L1 event window (min/max timestamp from summarize_event_sources)."""
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)

    backfill_calls: list[dict[str, object]] = []
    summarize_calls: list[dict[str, object]] = []

    async def _fake_backfill(**kwargs):
        backfill_calls.append(kwargs)
        return {"generated": [], "skipped_existing": 0, "skipped_sparse": 0}

    async def _fake_summarize_event_sources(**kwargs):
        summarize_calls.append(kwargs)
        return [
            {
                "source": "test-source",
                "event_count": 5,
                "avg_importance": 0.5,
                "min_timestamp": 1000.0,
                "max_timestamp": 2000.0,
            }
        ]

    class _FakeL1:
        summarize_event_sources = staticmethod(_fake_summarize_event_sources)

    class _FakeUnifiedMemory:
        l1 = _FakeL1()
        backfill_l3_gaps = staticmethod(_fake_backfill)

    fake_um = _FakeUnifiedMemory()
    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: fake_um,
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        assert job_record["job_id"] == job_id
        return ScheduledExecutionResult(success=True, message="source_sync_completed")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    # Backfill is fired after the success commit; give the executor loop a beat.
    deadline = time.time() + 2.0
    while time.time() < deadline and not backfill_calls:
        await asyncio.sleep(0.02)
    await executor.stop()

    assert summarize_calls, "summarize_event_sources was not called"
    assert summarize_calls[0]["source_filters"] == ["test-source"]
    assert len(backfill_calls) == 1
    assert backfill_calls[0]["range_start"] == 1000.0
    assert backfill_calls[0]["range_end"] == 2000.0
    assert backfill_calls[0]["max_periods"] == 4


@pytest.mark.asyncio
async def test_source_sync_l3_backfill_does_not_block_next_source_job(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    first_schedule = _build_source_schedule(source_type="slow-backfill-source")
    second_schedule = _build_source_schedule(source_type="next-source")
    first_job_id = await _enqueue_job(repository, first_schedule)
    second_job_id = await _enqueue_job(repository, second_schedule)
    backfill_started = threading.Event()
    release_backfill = threading.Event()

    class _FakeL1:
        async def summarize_event_sources(self, **kwargs):
            return [
                {
                    "source": "slow-backfill-source",
                    "event_count": 5,
                    "avg_importance": 0.5,
                    "min_timestamp": 1000.0,
                    "max_timestamp": 2000.0,
                }
            ]

    class _FakeUnifiedMemory:
        l1 = _FakeL1()

        async def backfill_l3_gaps(self, **kwargs):
            backfill_started.set()
            await asyncio.to_thread(release_backfill.wait)
            return {"generated": [], "skipped_existing": 0, "skipped_sparse": 0}

    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: _FakeUnifiedMemory(),
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message=f"completed:{job_record['source_type']}")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    try:
        await executor.start()
        await _wait_for_job_status(repository, first_job_id, "success")
        assert await asyncio.to_thread(backfill_started.wait, 1.0)

        second_job = await _wait_for_job_status(
            repository,
            second_job_id,
            "success",
            timeout_seconds=0.3,
        )
    finally:
        release_backfill.set()
        await executor.stop()

    assert second_job["result_message"] == "completed:next-source"


@pytest.mark.asyncio
async def test_source_sync_success_triggers_l2_derive(tmp_path, monkeypatch):
    """After a successful sync, execute_schedule_async is called with SCHEDULE_ID_L2_DERIVE."""
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)

    derive_calls: list[tuple] = []

    async def _fake_execute_schedule_async(schedule_id: str, *, manual: bool = True, **kwargs):
        derive_calls.append((schedule_id, manual))
        return ScheduledExecutionResult(success=True, message="queued", stats={})

    class _FakeSchedulerService:
        execute_schedule_async = staticmethod(_fake_execute_schedule_async)

    # Patch get_unified_memory to avoid RuntimeError in _backfill_l3_after_sync
    class _FakeL1:
        async def summarize_event_sources(self, **kwargs):
            return []

    class _FakeUnifiedMemory:
        l1 = _FakeL1()

    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: _FakeUnifiedMemory(),
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message="source_sync_completed")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        scheduler_service=_FakeSchedulerService(),
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    # L2 trigger fires after the success commit; give the executor loop a beat.
    deadline = time.time() + 2.0
    while time.time() < deadline and not derive_calls:
        await asyncio.sleep(0.02)
    await executor.stop()

    from magi.memory.l2.derive_schedule import SCHEDULE_ID_L2_DERIVE

    assert len(derive_calls) == 1, f"Expected 1 L2 derive call, got {len(derive_calls)}"
    assert derive_calls[0] == (SCHEDULE_ID_L2_DERIVE, True)


@pytest.mark.asyncio
async def test_source_sync_has_more_queues_continuation_and_defers_derivations(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)

    derive_calls: list[str] = []
    summarize_calls: list[dict[str, object]] = []
    second_started = asyncio.Event()
    release_second = asyncio.Event()
    run_job_ids: list[str] = []

    async def _fake_execute_schedule_async(schedule_id: str, *, manual: bool = True, **kwargs):
        derive_calls.append(schedule_id)
        return ScheduledExecutionResult(success=True, message="queued", stats={})

    class _FakeSchedulerService:
        execute_schedule_async = staticmethod(_fake_execute_schedule_async)

    class _FakeL1:
        async def summarize_event_sources(self, **kwargs):
            summarize_calls.append(kwargs)
            return [
                {
                    "source": "test-source",
                    "event_count": 5,
                    "avg_importance": 0.5,
                    "min_timestamp": 1000.0,
                    "max_timestamp": 2000.0,
                }
            ]

    class _FakeUnifiedMemory:
        l1 = _FakeL1()

        async def backfill_l3_gaps(self, **kwargs):
            return {"generated": [], "skipped_existing": 0, "skipped_sparse": 0}

    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: _FakeUnifiedMemory(),
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        run_job_ids.append(str(job_record["job_id"]))
        if len(run_job_ids) == 1:
            assert job_record["job_id"] == job_id
            return ScheduledExecutionResult(
                success=True,
                message="source_sync_completed",
                next_cursor="cursor-2",
                stats={"source_change_count": 200, "has_more": True},
            )
        second_started.set()
        await release_second.wait()
        return ScheduledExecutionResult(
            success=True,
            message="source_sync_completed",
            next_cursor="cursor-3",
            stats={"source_change_count": 0, "has_more": False},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        scheduler_service=_FakeSchedulerService(),
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    await asyncio.wait_for(second_started.wait(), timeout=2.0)
    continuation = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    assert continuation is not None
    continuation_job_id = str(continuation["job_id"])
    assert continuation_job_id != job_id
    assert continuation["status"] == "running"
    assert str(continuation["schedule_id"]).startswith(
        "source-sync-continuation:test-plugin:test-source:"
    )
    assert continuation["payload"] == {
        "plugin_id": "test-plugin",
        "connection_id": "test-account",
        "source_type": "test-source",
        "manual": False,
        "post_sync_maintenance_pending": True,
    }
    assert summarize_calls == []
    assert derive_calls == []

    release_second.set()
    await _wait_for_job_status(repository, continuation_job_id, "success")
    deadline = time.time() + 2.0
    while time.time() < deadline and not derive_calls:
        await asyncio.sleep(0.02)
    await executor.stop()

    assert run_job_ids == [job_id, continuation_job_id]
    assert len(summarize_calls) == 1
    assert len(derive_calls) == 1


@pytest.mark.asyncio
async def test_source_sync_continuation_preserves_backfill_request(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    sync_request = {
        "mode": "backfill",
        "backfill_scope": "last_30_days",
        "backfill_days": 30,
    }
    schedule = _build_source_schedule(target_payload={"sync_request": sync_request})
    job_id = await _enqueue_job(repository, schedule)
    run_jobs: list[dict[str, object]] = []

    class _FakeL1:
        async def summarize_event_sources(self, **kwargs):
            return []

    class _FakeUnifiedMemory:
        l1 = _FakeL1()

    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: _FakeUnifiedMemory(),
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        run_jobs.append(job_record)
        assert dict(job_record["payload"])["sync_request"] == sync_request
        if len(run_jobs) > 1:
            return ScheduledExecutionResult(
                success=True,
                message="source_sync_completed",
                next_cursor="cursor-3",
                stats={"items": 20, "has_more": False},
            )
        return ScheduledExecutionResult(
            success=True,
            message="source_sync_completed",
            next_cursor="cursor-2",
            stats={"items": 200, "has_more": True},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        scheduler_service=None,
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    deadline = time.time() + 2.0
    continuation = None
    while time.time() < deadline:
        latest = await repository.get_latest_source_sync_job(
            schedule.target_type,
            schedule.target_key,
        )
        if latest is not None and latest["job_id"] != job_id and latest["status"] == "success":
            continuation = latest
            break
        await asyncio.sleep(0.02)
    await executor.stop()

    assert continuation is not None
    assert len(run_jobs) == 2
    assert str(continuation["schedule_id"]).startswith(
        "source-sync-continuation:test-plugin:test-source:"
    )
    assert dict(continuation["payload"])["sync_request"] == sync_request


@pytest.mark.asyncio
async def test_first_context_source_sync_does_not_queue_continuation(tmp_path, monkeypatch):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule(target_payload={"first_context": True})
    job_id = await _enqueue_job(repository, schedule)

    class _FakeSchedulerService:
        async def execute_schedule_async(self, *args, **kwargs):
            return ScheduledExecutionResult(success=True, message="queued", stats={})

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        assert job_record["job_id"] == job_id
        assert dict(job_record["payload"])["first_context"] is True
        return ScheduledExecutionResult(
            success=True,
            message="source_sync_completed",
            next_cursor="cursor-2",
            stats={"items": 200, "has_more": True},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        scheduler_service=_FakeSchedulerService(),
        poll_interval_seconds=0.01,
    )
    await executor.start()
    await _wait_for_job_status(repository, job_id, "success")
    await asyncio.sleep(0.05)
    await executor.stop()

    outstanding = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    latest = await repository.get_latest_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    assert outstanding is None
    assert latest is not None
    assert latest["job_id"] == job_id


@pytest.mark.asyncio
async def test_source_sync_l2_derive_trigger_failure_does_not_fail_sync(tmp_path, monkeypatch):
    """A raising scheduler does not fail the committed sync — trigger is fully guarded."""
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)

    triggers = []
    executions = []
    triggered = asyncio.Event()

    async def _raising_execute_schedule_async(schedule_id: str, **kwargs):
        triggers.append((schedule_id, kwargs))
        triggered.set()
        raise RuntimeError("scheduler exploded")

    class _BrokenSchedulerService:
        execute_schedule_async = staticmethod(_raising_execute_schedule_async)

    class _FakeL1:
        async def summarize_event_sources(self, **kwargs):
            return []

    class _FakeUnifiedMemory:
        l1 = _FakeL1()

    monkeypatch.setattr(
        "magi.memory.provider.get_unified_memory",
        lambda: _FakeUnifiedMemory(),
    )

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        executions.append(job_record["job_id"])
        return ScheduledExecutionResult(success=True, message="source_sync_completed")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        scheduler_service=_BrokenSchedulerService(),
        poll_interval_seconds=0.01,
    )
    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await asyncio.wait_for(triggered.wait(), timeout=2)
    triggered.clear()
    second_job_id = await _enqueue_job(repository, schedule)
    second = await _wait_for_job_status(repository, second_job_id, "success")
    await asyncio.wait_for(triggered.wait(), timeout=2)
    await executor.stop()
    from magi.memory.l2.derive_schedule import SCHEDULE_ID_L2_DERIVE

    assert triggers == [(SCHEDULE_ID_L2_DERIVE, {"manual": True})] * 2
    assert executions == [job_id, second_job_id]
    assert second["result_message"] == "source_sync_completed"

    # The sync must still be committed as success despite the scheduler crash
    assert completed_job["result_message"] == "source_sync_completed"
    assert completed_job["status"] == "success"


@pytest.mark.asyncio
async def test_source_sync_executor_recovers_recent_running_job_on_startup(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="stale-executor")
    assert claimed is not None

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(
            success=True,
            message="recovered",
            stats={"items": 1},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
    )
    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    assert completed_job["result_message"] == "recovered"
    assert completed_job["attempt_count"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RuntimeError("temporary source failure"), ValueError("temporary parse failure")])
async def test_source_sync_executor_retries_transient_failure_until_success(tmp_path, error):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    job = await repository.get_source_sync_job(job_id)
    assert job is not None
    execution_id = str(job["execution_id"])
    attempt_count = 0

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            raise error
        return ScheduledExecutionResult(
            success=True,
            message="recovered",
            stats={"items": 1},
        )

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=60,
        retry_base_seconds=0.1,
        max_attempts=3,
    )
    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    execution_status, execution_message = _load_execution_status(db_path, execution_id)
    target_state = await repository.get_target_state(schedule.target_type, schedule.target_key)
    assert attempt_count == 2
    assert completed_job["attempt_count"] == 2
    assert completed_job["error"] is None
    assert execution_status == "success"
    assert execution_message == "recovered"
    assert target_state.running is False
    assert target_state.last_error is None


@pytest.mark.asyncio
async def test_source_sync_executor_fails_after_retry_budget_is_exhausted(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    job = await repository.get_source_sync_job(job_id)
    assert job is not None
    execution_id = str(job["execution_id"])
    attempt_count = 0

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal attempt_count
        attempt_count += 1
        raise RuntimeError("persistent source failure")

    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
        retry_base_seconds=0.0,
        max_attempts=3,
    )
    await executor.start()
    failed_job = await _wait_for_job_status(repository, job_id, "failed")
    await executor.stop()

    execution_status, execution_message = _load_execution_status(db_path, execution_id)
    target_state = await repository.get_target_state(schedule.target_type, schedule.target_key)
    assert attempt_count == 3
    assert failed_job["attempt_count"] == 3
    assert failed_job["error"] == "persistent source failure"
    assert execution_status == "failed"
    assert execution_message is None
    assert target_state.running is False
    assert target_state.last_error == "persistent source failure"


@pytest.mark.asyncio
async def test_source_sync_executor_retries_when_success_settlement_is_temporarily_unavailable(
    tmp_path,
    monkeypatch,
):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    run_attempts = 0
    settlement_attempts = 0
    settle_success = repository.settle_source_sync_job_success

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal run_attempts
        run_attempts += 1
        return ScheduledExecutionResult(success=True, message="committed")

    async def flaky_settle_success(*args, **kwargs):
        nonlocal settlement_attempts
        settlement_attempts += 1
        if settlement_attempts == 1:
            raise RuntimeError("scheduler database temporarily unavailable")
        return await settle_success(*args, **kwargs)

    monkeypatch.setattr(
        repository,
        "settle_source_sync_job_success",
        flaky_settle_success,
    )
    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
        retry_base_seconds=0.0,
        max_attempts=3,
    )

    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    assert run_attempts == 2
    assert settlement_attempts == 2
    assert completed_job["attempt_count"] == 2


@pytest.mark.asyncio
async def test_source_sync_executor_recovers_when_failure_settlement_is_interrupted(
    tmp_path,
    monkeypatch,
):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    job_id = await _enqueue_job(repository, schedule)
    run_attempts = 0
    settlement_attempts = 0
    settle_failure = repository.settle_source_sync_job_failure

    async def run_job(job_record: dict[str, object]) -> ScheduledExecutionResult:
        nonlocal run_attempts
        run_attempts += 1
        if run_attempts == 1:
            raise RuntimeError("temporary source failure")
        return ScheduledExecutionResult(success=True, message="recovered")

    async def flaky_settle_failure(*args, **kwargs):
        nonlocal settlement_attempts
        settlement_attempts += 1
        if settlement_attempts == 1:
            raise RuntimeError("scheduler database temporarily unavailable")
        return await settle_failure(*args, **kwargs)

    monkeypatch.setattr(
        repository,
        "settle_source_sync_job_failure",
        flaky_settle_failure,
    )
    executor = SourceSyncExecutor(
        repository=repository,
        run_job=run_job,
        poll_interval_seconds=0.01,
        retry_base_seconds=0.0,
        max_attempts=3,
    )

    await executor.start()
    completed_job = await _wait_for_job_status(repository, job_id, "success")
    await executor.stop()

    assert run_attempts == 2
    assert settlement_attempts == 1
    assert completed_job["attempt_count"] == 2

@pytest.mark.asyncio
async def test_empty_sync_skips_maintenance(tmp_path, monkeypatch):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    job_id = await _enqueue_job(repository, _build_source_schedule())
    job = await repository.claim_next_source_sync_job(claimed_by="test")
    assert job["job_id"] == job_id

    async def empty(_job):
        return ScheduledExecutionResult(success=True, stats={"source_change_count": 0})

    executor = SourceSyncExecutor(repository=repository, run_job=empty)
    executor._owner_loop = asyncio.get_running_loop()
    executor._execution_lock = asyncio.Lock()
    scheduled = []
    monkeypatch.setattr(executor, "_queue_post_sync_maintenance", scheduled.append)
    await executor._execute_job(job)
    assert (await repository.get_source_sync_job(job_id))["status"] == "success"
    assert scheduled == []

@pytest.mark.asyncio
async def test_source_worker_waits_for_persisted_retry_deadline_on_restart(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    job_id = await _enqueue_job(repository, _build_source_schedule())
    await repository.claim_next_source_sync_job(claimed_by="previous-process")
    failed_at = time.time()
    await repository.settle_source_sync_job_failure(
        job_id, error="temporary", failed_at=failed_at, retry_delay_seconds=0.3,
        max_attempts=3, scheduler_job_id=None,
    )
    calls = []

    async def run_job(job):
        calls.append(time.time())
        return ScheduledExecutionResult(success=True, stats={"source_change_count": 0})

    executor = SourceSyncExecutor(repository=repository, run_job=run_job, poll_interval_seconds=60)
    await executor.start()
    try:
        await _wait_for_job_status(repository, job_id, "success", timeout_seconds=4)
        assert len(calls) == 1 and calls[0] >= failed_at + 0.3
    finally:
        await executor.stop()
