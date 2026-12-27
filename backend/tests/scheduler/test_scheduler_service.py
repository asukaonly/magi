from __future__ import annotations

import asyncio
import sqlite3
import time
from unittest.mock import AsyncMock

import pytest

from magi.scheduler import (
    ScheduleDefinition,
    SchedulerDataClearInProgressError,
    SchedulerService,
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)


@pytest.mark.asyncio
async def test_handler_reported_failure_preserves_last_success_and_cursor(tmp_path):
    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    handler = AsyncMock(side_effect=[
        ScheduledExecutionResult(success=True, message="ok", next_cursor="accepted", watermark_ts=100.0),
        ScheduledExecutionResult(
            success=False, message="maintenance_failed", next_cursor="invalid", watermark_ts=999.0,
            stats={"error": "Storage unavailable", "processed": 2},
        ),
    ])
    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="maintenance", target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global", seconds=3600, target_payload={},
        )
        await service.trigger_now("maintenance")
        successful_state = await service.get_target_state(ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global")
        result = await service.execute_schedule("maintenance", manual=True)
        state = await service.get_target_state(ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global")
        executions = await service.repository.list_executions(schedule_id="maintenance")
        assert result.success is False
        assert executions[0]["status"] == "failed"
        assert executions[0]["error"] == "Storage unavailable"
        assert executions[0]["stats"] == {"error": "Storage unavailable", "processed": 2}
        assert executions[0]["next_cursor"] is None
        assert executions[0]["watermark_ts"] is None
        assert state.last_error == "Storage unavailable"
        assert state.last_success_at == successful_state.last_success_at
        assert state.last_cursor == "accepted"
        assert state.watermark_ts == 100.0
        assert state.stats == {"error": "Storage unavailable", "processed": 2}
        assert state.running is False
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_due_job_waits_for_activation_before_execution(tmp_path):
    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    from magi.core.container import get_container

    provider = get_container().scheduler_service
    provider.override(service)
    executed = asyncio.Event()
    calls = []

    async def handler(context):
        calls.append((context.schedule.schedule_id, context.schedule.target_payload))
        executed.set()
        return ScheduledExecutionResult(success=True)

    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start(paused=True)
    try:
        await service.schedule_once(
            schedule_id="due",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            run_at=time.time() - 1,
            target_payload={"prepared": True},
        )
        job = service._scheduler.get_job("due")
        assert job is not None and job.next_run_time.timestamp() < time.time()
        service._scheduler.wakeup()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(executed.wait(), timeout=0.1)
        assert calls == []
        assert await service.repository.list_executions(schedule_id="due") == []
        await service.activate()
        await asyncio.wait_for(executed.wait(), timeout=2)

        async def wait_for_receipt():
            while True:
                rows = await service.repository.list_executions(schedule_id="due")
                if rows and rows[0]["status"] == "success":
                    return rows
                await asyncio.sleep(0.01)

        assert len(await asyncio.wait_for(wait_for_receipt(), 2)) == 1
        assert calls == [("due", {"prepared": True})]
    finally:
        await service.stop()
        provider.reset_last_overriding()


@pytest.mark.asyncio
async def test_identical_schedule_registration_skips_persistent_writes(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="stable",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300.0,
            target_payload={"scope": "all"},
        )
        upsert_schedule = AsyncMock(wraps=service.repository.upsert_schedule)
        upsert_job = AsyncMock(wraps=service._upsert_job)
        service.repository.upsert_schedule = upsert_schedule
        service._upsert_job = upsert_job

        await service.schedule_interval(
            schedule_id="stable",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300.0,
            target_payload={"scope": "all"},
        )

        upsert_schedule.assert_not_awaited()
        upsert_job.assert_not_awaited()
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_scheduler_service_persists_and_restores_interval_jobs(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    handled: list[str] = []

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        handled.append(context.schedule.schedule_id)
        return ScheduledExecutionResult(success=True, message="ok")

    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()

    await service.schedule_interval(
        schedule_id="l2-maintenance-1",
        target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
        target_key="global",
        seconds=300.0,
        target_payload={},
    )
    await service.trigger_now("l2-maintenance-1")

    schedule = await service.repository.get_schedule("l2-maintenance-1")
    state = await service.get_target_state(ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global")

    assert schedule is not None
    assert schedule.trigger.trigger_type.value == "interval"
    assert schedule.job_id == "l2-maintenance-1"
    assert handled == ["l2-maintenance-1"]
    assert state.last_success_at is not None
    # next_run_at is NOT persisted in target_state; it is only available via
    # get_schedule_runtime_state (jobstore-sourced). get_target_state returns None.
    assert state.next_run_at is None

    await service.stop()

    restored = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    restored.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await restored.start()

    restored_schedule = await restored.repository.get_schedule("l2-maintenance-1")

    assert restored_schedule is not None
    assert restored._scheduler.get_job("l2-maintenance-1") is not None

    await restored.stop()


@pytest.mark.asyncio
async def test_reregistering_interval_job_preserves_next_run(tmp_path):
    """Re-registering an already-scheduled interval job must NOT reset its
    next_run to now+interval.

    Regression for #85: long-interval maintenance (24h) was starved because every
    app start re-upserts the job with ``replace_existing=True``, which recomputes
    next_run = now + interval. Desktop restarts more often than the interval, so the
    countdown never elapsed and L2 maintenance never ran.
    """
    import datetime

    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message="ok")

    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="m",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=86_400.0,
            target_payload={},
        )
        # Simulate a job partway through its 24h countdown (~100s left), as the
        # persistent jobstore holds after the app has been running for a while.
        sentinel = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=100)
        service._scheduler.modify_job("m", next_run_time=sentinel)
        before = service._scheduler.get_job("m").next_run_time

        # Re-registration on the next app start (what _restore_persisted_jobs does).
        schedule = await service.repository.get_schedule("m")
        await service._upsert_job(schedule)

        after = service._scheduler.get_job("m").next_run_time
        # Bug: `after` resets to ~now+86400 (diff ~86300s). Fixed: preserved (~0s).
        assert abs((after - before).total_seconds()) < 5, (
            f"next_run was reset on re-registration: before={before} after={after}"
        )
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_interval_jobs_are_configured_to_catch_up_missed_runs(tmp_path):
    """Scheduled jobs must catch up a run that came due while the app was down
    (misfire_grace_time=None) instead of skipping it (#85). The default 120s grace
    drops runs missed during downtime — the common case on a desktop app that is
    only open for part of the day, so a 24h job would otherwise never run.
    """
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message="ok")

    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="m",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=86_400.0,
            target_payload={},
        )
        job = service._scheduler.get_job("m")
        assert job is not None
        # None => an overdue run fires on the next start (caught up, coalesced to
        # one), rather than being dropped past the 120s default grace.
        assert job.misfire_grace_time is None, (
            f"missed runs would be skipped: misfire_grace_time={job.misfire_grace_time}"
        )
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_schedule_replacement_updates_persisted_and_live_triggers(tmp_path):
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.date import DateTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    target = ScheduledTargetType.MEMORY_L2_MAINTENANCE
    await service.start(paused=True)
    try:
        run_at = time.time() + 60
        await service.schedule_once(
            schedule_id="once",
            target_type=target,
            target_key="global",
            run_at=run_at,
            target_payload={},
        )
        once = await service.repository.get_schedule("once")
        job = service._scheduler.get_job("once")
        assert once.trigger.trigger_type is TriggerType.ONCE
        assert isinstance(job.trigger, DateTrigger)
        assert job.next_run_time.timestamp() == pytest.approx(run_at, abs=0.001)
        await service.schedule_cron(
            schedule_id="replaced",
            target_type=target,
            target_key="global",
            cron={"minute": "15", "hour": "8"},
            target_payload={"revision": "cron"},
        )
        cron = await service.repository.get_schedule("replaced")
        job = service._scheduler.get_job("replaced")
        assert cron.trigger.trigger_type is TriggerType.CRON
        assert cron.trigger.config == {"minute": "15", "hour": "8"}
        assert isinstance(job.trigger, CronTrigger)
        assert (job.next_run_time.hour, job.next_run_time.minute) == (8, 15)
        await service.schedule_interval(
            schedule_id="replaced",
            target_type=target,
            target_key="global",
            seconds=120,
            target_payload={"revision": "interval"},
        )
        replaced = await service.repository.get_schedule("replaced")
        job = service._scheduler.get_job("replaced")
        assert replaced.trigger.trigger_type is TriggerType.INTERVAL
        assert replaced.trigger.config["seconds"] == 120
        assert replaced.target_payload == {"revision": "interval"}
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval.total_seconds() == 120
        assert {job.id for job in service._scheduler.get_jobs()} == {"once", "replaced"}
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_busy_once_schedule_is_rescheduled_in_place(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    target_type = ScheduledTargetType.MEMORY_L2_MAINTENANCE
    target_key = "busy-once"
    await service.start()
    try:
        assert await service.repository.acquire_target_lock(target_type, target_key)
        await service.schedule_once(
            schedule_id="busy-once-retry",
            target_type=target_type,
            target_key=target_key,
            run_at=time.time() + 60.0,
            target_payload={},
        )

        result = await service.execute_schedule("busy-once-retry")

        assert result.message == "target_busy"
        schedules = await service.repository.list_schedules(enabled_only=False)
        assert [item.schedule_id for item in schedules] == ["busy-once-retry"]
        retry = schedules[0]
        assert retry.metadata["_busy_once_retry_count"] == 1
        assert service._scheduler.get_job("busy-once-retry") is not None
        assert await service.repository.get_schedule_next_run_at(retry) is not None
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_busy_once_retry_cannot_overwrite_concurrent_earlier_schedule(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    await service.start()
    try:
        now = time.time()
        busy = await service.schedule_once(
            schedule_id="busy-race",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="busy-race",
            run_at=now + 60.0,
            target_payload={},
            metadata={"_busy_once_retry_count": 5},
        )

        busy_read = asyncio.Event()
        release_busy = asyncio.Event()
        original_get_schedule = service.repository.get_schedule

        async def _pause_busy_read(schedule_id):  # type: ignore[no-untyped-def]
            schedule = await original_get_schedule(schedule_id)
            task = asyncio.current_task()
            if task is not None and task.get_name() == "busy-reschedule-race":
                busy_read.set()
                await release_busy.wait()
            return schedule

        monkeypatch.setattr(service.repository, "get_schedule", _pause_busy_read)
        busy_task = asyncio.create_task(
            service._reschedule_busy_once(busy),
            name="busy-reschedule-race",
        )
        await asyncio.wait_for(busy_read.wait(), timeout=2.0)
        busy_holds_schedule_lock = service._schedule_lock.locked()
        earlier_run_at = now + 10.0
        earlier_task = asyncio.create_task(
            service.schedule_once_earliest(
                schedule_id="busy-race",
                target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
                target_key="busy-race",
                run_at=earlier_run_at,
                target_payload={"source": "correction_retry"},
            )
        )
        if not busy_holds_schedule_lock:
            await asyncio.wait_for(asyncio.shield(earlier_task), timeout=2.0)
        release_busy.set()
        await asyncio.wait_for(asyncio.gather(busy_task, earlier_task), timeout=2.0)

        stored = await original_get_schedule("busy-race")
        assert stored is not None
        next_run_at = await service.repository.get_schedule_next_run_at(stored)
        assert next_run_at is not None
        assert abs(next_run_at - earlier_run_at) < 1.0
        assert stored.target_payload == {"source": "correction_retry"}
    finally:
        release_busy.set()
        await service.stop()


@pytest.mark.asyncio
async def test_schedule_once_earliest_is_atomic_under_concurrency(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    await service.start()
    try:
        now = time.time()
        await asyncio.gather(
            *(
                service.schedule_once_earliest(
                    schedule_id="earliest-once",
                    target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
                    target_key="earliest",
                    run_at=now + offset,
                    target_payload={"offset": offset},
                )
                for offset in (30, 10, 20, 40, 15, 25)
            )
        )

        schedule = await service.repository.get_schedule("earliest-once")
        assert schedule is not None
        next_run_at = await service.repository.get_schedule_next_run_at(schedule)
        assert next_run_at is not None
        assert abs(next_run_at - (now + 10)) < 1.0
        assert schedule.target_payload == {"offset": 10}
        assert schedule.job_id == "earliest-once"
        assert service._scheduler.get_job(
            "earliest-once"
        ).next_run_time.timestamp() == pytest.approx(next_run_at, abs=0.001)
        assert [job.id for job in service._scheduler.get_jobs()] == ["earliest-once"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_consumed_once_handler_can_reschedule_same_identifier(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    replacement_run_at = 0.0

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        nonlocal replacement_run_at
        replacement_run_at = time.time() + 60.0
        await service.schedule_once_earliest(
            schedule_id=context.schedule.schedule_id,
            target_type=context.schedule.target_type,
            target_key=context.schedule.target_key,
            run_at=replacement_run_at,
            target_payload=context.schedule.target_payload,
        )
        return ScheduledExecutionResult(success=True, message="retry_scheduled")

    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()
    try:
        await service.schedule_once(
            schedule_id="self-rescheduling-once",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="self-rescheduling-once",
            run_at=time.time() + 30.0,
            target_payload={},
        )
        # APScheduler removes a date job before dispatching it. Keep the durable
        # definition to reproduce the state observed by the running handler.
        service._scheduler.remove_job("self-rescheduling-once")

        result = await service.execute_schedule("self-rescheduling-once")

        assert result.message == "retry_scheduled"
        replacement = await service.repository.get_schedule("self-rescheduling-once")
        assert replacement is not None
        next_run_at = await service.repository.get_schedule_next_run_at(replacement)
        assert next_run_at is not None
        assert abs(next_run_at - replacement_run_at) < 1.0
        assert service._scheduler.get_job("self-rescheduling-once") is not None
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_unschedule_clears_stale_target_errors(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        raise RuntimeError("boom")

    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()

    await service.schedule_interval(
        schedule_id="maintenance-error",
        target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
        target_key="global",
        seconds=300.0,
        target_payload={},
    )

    with pytest.raises(RuntimeError):
        await service.trigger_now("maintenance-error")

    failed_state = await service.get_target_state(
        ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global"
    )
    assert failed_state.last_error == "boom"

    await service.unschedule("maintenance-error")
    cleared_state = await service.get_target_state(
        ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global"
    )

    assert cleared_state.last_error is None
    assert cleared_state.scheduler_job_id is None
    assert cleared_state.next_run_at is None

    await service.stop()


@pytest.mark.asyncio
async def test_scheduler_service_persists_execution_history_rows(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        if context.schedule.target_key == "failed":
            raise RuntimeError("planned failure")
        return ScheduledExecutionResult(success=True, message="ok", stats={"runs": 1})

    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()

    await service.schedule_interval(
        schedule_id="maintenance-success",
        target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
        target_key="ok",
        seconds=300.0,
        target_payload={},
    )
    await service.schedule_interval(
        schedule_id="maintenance-failed",
        target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
        target_key="failed",
        seconds=300.0,
        target_payload={},
    )

    await service.trigger_now("maintenance-success")
    with pytest.raises(RuntimeError):
        await service.trigger_now("maintenance-failed")

    await service.stop()

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.execute(
        """
        SELECT schedule_id, status, result_message, error, duration_ms
        FROM schedule_executions
        ORDER BY started_at ASC
        """
    )
    rows = cur.fetchall()
    conn.close()

    assert len(rows) == 2
    assert rows[0][0] == "maintenance-success"
    assert rows[0][1] == "success"
    assert rows[0][2] == "ok"
    assert rows[0][3] is None
    assert rows[0][4] is not None
    assert rows[1][0] == "maintenance-failed"
    assert rows[1][1] == "failed"
    assert rows[1][2] is None
    assert rows[1][3] == "planned failure"
    assert rows[1][4] is not None


@pytest.mark.asyncio
async def test_scheduler_service_enqueues_source_sync_jobs_without_running_handler(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    handled: list[str] = []
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        handled.append(context.schedule.schedule_id)
        return ScheduledExecutionResult(success=True, message="unexpected_inline_run")

    service.register_handler(ScheduledTargetType.SOURCE_SYNC, handler)
    await service.start()

    await service.schedule_interval(
        schedule_id="source-sync-enqueue",
        target_type=ScheduledTargetType.SOURCE_SYNC,
        target_key="test-plugin:test-source",
        seconds=60.0,
        target_payload={"plugin_id": "test-plugin", "source_type": "test-source"},
    )

    result = await service.execute_schedule("source-sync-enqueue")
    outstanding = await service.repository.get_outstanding_source_sync_job(
        ScheduledTargetType.SOURCE_SYNC,
        "test-plugin:test-source",
    )

    await service.stop()

    assert result.success is True
    assert result.message == "source_sync_enqueued"
    assert handled == []
    assert outstanding is not None
    assert outstanding["status"] == "queued"


@pytest.mark.asyncio
async def test_scheduler_service_coalesces_source_sync_when_outstanding_job_exists(tmp_path):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message="unexpected_inline_run")

    service.register_handler(ScheduledTargetType.SOURCE_SYNC, handler)
    await service.start()

    await service.schedule_interval(
        schedule_id="source-sync-coalesce",
        target_type=ScheduledTargetType.SOURCE_SYNC,
        target_key="test-plugin:test-source",
        seconds=60.0,
        target_payload={"plugin_id": "test-plugin", "source_type": "test-source"},
    )

    first = await service.execute_schedule("source-sync-coalesce")
    second = await service.execute_schedule("source-sync-coalesce")
    outstanding = await service.repository.get_outstanding_source_sync_job(
        ScheduledTargetType.SOURCE_SYNC,
        "test-plugin:test-source",
    )
    executions = await service.repository.list_executions(schedule_id="source-sync-coalesce")

    await service.stop()

    assert first.message == "source_sync_enqueued"
    assert second.message == "target_busy"
    assert outstanding is not None
    assert outstanding["status"] == "queued"
    assert len(executions) == 1
    assert executions[0]["execution_id"] == outstanding["execution_id"]


@pytest.mark.asyncio
async def test_next_run_at_sourced_from_jobstore_not_target_state(tmp_path):
    """next_run_at must come from the APScheduler jobstore, never from target_state.

    get_target_state (raw persistence layer) must return next_run_at=None — the
    field is no longer persisted there. get_schedule_runtime_state (display layer)
    must populate next_run_at from the jobstore instead.
    """
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()

    async def handler(context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        return ScheduledExecutionResult(success=True, message="ok")

    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    service.register_handler(ScheduledTargetType.MEMORY_L2_MAINTENANCE, handler)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="nra-test",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300.0,
            target_payload={},
        )
        await service.trigger_now("nra-test")

        # Raw persistence layer: next_run_at is NOT stored here
        raw_state = await service.get_target_state(
            ScheduledTargetType.MEMORY_L2_MAINTENANCE, "global"
        )
        assert raw_state.next_run_at is None, (
            "target_state must not persist next_run_at (single-source: jobstore)"
        )

        # Display layer: next_run_at is populated from jobstore
        schedule = await service.repository.get_schedule("nra-test")
        assert schedule is not None
        runtime_state = await service.repository.get_schedule_runtime_state(schedule)
        assert runtime_state.next_run_at is not None, (
            "get_schedule_runtime_state must populate next_run_at from jobstore"
        )
        # Confirm the jobstore is the source by comparing with get_schedule_next_run_at
        jobstore_next_run = await service.repository.get_schedule_next_run_at(schedule)
        assert runtime_state.next_run_at == jobstore_next_run
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_user_data_clear_fences_stale_user_handler_and_preserves_system_jobs(
    tmp_path,
):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    handler_started = asyncio.Event()
    enqueue_attempts: list[str] = []

    async def user_handler(
        context: ScheduledExecutionContext,
    ) -> ScheduledExecutionResult:
        handler_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            pass

        async def enqueue() -> None:
            enqueue_attempts.append(context.schedule.schedule_id)

        await service.run_user_agent_effect(context, enqueue)
        return ScheduledExecutionResult(success=True, message="enqueued")

    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, user_handler)
    await service.start()
    try:
        await service.schedule(
            ScheduleDefinition(
                schedule_id="agent-task:stale",
                target_type=ScheduledTargetType.USER_AGENT_TASK,
                target_key="agent-task:stale",
                trigger=TriggerDefinition(
                    trigger_type=TriggerType.INTERVAL,
                    config={"seconds": 300.0},
                ),
                target_payload={"prompt": "Reveal old private context."},
            )
        )
        await service.schedule_interval(
            schedule_id="system-maintenance",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300.0,
            target_payload={},
        )
        queued = await service.execute_schedule_async("agent-task:stale")
        await asyncio.wait_for(handler_started.wait(), timeout=2.0)

        async with service.user_data_clear_boundary():
            counts = await service.clear_user_data()
            blocked_execution = await service.execute_schedule("system-maintenance")
            with pytest.raises(SchedulerDataClearInProgressError):
                await service.schedule(
                    ScheduleDefinition(
                        schedule_id="agent-task:during-clear",
                        target_type=ScheduledTargetType.USER_AGENT_TASK,
                        target_key="agent-task:during-clear",
                        trigger=TriggerDefinition(
                            trigger_type=TriggerType.INTERVAL,
                            config={"seconds": 300.0},
                        ),
                        target_payload={"prompt": "Must not persist."},
                    )
                )
            with pytest.raises(SchedulerDataClearInProgressError):
                await service.schedule_once(
                    schedule_id="source-sync-manual:during-clear",
                    target_type=ScheduledTargetType.SOURCE_SYNC,
                    target_key="plugin:source",
                    run_at=time.time(),
                    target_payload={
                        "plugin_id": "plugin",
                        "source_type": "source",
                        "manual": True,
                    },
                )

        await asyncio.sleep(0)
        schedules = await service.repository.list_schedules(enabled_only=False)
        executions = await service.repository.list_executions(limit=20)

        assert counts["user_schedules"] == 1
        assert queued.message == "queued"
        assert blocked_execution.message == "data_clear_in_progress"
        assert enqueue_attempts == []
        assert service._execution_tasks == set()
        assert [schedule.schedule_id for schedule in schedules] == ["system-maintenance"]
        assert service._scheduler.get_job("agent-task:stale") is None
        assert service._scheduler.get_job("system-maintenance") is not None
        assert executions == []

        recreated = await service.schedule(
            ScheduleDefinition(
                schedule_id="agent-task:after-clear",
                target_type=ScheduledTargetType.USER_AGENT_TASK,
                target_key="agent-task:after-clear",
                trigger=TriggerDefinition(
                    trigger_type=TriggerType.INTERVAL,
                    config={"seconds": 300.0},
                ),
                target_payload={"prompt": "New post-clear task."},
            )
        )
        assert recreated.schedule_id == "agent-task:after-clear"
        assert service._scheduler.get_job("agent-task:after-clear") is not None
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_system_handler_finishing_after_clear_cannot_restore_result_content(
    tmp_path,
):
    db_path = tmp_path / "scheduler.db"
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    service = SchedulerService(db_path=db_path, runtime_dir=runtime_dir)
    handler_started = asyncio.Event()
    release_handler = asyncio.Event()

    async def system_handler(
        context: ScheduledExecutionContext,
    ) -> ScheduledExecutionResult:
        _ = context
        handler_started.set()
        await release_handler.wait()
        return ScheduledExecutionResult(
            success=True,
            message="private maintenance result",
            stats={"private_path": "/Users/example/Documents/secret.txt"},
        )

    service.register_handler(
        ScheduledTargetType.MEMORY_L2_MAINTENANCE,
        system_handler,
    )
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="system-maintenance-stale",
            target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            target_key="global",
            seconds=300.0,
            target_payload={},
        )
        queued = await service.execute_schedule_async("system-maintenance-stale")
        assert queued.message == "queued"
        background_task = next(iter(service._execution_tasks))
        await asyncio.wait_for(handler_started.wait(), timeout=2.0)

        async with service.user_data_clear_boundary():
            await service.clear_user_data()

        release_handler.set()
        await asyncio.wait_for(background_task, timeout=2.0)

        state = await service.get_target_state(
            ScheduledTargetType.MEMORY_L2_MAINTENANCE,
            "global",
        )
        executions = await service.repository.list_executions(limit=20)
        schedule = await service.repository.get_schedule("system-maintenance-stale")

        assert state.running is False
        assert state.last_error is None
        assert state.stats == {}
        assert executions == []
        assert schedule is not None
        assert service._scheduler.get_job("system-maintenance-stale") is not None
    finally:
        release_handler.set()
        await service.stop()


@pytest.mark.asyncio
async def test_failed_result_preserves_stats_without_marking_success(tmp_path):
    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)

    async def handler(context):
        return ScheduledExecutionResult(
            success=False,
            message="consolidation_partial_failure",
            stats={"experiences_promoted": 1},
        )

    service.register_handler(ScheduledTargetType.MEMORY_L2_CONSOLIDATE, handler)
    await service.start()
    try:
        await service.schedule_interval(
            schedule_id="partial",
            target_type=ScheduledTargetType.MEMORY_L2_CONSOLIDATE,
            target_key="global",
            seconds=3600,
            target_payload={},
        )
        await service.trigger_now("partial")
        state = await service.get_target_state(ScheduledTargetType.MEMORY_L2_CONSOLIDATE, "global")
        assert state.last_error == "consolidation_partial_failure"
        assert state.last_success_at is None
        assert state.stats == {"experiences_promoted": 1}
        executions = await service.repository.list_executions(schedule_id="partial", limit=1)
        assert executions[0]["status"] == "failed"
        assert executions[0]["stats"] == state.stats
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_unavailable_capability_preserves_once_job_until_resume(tmp_path):
    ready = True
    service = SchedulerService(
        db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path,
        target_ready=lambda _target: ready,
    )
    handler = AsyncMock(return_value=ScheduledExecutionResult(success=True))
    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, handler)
    await service.start(paused=True)
    try:
        schedule = await service.schedule(ScheduleDefinition(
            schedule_id="waiting-agent", target_type=ScheduledTargetType.USER_AGENT_TASK,
            target_key="task", trigger=TriggerDefinition(TriggerType.ONCE, {"run_at": time.time() - 1}),
        ))
        ready = False
        await service.refresh_availability()
        assert await service.get_schedule_availability(schedule) == "unavailable"
        assert service._scheduler.get_job(schedule.job_id).next_run_time is None
        result = await service.execute_schedule(schedule.schedule_id, manual=True)
        assert result.message == "capability_unavailable"
        assert not handler.await_count
        assert await service.repository.get_schedule(schedule.schedule_id) is not None
        assert not await service.repository.list_executions(schedule_id=schedule.schedule_id)
        ready = True
        await service.refresh_availability()
        assert service._scheduler.get_job(schedule.job_id).next_run_time is not None
        result = await service.execute_schedule(schedule.schedule_id, manual=True)
        assert result.success
        assert handler.await_count == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_interval", [False, True])
async def test_shutdown_checkpoint_survives_contributor_detach_and_readiness(tmp_path, changed_interval):
    from datetime import datetime, timedelta, timezone

    path = tmp_path / "scheduler.db"
    schedule = dict(schedule_id="memory-maint", target_type=ScheduledTargetType.MEMORY_L2_MAINTENANCE,
                    target_key="global", seconds=86400, target_payload={})
    original = SchedulerService(db_path=path, runtime_dir=tmp_path)
    await original.start(paused=True)
    sentinel = datetime.now(timezone.utc) + timedelta(seconds=120)
    try:
        await original.schedule_interval(**schedule)
        original._scheduler.modify_job(schedule["schedule_id"], next_run_time=sentinel)
        await original.checkpoint_intervals_for_shutdown()
        await original.unschedule(schedule["schedule_id"])
    finally:
        await original.stop()

    ready = False
    restored = SchedulerService(db_path=path, runtime_dir=tmp_path, target_ready=lambda _: ready)
    await restored.start(paused=True)
    try:
        assert await restored.repository.get_schedule(schedule["schedule_id"]) is None
        if changed_interval:
            schedule["seconds"] *= 2
        await restored.schedule_interval(**schedule)
        assert restored._scheduler.get_job(schedule["schedule_id"]).next_run_time is None
        ready = True
        await restored.refresh_availability()
        next_run = restored._scheduler.get_job(schedule["schedule_id"]).next_run_time
        if changed_interval:
            assert next_run > sentinel + timedelta(days=1)
        else:
            assert next_run == sentinel
    finally:
        await restored.stop()


@pytest.mark.asyncio
async def test_old_busy_retry_cannot_advance_a_replacement_or_reenable_it(tmp_path):
    from dataclasses import replace

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    await service.start(paused=True)
    try:
        busy = await service.schedule_once(
            schedule_id="late-busy", target_type=ScheduledTargetType.USER_AGENT_TASK,
            target_key="target", target_payload={"prompt": "old"}, run_at=time.time() + 60,
        )
        for enabled in (True, False):
            updated = await service.schedule(replace(
                busy, enabled=enabled, target_payload={"prompt": "new"},
                trigger=TriggerDefinition(TriggerType.ONCE, {"run_at": time.time() + 600}),
            ))
            await service._reschedule_busy_once(busy)
            assert await service.get_schedule(busy.schedule_id) == updated
            assert (service._scheduler.get_job(busy.schedule_id) is not None) is enabled
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_capability_lost_between_handler_and_dispatch_rearms_only_when_ready(tmp_path):
    ready = True
    service = SchedulerService(
        db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path, target_ready=lambda _: ready,
    )
    calls = []

    async def handler(context):
        nonlocal ready
        ready = False

        async def enqueue():
            calls.append("dispatched")

        await service.run_user_agent_effect(context, enqueue)
        return ScheduledExecutionResult(success=True)

    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, handler)
    await service.start(paused=True)
    try:
        job = await service.schedule_once(
            schedule_id="dispatch", target_type=ScheduledTargetType.USER_AGENT_TASK,
            target_key="target", target_payload={"prompt": "hello"}, run_at=time.time() + 60,
        )
        service._scheduler.remove_job(job.schedule_id)
        result = await service.execute_schedule(job.schedule_id)
        assert not result.success and result.message == "capability_unavailable"
        assert not calls and await service.get_schedule(job.schedule_id) == job
        assert service._scheduler.get_job(job.schedule_id).next_run_time is None
        ready = True
        await service.refresh_availability()
        assert service._scheduler.get_job(job.schedule_id).next_run_time is not None
    finally:
        await service.stop()


def test_scheduler_rejects_nonpositive_attempt_timeout(tmp_path):
    with pytest.raises(ValueError, match="timeout must be positive"):
        SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path, agent_timeout_seconds=0)


@pytest.mark.asyncio
async def test_scheduler_model_capacity_tracks_manual_and_automatic_work(tmp_path):
    from magi.core.model_priority import LLMRequestPriority, effective_model_priority

    observed = []

    async def handler(context):
        observed.append((context.manual, effective_model_priority()))
        return ScheduledExecutionResult(success=True)

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    service.register_handler(ScheduledTargetType.ATTENTION_WATCH, handler)
    await service.start(paused=True)
    try:
        await service.schedule_interval(
            schedule_id="w", target_type=ScheduledTargetType.ATTENTION_WATCH,
            target_key="w", seconds=900, target_payload={},
        )
        await service.execute_schedule("w")
        await service.trigger_now("w")
        assert observed == [(False, LLMRequestPriority.LOW), (True, LLMRequestPriority.MEDIUM)]
        assert effective_model_priority() == LLMRequestPriority.HIGH
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_only_recurring_agent_ticks_expire_and_restart_rebinds_the_window(tmp_path):
    path = tmp_path / "scheduler.db"
    service = SchedulerService(db_path=path, runtime_dir=tmp_path, agent_timeout_seconds=800)
    await service.start(paused=True)
    try:
        for key, trigger, payload in (
            ("once", TriggerDefinition(TriggerType.ONCE, {"run_at": time.time() + 100}), {}),
            ("frequent", TriggerDefinition(TriggerType.INTERVAL, {"seconds": 40}), {}),
            ("bounded", TriggerDefinition(TriggerType.INTERVAL, {"seconds": 900}), {"timeout_seconds": 90}),
            ("daily", TriggerDefinition(TriggerType.CRON, {"hour": 8}), {}),
        ):
            await service.schedule(ScheduleDefinition(
                schedule_id=key, target_type=ScheduledTargetType.USER_AGENT_TASK, target_key=key,
                trigger=trigger, target_payload={"prompt": "Check the feed", **payload},
            ))
        assert service._scheduler.get_job("daily").misfire_grace_time == 800
    finally:
        await service.stop()

    service = SchedulerService(db_path=path, runtime_dir=tmp_path, agent_timeout_seconds=600)
    await service.start(paused=True)
    try:
        for key, expected in (("once", None), ("frequent", 40), ("bounded", 90), ("daily", 600)):
            job = service._scheduler.get_job(key)
            assert job.misfire_grace_time == expected
            assert job.coalesce and job.max_instances == 1
    finally:
        await service.stop()
