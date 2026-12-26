"""Rehydrated work must be admitted by its live trigger owner before use."""

from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.run_trigger import RunTrigger

from magi.agent.background import (
    BackgroundTask, BackgroundTaskManager, BackgroundTaskSpec, BackgroundTaskStatus,
    BackgroundTaskStore, BackgroundTaskTriggerSource,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["scheduled", "batch"])
@pytest.mark.parametrize("failure", ["missing_owner", "no_trigger", "mismatched_preset", "wrong_owner", "memory"])
async def test_missing_or_inconsistent_trigger_never_falls_back_to_ordinary_execution(
    runtime_paths_with_schema, kind, failure,
):
    spec = BackgroundTaskSpec(
        user_id="owner", session_id="s", origin_turn_id="origin", title="title", goal="goal",
        trigger_source=(BackgroundTaskTriggerSource.SCHEDULE if kind == "scheduled"
                        else BackgroundTaskTriggerSource.RULE),
        execution_preset="background" if failure == "mismatched_preset" else kind,
        allow_memory_lookup=failure == "memory",
        trigger=None if failure == "no_trigger" else RunTrigger(
            trigger_type=kind, source_channel=kind, priority="background",
            requester="other" if failure == "wrong_owner" else "owner",
        ),
    )
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    orphan = BackgroundTask.new(spec)
    await store.create_task(orphan)
    guard, run, started = AsyncMock(), AsyncMock(), AsyncMock()
    manager = BackgroundTaskManager(store=store, run_fn=run)
    if failure != "missing_owner":
        manager.register_trigger_guard(kind, guard)
    manager.add_attempt_listener(started)
    await manager.start()
    try:
        # Restoring a bad row must close it durably, while a new admission
        # must not leave a row for a later restart to try again.
        final = await manager.await_terminal(orphan.task_id, timeout_seconds=5)
        assert final.status == BackgroundTaskStatus.FAILED
        assert await manager.retry(orphan.task_id) is None
        with pytest.raises(PermissionError):
            await manager.enqueue(spec, task_id="new-request")
        assert await store.get_task("new-request") is None
    finally:
        await manager.stop()
    run.assert_not_called()
    started.assert_not_called()
    guard.assert_not_called()
