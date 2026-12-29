from __future__ import annotations

import sqlite3

import pytest

from magi_plugin_sdk.run_trigger import RunTrigger
from magi.agent.background import (
    BackgroundTask,
    BackgroundTaskEvent,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskStore,
)
from magi.agent.background.executor import (
    BackgroundTaskExecutor,
    BackgroundTaskRunResult,
)
from magi.control.cancel import EventCancelToken


def _spec() -> BackgroundTaskSpec:
    return BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "user-1", "background"),
        user_id="user-1",
        session_id="session-1",
        origin_turn_id="turn-1",
        title="Durable task",
        goal="finish reliably",
    )


@pytest.mark.asyncio
async def test_terminal_state_event_and_completion_intent_roll_back_together(
    runtime_paths_with_schema,
) -> None:
    store = BackgroundTaskStore(
        db_path=str(runtime_paths_with_schema.background_tasks_db_path)
    )
    task = BackgroundTask.new(_spec())
    task.status = BackgroundTaskStatus.RUNNING
    await store.create_task(task)
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            f"""
            CREATE TRIGGER reject_completion_{task.task_id}
            BEFORE INSERT ON background_task_completion_intents
            WHEN NEW.task_id = '{task.task_id}'
            BEGIN
                SELECT RAISE(ABORT, 'completion insert rejected');
            END
            """
        )

    task.status = BackgroundTaskStatus.SUCCEEDED
    task.summary = "done"
    task.finished_at = 100.0
    task.updated_at = 100.0
    with pytest.raises(sqlite3.IntegrityError, match="completion insert rejected"):
        await store.persist_terminal_transition(
            task,
            BackgroundTaskEvent.transition(
                task_id=task.task_id,
                attempt_index=0,
                from_status=BackgroundTaskStatus.RUNNING,
                to_status=BackgroundTaskStatus.SUCCEEDED,
            ),
        )

    persisted = await store.get_task(task.task_id)
    assert persisted is not None
    assert persisted.status is BackgroundTaskStatus.RUNNING
    assert await store.list_events(task.task_id) == []
    assert await store.count_pending_completion_intents() == 0


@pytest.mark.asyncio
async def test_each_retry_attempt_keeps_its_own_immutable_completion_snapshot(
    runtime_paths_with_schema,
) -> None:
    store = BackgroundTaskStore(
        db_path=str(runtime_paths_with_schema.background_tasks_db_path)
    )
    task = BackgroundTask.new(_spec())
    task.status = BackgroundTaskStatus.RUNNING
    await store.create_task(task)

    task.status = BackgroundTaskStatus.FAILED
    task.error = "first attempt failed"
    task.finished_at = 100.0
    task.updated_at = 100.0
    await store.persist_terminal_transition(
        task,
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=0,
            from_status=BackgroundTaskStatus.RUNNING,
            to_status=BackgroundTaskStatus.FAILED,
        ),
    )

    task.attempt_index = 1
    task.status = BackgroundTaskStatus.PENDING
    task.error = None
    task.finished_at = None
    task.updated_at = 101.0
    await store.update_task(task)
    task.status = BackgroundTaskStatus.RUNNING
    task.started_at = 102.0
    task.updated_at = 102.0
    await store.update_task(task)
    task.status = BackgroundTaskStatus.SUCCEEDED
    task.summary = "second attempt succeeded"
    task.finished_at = 103.0
    task.updated_at = 103.0
    await store.persist_terminal_transition(
        task,
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=1,
            from_status=BackgroundTaskStatus.RUNNING,
            to_status=BackgroundTaskStatus.SUCCEEDED,
        ),
    )

    completions = await store.list_pending_completions()

    assert [
        (
            completion.task.attempt_index,
            completion.task.status,
            completion.task.error,
            completion.task.summary,
        )
        for completion in completions
    ] == [
        (
            0,
            BackgroundTaskStatus.FAILED,
            "first attempt failed",
            None,
        ),
        (
            1,
            BackgroundTaskStatus.SUCCEEDED,
            None,
            "second attempt succeeded",
        ),
    ]


@pytest.mark.asyncio
async def test_cancel_wins_race_before_attempt_start_without_running_work(
    runtime_paths_with_schema,
) -> None:
    store = BackgroundTaskStore(
        db_path=str(runtime_paths_with_schema.background_tasks_db_path)
    )
    task = BackgroundTask.new(_spec())
    await store.create_task(task)
    cancelled = await store.persist_cancellation_request(
        task_id=task.task_id,
        reason="deleted_before_start",
        updated_at=100.0,
    )
    assert cancelled is not None
    assert cancelled.status is BackgroundTaskStatus.CANCELLED
    run_calls = 0

    async def run_fn(_task, _token):
        nonlocal run_calls
        run_calls += 1
        return BackgroundTaskRunResult()

    executor = BackgroundTaskExecutor(
        default_timeout_seconds=60,
        store=store,
        run_fn=run_fn,
        clock=lambda: 101.0,
    )
    finished = await executor.execute(task, EventCancelToken())

    assert finished.status is BackgroundTaskStatus.CANCELLED
    assert run_calls == 0
    assert await store.count_pending_completion_intents() == 1

