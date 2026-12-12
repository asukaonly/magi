from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing

import pytest

from magi.scheduler import (
    ScheduleDefinition,
    ScheduledExecutionResult,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)
from magi.scheduler.repository import ScheduleRepository
from magi.scheduler.source_jobs import SourceSyncEnqueueResult


def _build_source_schedule() -> ScheduleDefinition:
    return ScheduleDefinition(
        schedule_id="source-sync:test-account:test-source",
        target_type=ScheduledTargetType.SOURCE_SYNC,
        target_key="test-account:test-source",
        trigger=TriggerDefinition(
            trigger_type=TriggerType.INTERVAL,
            config={"seconds": 300.0},
        ),
        target_payload={
            "plugin_id": "test-plugin",
            "connection_id": "test-account",
            "source_type": "test-source",
            "manual": False,
        },
        metadata={"plugin_id": "test-plugin", "source_type": "test-source"},
    )


async def _enqueue_source_sync(
    repository: ScheduleRepository,
    schedule: ScheduleDefinition,
    *,
    manual: bool = False,
    started_at: float | None = None,
) -> SourceSyncEnqueueResult:
    await repository.upsert_schedule(schedule)
    admitted = await repository.enqueue_source_sync_execution(
        schedule=schedule,
        manual=manual,
        started_at=started_at if started_at is not None else time.time(),
    )
    assert admitted is not None
    return admitted


@pytest.mark.asyncio
async def test_source_job_poll_reads_committed_status_during_settlement(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)

    with closing(sqlite3.connect(db_path)) as writer:
        assert writer.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute(
            "UPDATE source_sync_jobs SET status = 'success' WHERE job_id = ?",
            (admitted.job_id,),
        )
        detail = await repository.get_source_sync_job(admitted.job_id)
        latest = await repository.get_latest_source_sync_job(schedule.target_type, schedule.target_key)
        outstanding = await repository.get_outstanding_source_sync_job(schedule.target_type, schedule.target_key)
        history, total = await repository.list_source_sync_jobs(schedule.target_key)
        runtime_state = await repository.get_schedule_runtime_state(schedule)
        assert runtime_state.target_key == schedule.target_key
        assert total == 1
        assert detail is not None and detail["status"] == "queued"
        assert latest == outstanding == history[0] == detail
        writer.commit()
        settled = await repository.get_source_sync_job(admitted.job_id)
        assert settled is not None and settled["status"] == "success"
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("delete",)


@pytest.mark.asyncio
async def test_enqueue_source_sync_execution_rejects_second_outstanding_job_for_same_target(
    tmp_path,
):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    first = await _enqueue_source_sync(repository, schedule)
    second = await repository.enqueue_source_sync_execution(
        schedule=schedule,
        manual=False,
        started_at=time.time(),
    )
    outstanding = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    executions = await repository.list_executions(schedule_id=schedule.schedule_id)

    assert second is None
    assert outstanding is not None
    assert outstanding["job_id"] == first.job_id
    assert outstanding["status"] == "queued"
    assert outstanding["execution_id"] == first.execution_id
    assert [execution["execution_id"] for execution in executions] == [first.execution_id]


@pytest.mark.asyncio
async def test_claim_next_source_sync_job_marks_job_running(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)

    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")

    assert claimed is not None
    assert claimed["job_id"] == admitted.job_id
    assert claimed["status"] == "running"
    assert claimed["claimed_by"] == "executor-1"
    assert claimed["started_at"] is not None


@pytest.mark.asyncio
async def test_recover_running_source_sync_job_immediately(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None

    requeued_count = await repository.recover_running_source_sync_jobs()
    outstanding = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )

    assert requeued_count == 1
    assert outstanding is not None
    assert outstanding["job_id"] == admitted.job_id
    assert outstanding["status"] == "queued"
    assert outstanding["claimed_by"] is None
    assert outstanding["claimed_at"] is None
    assert outstanding["started_at"] is None
    assert outstanding["error"] == "SOURCE_SYNC_EXECUTOR_RESTARTED"