@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["durable", "token", "both"])
async def test_cancellation_preserves_effect_receipts_but_never_late_content(runtime_paths_with_schema, stop):
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    task = BackgroundTask.new(_spec())
    await store.create_task(task)
    token = EventCancelToken()

    async def run_fn(running, _token):
        if stop != "token":
            await store.persist_cancellation_request(task_id=running.task_id, reason="stop", updated_at=100.0)
        if stop != "durable":
            token.cancel("stop")
        return BackgroundTaskRunResult(
            summary="Private late answer",
            result_payload={
                "effects": {"applied": 1, "failed_no_effect": 0, "uncertain": 2, "content": "private"},
                "call_usage": {"charged": 17, "limit": 30, "root_id": "private"},
                "snapshot": {"text": "private"}, "content": "private",
            },
        )

    executor = BackgroundTaskExecutor(
        default_timeout_seconds=60, store=store, run_fn=run_fn, clock=lambda: 101.0,
    )
    await executor.execute(task, token)
    current = await store.get_task(task.task_id)
    assert current.status is BackgroundTaskStatus.CANCELLED
    assert current.needs_reconciliation
    assert current.result_payload == {
        "effects": {"applied": 1, "failed_no_effect": 0, "uncertain": 2},
        "call_usage": {"charged": 17, "limit": 30},
    }
    from magi.agent.background.presentation import BackgroundTaskView

    receipt = BackgroundTaskView.from_task(current, can_retry=False).execution
    assert receipt.iterations is None
    assert receipt.effects.uncertain == 2 and receipt.call_usage.charged == 17
    assert current.summary is None

@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "expected"), [
    ("user_message", "medium"), ("user_command", "medium"), ("scheduled", "low"), ("agent_self", "low"),
])
async def test_attempt_scopes_model_priority_and_deadline(runtime_paths_with_schema, source, expected):
    from dataclasses import replace

    from magi.agent.execution.task_budget import task_budget_snapshot, task_execution_budget_scope
    from magi_plugin_sdk.deadline import current_deadline
    from magi.core.model_priority import effective_model_priority
    from magi.llm.background_budget import attribute_model_work

    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    spec = replace(
        _spec(), trigger=RunTrigger(
            source, None, "user-1", "foreground" if expected == "medium" else "background",
        ),
        execution_preset={"scheduled": "scheduled", "user_command": "skill"}.get(source, "background"),
        allow_memory_lookup=source != "scheduled",
    )
    task = BackgroundTask.new(spec)
    await store.create_task(task)
    seen = {}

    async def run_fn(running, _token):
        async with task_execution_budget_scope():
            seen.update(task_budget_snapshot())
            seen["attribution"] = attribute_model_work({"request_kind": "function_calling:chat_tools"})
        return BackgroundTaskRunResult()

    executor = BackgroundTaskExecutor(default_timeout_seconds=45, store=store, run_fn=run_fn)
    result = await executor.execute(task, EventCancelToken())
    assert result.status is BackgroundTaskStatus.SUCCEEDED
    assert seen["model_priority"] == expected
    prefix = {"scheduled": "background:scheduled:", "agent_self": "background:unattended:"}.get(source, "")
    assert seen["attribution"]["request_kind"] == prefix + "function_calling:chat_tools"
    assert attribute_model_work(None) is None
    assert seen["deadline_source"] == "background_attempt"
    assert 0 < seen["remaining_ms"] <= 45_000
    assert current_deadline() is None and effective_model_priority().name == "HIGH"

@pytest.mark.parametrize(("internal", "external"), [
    ("task_budget_finalization", "call_limit"),
    ("task_budget_exhausted", "call_limit"),
    ("max_iterations_reached", "step_limit"),
    ("loop_safety_limit", "safety_limit"),
    ("no_tool_progress", "no_progress"),
    ("internal details", None),
    (["untrusted"], None),
])
def test_public_receipt_accepts_only_observed_counts_and_known_stops(internal, external):
    from magi.agent.background.presentation import BackgroundExecutionCounts

    receipt = BackgroundExecutionCounts.from_result({
        "iterations": 8, "stop_reason": internal, "call_usage": {"charged": 32, "limit": 30},
        "effects": {"applied": 0, "failed_no_effect": -1, "uncertain": True},
    })
    assert receipt.stop_reason == external and receipt.call_usage is None and receipt.effects is None


@pytest.mark.parametrize(("internal", "external"), [
    ("daily_background_token_budget_exceeded", "daily_limit"),
    ("background_usage_unknown", "usage_unknown"),
])
def test_usage_block_is_projected_without_masking_action_uncertainty(internal, external):
    from magi.agent.background.presentation import task_problem

    task = BackgroundTask.new(_spec())
    task.status, task.error = BackgroundTaskStatus.FAILED, internal
    assert task_problem(task) == external
    task.result_payload = {"effects": {"applied": 0, "failed_no_effect": 0, "uncertain": 1}}
    assert task_problem(task) == "uncertain"