@pytest.mark.asyncio
async def test_settle_source_sync_job_failure_waits_until_retry_is_due(tmp_path, monkeypatch):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    now = 1_000.0
    monkeypatch.setattr("magi.scheduler.source_jobs.admission.time.time", lambda: now)
    admitted = await _enqueue_source_sync(
        repository,
        schedule,
        started_at=now,
    )
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None

    requeued = await repository.settle_source_sync_job_failure(
        admitted.job_id,
        error="temporary source failure",
        failed_at=now,
        retry_delay_seconds=30.0,
        max_attempts=3,
        scheduler_job_id=None,
    )

    assert requeued is True
    assert await repository.claim_next_source_sync_job(claimed_by="executor-1") is None

    now = 1_030.0
    retried = await repository.claim_next_source_sync_job(claimed_by="executor-1")

    assert retried is not None
    assert retried["job_id"] == admitted.job_id
    assert retried["status"] == "running"
    assert retried["attempt_count"] == 2


@pytest.mark.asyncio
async def test_settle_source_sync_job_success_persists_all_runtime_state(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None

    result = ScheduledExecutionResult(
        success=True,
        message="source_sync_completed",
        next_cursor="cursor-2",
        watermark_ts=123.0,
        stats={"items": 2},
    )
    await repository.settle_source_sync_job_success(
        claimed["job_id"],
        result=result,
        finished_at=time.time(),
        scheduler_job_id="scheduler-job-1",
        continue_sync=False,
    )

    outstanding = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    job = await repository.get_source_sync_job(claimed["job_id"])

    assert outstanding is None
    assert job is not None
    assert job["status"] == "success"
    assert job["result_message"] == "source_sync_completed"
    assert job["next_cursor"] == "cursor-2"
    assert job["watermark_ts"] == 123.0
    assert job["stats"] == {"items": 2}
    target_state = await repository.get_target_state(
        schedule.target_type,
        schedule.target_key,
    )
    executions = await repository.list_executions(schedule_id=schedule.schedule_id)
    assert target_state.running is False
    assert target_state.last_cursor == "cursor-2"
    assert target_state.last_error is None
    assert target_state.scheduler_job_id == "scheduler-job-1"
    assert executions[0]["execution_id"] == admitted.execution_id
    assert executions[0]["status"] == "success"
    assert executions[0]["next_cursor"] == "cursor-2"


@pytest.mark.asyncio
async def test_settle_source_sync_job_success_atomically_admits_continuation(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    schedule.target_payload["sync_request"] = {
        "mode": "backfill",
        "backfill_scope": "last_30_days",
    }
    admitted = await _enqueue_source_sync(repository, schedule, manual=True)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None

    settlement = await repository.settle_source_sync_job_success(
        claimed["job_id"],
        result=ScheduledExecutionResult(
            success=True,
            message="source_sync_completed",
            next_cursor="cursor-2",
            stats={"items": 200, "has_more": True},
        ),
        finished_at=time.time(),
        scheduler_job_id="scheduler-job-1",
        continue_sync=True,
    )

    parent = await repository.get_source_sync_job(admitted.job_id)
    continuation = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    target_state = await repository.get_target_state(
        schedule.target_type,
        schedule.target_key,
    )
    continuation_executions = await repository.list_executions(
        schedule_id=str(continuation["schedule_id"]) if continuation is not None else "",
    )

    assert settlement.committed is True
    assert parent is not None
    assert parent["status"] == "success"
    assert continuation is not None
    assert continuation["job_id"] == settlement.continuation_job_id
    assert continuation["execution_id"] == settlement.continuation_execution_id
    assert continuation["status"] == "queued"
    assert continuation["manual"] is True
    assert str(continuation["schedule_id"]).startswith(
        "source-sync-continuation:test-plugin:test-source:"
    )
    assert continuation["payload"] == {
        "plugin_id": "test-plugin",
        "connection_id": "test-account",
        "source_type": "test-source",
        "manual": True,
        "sync_request": schedule.target_payload["sync_request"],
        "post_sync_maintenance_pending": True,
    }
    assert target_state.running is True
    assert target_state.last_cursor == "cursor-2"
    assert len(continuation_executions) == 1
    assert continuation_executions[0]["execution_id"] == settlement.continuation_execution_id
    assert continuation_executions[0]["status"] == "running"


@pytest.mark.asyncio
async def test_continuation_rejects_missing_connection_without_committing_success(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    del schedule.target_payload["connection_id"]
    admitted = await _enqueue_source_sync(repository, schedule)
    await repository.claim_next_source_sync_job(claimed_by="test")

    with pytest.raises(ValueError, match="explicit connection identity"):
        await repository.settle_source_sync_job_success(
            admitted.job_id, result=ScheduledExecutionResult(success=True, stats={"has_more": True}),
            finished_at=time.time(), scheduler_job_id=None, continue_sync=True,
        )

    jobs, total = await repository.list_source_sync_jobs(schedule.target_key)
    assert total == 1
    assert jobs[0]["status"] == "running"
    executions = await repository.list_executions(schedule_id=schedule.schedule_id)
    assert executions[0]["status"] == "running"
    state = await repository.get_target_state(schedule.target_type, schedule.target_key)
    assert state.last_success_at is None


@pytest.mark.asyncio
async def test_settle_source_sync_job_success_continuation_is_idempotent(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None
    result = ScheduledExecutionResult(
        success=True,
        message="source_sync_completed",
        stats={"has_more": True},
    )

    first = await repository.settle_source_sync_job_success(
        admitted.job_id,
        result=result,
        finished_at=time.time(),
        scheduler_job_id=None,
        continue_sync=True,
    )
    repeated = await repository.settle_source_sync_job_success(
        admitted.job_id,
        result=result,
        finished_at=time.time(),
        scheduler_job_id=None,
        continue_sync=True,
    )

    connection = sqlite3.connect(db_path)
    job_count = connection.execute("SELECT COUNT(*) FROM source_sync_jobs").fetchone()[0]
    execution_count = connection.execute(
        "SELECT COUNT(*) FROM schedule_executions"
    ).fetchone()[0]
    connection.close()

    assert first.committed is True
    assert repeated.committed is False
    assert repeated.continuation_job_id == first.continuation_job_id
    assert repeated.continuation_execution_id == first.continuation_execution_id
    assert job_count == 2
    assert execution_count == 2


@pytest.mark.asyncio
async def test_concurrent_source_sync_success_settlement_admits_one_continuation(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None
    result = ScheduledExecutionResult(
        success=True,
        message="source_sync_completed",
        stats={"has_more": True},
    )
    finished_at = time.time()

    settlements = await asyncio.gather(
        *(
            repository.settle_source_sync_job_success(
                admitted.job_id,
                result=result,
                finished_at=finished_at,
                scheduler_job_id=None,
                continue_sync=True,
            )
            for _ in range(2)
        )
    )

    connection = sqlite3.connect(db_path)
    job_count = connection.execute("SELECT COUNT(*) FROM source_sync_jobs").fetchone()[0]
    execution_count = connection.execute(
        "SELECT COUNT(*) FROM schedule_executions"
    ).fetchone()[0]
    connection.close()

    assert sorted(settlement.committed for settlement in settlements) == [False, True]
    assert len({settlement.continuation_job_id for settlement in settlements}) == 1
    assert job_count == 2
    assert execution_count == 2


@pytest.mark.asyncio
async def test_continuation_admission_failure_rolls_back_success_settlement(tmp_path):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    schedule = _build_source_schedule()
    admitted = await _enqueue_source_sync(repository, schedule)
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None
    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TRIGGER fail_source_continuation_admission
        BEFORE INSERT ON source_sync_jobs
        WHEN NEW.schedule_id LIKE 'source-sync-continuation:%'
        BEGIN
            SELECT RAISE(ABORT, 'continuation admission failed');
        END
        """
    )
    connection.commit()
    connection.close()

    with pytest.raises(sqlite3.IntegrityError, match="continuation admission failed"):
        await repository.settle_source_sync_job_success(
            admitted.job_id,
            result=ScheduledExecutionResult(
                success=True,
                message="source_sync_completed",
                stats={"has_more": True},
            ),
            finished_at=time.time(),
            scheduler_job_id=None,
            continue_sync=True,
        )

    parent = await repository.get_source_sync_job(admitted.job_id)
    outstanding = await repository.get_outstanding_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )
    target_state = await repository.get_target_state(
        schedule.target_type,
        schedule.target_key,
    )
    executions = await repository.list_executions(schedule_id=schedule.schedule_id)

    assert parent is not None
    assert parent["status"] == "running"
    assert outstanding is not None
    assert outstanding["job_id"] == admitted.job_id
    assert target_state.running is True
    assert executions[0]["status"] == "running"


@pytest.mark.asyncio
async def test_latest_source_sync_job_keeps_completed_backfill_details(tmp_path):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    schedule.target_payload["sync_request"] = {
        "mode": "backfill",
        "backfill_scope": "custom",
        "backfill_start_date": "2026-06-01",
        "backfill_end_date": "2026-06-30",
    }
    admitted = await _enqueue_source_sync(
        repository,
        schedule,
        manual=True,
    )
    claimed = await repository.claim_next_source_sync_job(claimed_by="executor-1")
    assert claimed is not None
    await repository.settle_source_sync_job_success(
        admitted.job_id,
        result=ScheduledExecutionResult(success=True, stats={"items": 3}),
        finished_at=time.time(),
        scheduler_job_id=None,
        continue_sync=False,
    )

    latest = await repository.get_latest_source_sync_job(
        schedule.target_type,
        schedule.target_key,
    )

    assert latest is not None
    assert latest["job_id"] == admitted.job_id
    assert latest["status"] == "success"
    assert dict(latest["payload"])["sync_request"] == schedule.target_payload["sync_request"]


@pytest.mark.asyncio
async def test_update_target_cursor_persists_partial_cursor(tmp_path):
    """update_target_cursor saves cursor without clearing the running flag."""
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    await repository.upsert_schedule(schedule)

    # Mark target as running
    acquired = await repository.acquire_target_lock(
        schedule.target_type,
        schedule.target_key,
    )
    assert acquired is True

    # Save mid-batch cursor
    await repository.update_target_cursor(
        schedule.target_type,
        schedule.target_key,
        cursor="partial-cursor-42",
        watermark_ts=5000.0,
    )

    state = await repository.get_target_state(
        schedule.target_type,
        schedule.target_key,
    )
    assert state.last_cursor == "partial-cursor-42"
    assert state.watermark_ts == 5000.0
    # Should still be running
    assert state.running is True


@pytest.mark.asyncio
async def test_update_target_cursor_preserves_watermark_when_none(tmp_path):
    """update_target_cursor keeps existing watermark_ts when new value is None."""
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    await repository.upsert_schedule(schedule)
    await repository.acquire_target_lock(
        schedule.target_type,
        schedule.target_key,
    )

    # Set initial cursor with watermark
    await repository.update_target_cursor(
        schedule.target_type,
        schedule.target_key,
        cursor="cursor-1",
        watermark_ts=3000.0,
    )
    # Update cursor without watermark
    await repository.update_target_cursor(
        schedule.target_type,
        schedule.target_key,
        cursor="cursor-2",
        watermark_ts=None,
    )

    state = await repository.get_target_state(
        schedule.target_type,
        schedule.target_key,
    )
    assert state.last_cursor == "cursor-2"
    assert state.watermark_ts == 3000.0  # preserved


@pytest.mark.asyncio
async def test_clear_user_data_removes_user_schedules_and_execution_content(
    tmp_path,
):
    db_path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(db_path)
    await repository.initialize()
    user_schedule = ScheduleDefinition(
        schedule_id="agent-task:private",
        target_type=ScheduledTargetType.USER_AGENT_TASK,
        target_key="agent-task:private",
        trigger=TriggerDefinition(
            trigger_type=TriggerType.INTERVAL,
            config={"seconds": 300.0},
        ),
        target_payload={"prompt": "Summarize my private project."},
        metadata={"display_name": "Private project summary"},
    )
    system_schedule = _build_source_schedule()
    await repository.upsert_schedule(user_schedule)
    await repository.upsert_schedule(system_schedule)
    await repository.update_schedule_binding(
        system_schedule.schedule_id,
        job_id=system_schedule.schedule_id,
    )
    await repository.update_target_cursor(
        system_schedule.target_type,
        system_schedule.target_key,
        cursor="source-cursor-42",
        watermark_ts=1234.5,
    )
    system_execution_id = await repository.create_execution_record(
        schedule_id=system_schedule.schedule_id,
        target_type=system_schedule.target_type,
        target_key=system_schedule.target_key,
        manual=False,
        started_at=100.0,
    )
    await repository.complete_execution_failure(
        system_execution_id,
        error="private path: /Users/example/Documents/secret.txt",
        scheduler_job_id=system_schedule.schedule_id,
        finished_at=101.0,
    )
    await repository.record_target_failure(
        system_schedule.target_type,
        system_schedule.target_key,
        error="private path: /Users/example/Documents/secret.txt",
        scheduler_job_id=system_schedule.schedule_id,
    )
    await _enqueue_source_sync(repository, system_schedule, started_at=101.5)
    user_execution_id = await repository.create_execution_record(
        schedule_id=user_schedule.schedule_id,
        target_type=user_schedule.target_type,
        target_key=user_schedule.target_key,
        manual=False,
        started_at=102.0,
    )
    await repository.complete_execution_result(
        user_execution_id,
        result=ScheduledExecutionResult(
            success=True,
            message="private task result",
            stats={"summary": "private result details"},
        ),
        scheduler_job_id=user_schedule.schedule_id,
        finished_at=103.0,
    )

    counts = await repository.clear_user_data()

    schedules = await repository.list_schedules(enabled_only=False)
    executions = await repository.list_executions(limit=20)
    system_state = await repository.get_target_state(
        system_schedule.target_type,
        system_schedule.target_key,
    )
    connection = sqlite3.connect(db_path)
    user_state_count = connection.execute(
        "SELECT COUNT(*) FROM target_state WHERE target_type = ?",
        (ScheduledTargetType.USER_AGENT_TASK.value,),
    ).fetchone()[0]
    connection.close()

    assert counts == {
        "user_schedules": 1,
        "user_target_states": 1,
        "user_jobs": 0,
        "source_jobs": 1,
        "executions": 3,
        "sanitized_target_states": 1,
    }
    assert [schedule.schedule_id for schedule in schedules] == [system_schedule.schedule_id]
    assert executions == []
    assert user_state_count == 0
    assert system_state.last_cursor == "source-cursor-42"
    assert system_state.watermark_ts == 1234.5
    assert system_state.scheduler_job_id == system_schedule.schedule_id
    assert system_state.running is False
    assert system_state.last_error is None
    assert system_state.stats == {}
    assert (
        await repository.enqueue_source_sync_execution(
            schedule=system_schedule,
            manual=False,
            started_at=104.0,
        )
        is not None
    )
    forbidden_fragments = (
        b"Summarize my private project.",
        b"private task result",
        b"private result details",
        b"/Users/example/Documents/secret.txt",
    )
    for database_file in db_path.parent.glob(f"{db_path.name}*"):
        persisted_bytes = database_file.read_bytes()
        assert all(
            fragment not in persisted_bytes for fragment in forbidden_fragments
        )


@pytest.mark.asyncio
async def test_source_sync_jobs_keep_accounts_and_semantic_types_distinct(tmp_path):
    from magi.scheduler import build_source_schedule_id, build_source_target_key

    repository = ScheduleRepository(tmp_path / "accounts.db")
    await repository.initialize()
    for connection_id in ("account-personal", "account-work"):
        schedule = _build_source_schedule()
        schedule.schedule_id = build_source_schedule_id(
            connection_id=connection_id, source_type="calendar_event"
        )
        schedule.target_key = build_source_target_key(
            connection_id=connection_id, source_type="calendar_event"
        )
        schedule.target_payload.update(
            connection_id=connection_id,
            source_id="timeline.calendar",
            source_type="calendar_event",
        )
        await _enqueue_source_sync(repository, schedule)

    jobs = [
        await repository.claim_next_source_sync_job(claimed_by="executor-1"),
        await repository.claim_next_source_sync_job(claimed_by="executor-2"),
    ]
    assert all(job is not None for job in jobs)
    assert {job["target_key"] for job in jobs} == {
        "account-personal:calendar_event", "account-work:calendar_event"
    }
    for job in jobs:
        assert job["source_type"] == "calendar_event"
        assert job["plugin_id"] == "test-plugin"
        assert job["payload"]["source_id"] == "timeline.calendar"
        assert job["payload"]["connection_id"] in {"account-personal", "account-work"}


@pytest.mark.asyncio
async def test_handler_admission_and_settlement_commit_atomically(tmp_path):
    path = tmp_path / "scheduler.db"
    repository = ScheduleRepository(path)
    await repository.initialize()
    schedule = _build_source_schedule()
    await repository.upsert_schedule(schedule)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("""CREATE TRIGGER reject_execution BEFORE INSERT ON schedule_executions
                     BEGIN SELECT RAISE(ABORT, 'admission failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="admission failed"):
            await repository.begin_handler_execution(schedule, manual=False, started_at=1)
        assert not (await repository.get_target_state(schedule.target_type, schedule.target_key)).running

        conn.execute("DROP TRIGGER reject_execution")
        execution_id, state = await repository.begin_handler_execution(schedule, manual=False, started_at=1)
        assert state.running
        conn.execute("""CREATE TRIGGER reject_result BEFORE UPDATE ON schedule_executions
                     BEGIN SELECT RAISE(ABORT, 'settlement failed'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="settlement failed"):
            await repository.complete_execution_result(
                execution_id, schedule=schedule, result=ScheduledExecutionResult(success=True),
                scheduler_job_id=schedule.schedule_id, finished_at=2,
            )
        assert (await repository.get_target_state(schedule.target_type, schedule.target_key)).running
        assert conn.execute("SELECT status FROM schedule_executions").fetchone()[0] == "running"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "retry"])
async def test_push_body_only_retained_for_unfinished_jobs(tmp_path, outcome):
    repository = ScheduleRepository(tmp_path / "scheduler.db")
    await repository.initialize()
    schedule = _build_source_schedule()
    schedule.target_payload.update({"source_change": {"text": "fixture-private"}, "backfill_page": "fixture-private"})
    admitted = await _enqueue_source_sync(repository, schedule)
    if outcome == "cancelled":
        await repository.cancel_queued_source_sync_job(admitted.job_id, reason="cancelled")
    else:
        claimed = await repository.claim_next_source_sync_job(claimed_by="runner")
        assert claimed["payload"]["source_change"]["text"] == "fixture-private"
        if outcome == "success":
            await repository.settle_source_sync_job_success(
                admitted.job_id, result=ScheduledExecutionResult(success=True), finished_at=time.time(),
                scheduler_job_id=None, continue_sync=False,
            )
        else:
            await repository.settle_source_sync_job_failure(
                admitted.job_id, error="test", failed_at=time.time(), retry_delay_seconds=1,
                max_attempts=2 if outcome == "retry" else 1, scheduler_job_id=None,
            )
    job = await repository.get_source_sync_job(admitted.job_id)
    assert ("fixture-private" in str(job["payload"])) is (outcome == "retry")
    assert job["payload"]["connection_id"] == "test-account"
