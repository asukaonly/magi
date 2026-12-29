from __future__ import annotations

import pytest

from magi_plugin_sdk.run_trigger import RunTrigger
from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.agent.background import (
    BackgroundTask,
    BackgroundTaskEvent,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskStore,
)
from magi.agent.execution.tool_effects import (
    ToolEffectIntent,
    ToolEffectReplayPolicy,
    ToolEffectState,
)


def _make_spec(
    *,
    user_id: str = "u-alice",
    session_id: str = "s-1",
    origin_turn_id: str = "turn-root",
    title: str = "Deep research",
    goal: str = "Research the latest papers on transformer distillation.",
    trigger: RunTrigger | None = None,
    selected_tools: list[str] | None = None,
    timeout_seconds: int | None = 900,
) -> BackgroundTaskSpec:
    return BackgroundTaskSpec(
        user_id=user_id,
        session_id=session_id,
        origin_turn_id=origin_turn_id,
        title=title,
        goal=goal,
        selected_tools=list(selected_tools or ["web_search", "deep_research"]),
        trigger=trigger or RunTrigger("agent_self", None, user_id, "background"),
        timeout_seconds=timeout_seconds,
    )


@pytest.fixture
def store(runtime_paths_with_schema) -> BackgroundTaskStore:
    return BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))


# ----------------------------------------------------------------------
# Spec / task dataclass round-trips (serialization boundary sanity)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,terminal",
    [
        (BackgroundTaskStatus.PENDING, False),
        (BackgroundTaskStatus.RUNNING, False),
        (BackgroundTaskStatus.CANCELLING, False),
        (BackgroundTaskStatus.SUSPENDED_WAITING_USER, False),
        (BackgroundTaskStatus.SUCCEEDED, True),
        (BackgroundTaskStatus.FAILED, True),
        (BackgroundTaskStatus.CANCELLED, True),
    ],
)
async def test_completion_admission_requires_actual_terminal_task_state(store, status, terminal):
    task = BackgroundTask.new(_make_spec())
    await store.create_task(task)
    before = await store.get_task(task.task_id)
    task.status = status
    event = BackgroundTaskEvent.transition(
        task_id=task.task_id,
        attempt_index=0,
        from_status=BackgroundTaskStatus.PENDING,
        to_status=status,
    )
    assert status.is_terminal is terminal
    if terminal:
        assert await store.persist_terminal_transition(task, event) == task
        assert (await store.get_task(task.task_id)).status == status
        assert [record.to_status for record in await store.list_events(task.task_id)] == [status]
        assert await store.count_pending_completion_intents() == 1
    else:
        with pytest.raises(ValueError, match="require a terminal"):
            await store.persist_terminal_transition(task, event)
        assert await store.get_task(task.task_id) == before
        assert await store.list_events(task.task_id) == []
        assert await store.count_pending_completion_intents() == 0


# ----------------------------------------------------------------------
# Task persistence
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_and_get_task_round_trip(store: BackgroundTaskStore) -> None:
    assert await store.get_task("missing") is None
    spec = _make_spec(
        selected_tools=["a", "b"],
        trigger=RunTrigger("user_message", "chat_sse", "user-1", "foreground"),
        timeout_seconds=None,
    )
    spec.system_prompt = "stable prompt"
    spec.working_context = "run-local context"
    spec.ephemeral_context = "launch snapshot"
    task = BackgroundTask.new(spec)

    await store.create_task(task)
    fetched = await BackgroundTaskStore(db_path=store.db_path).get_task(task.task_id)

    assert fetched is not None
    assert fetched.task_id == task.task_id
    assert fetched.spec == task.spec
    assert fetched.status is BackgroundTaskStatus.PENDING
    assert fetched.attempt_index == 0
    assert fetched.result_payload == {}


@pytest.mark.asyncio
async def test_task_budget_persists_across_store_instances(
    store: BackgroundTaskStore,
) -> None:
    task = BackgroundTask.new(_make_spec())
    await store.create_task(task)

    initial = await store.ensure_task_execution_budget(
        root_turn_id=task.task_id,
        max_llm_calls=2,
        max_worker_launches=1,
    )
    first = await store.reserve_task_execution_budget(
        root_turn_id=task.task_id,
        resource="llm_calls",
        count=1,
        max_llm_calls=2,
        max_worker_launches=1,
    )

    restarted = BackgroundTaskStore(db_path=store.db_path)
    second = await restarted.reserve_task_execution_budget(
        root_turn_id=task.task_id,
        resource="llm_calls",
        count=1,
        max_llm_calls=99,
        max_worker_launches=99,
    )
    rejected = await restarted.reserve_task_execution_budget(
        root_turn_id=task.task_id,
        resource="llm_calls",
        count=1,
        max_llm_calls=99,
        max_worker_launches=99,
    )

    assert initial == (2, 0, 1, 0)
    assert first == (True, 2, 1, 1, 0)
    assert second == (True, 2, 2, 1, 0)
    assert rejected == (False, 2, 2, 1, 0)
    assert await restarted.reserve_task_execution_budget(
        root_turn_id=task.task_id, resource="worker_launches", count=1, max_llm_calls=2, max_worker_launches=1,
    ) == (True, 2, 2, 1, 1)
    assert await store.release_task_execution_budget(
        root_turn_id=task.task_id, resource="worker_launches", count=1,
    ) == (2, 2, 1, 0)
    with pytest.raises(ValueError):
        await store.release_task_execution_budget(root_turn_id=task.task_id, resource="worker_launches", count=1)


def _effect_intent(
    *,
    semantic_key: str = "semantic-1",
    task_id: str | None = "task-1",
) -> ToolEffectIntent:
    return ToolEffectIntent(
        semantic_key=semantic_key,
        scope_id="task:task-1",
        user_id="u-alice",
        session_id="s-1",
        turn_id="turn-root",
        task_id=task_id,
        tool_call_id="call-1",
        tool_name="file_write",
        replay_policy=ToolEffectReplayPolicy.RECONCILABLE,
        arguments_digest="digest-only",
    )


@pytest.mark.asyncio
async def test_effect_recovery_blocks_ambiguous_replay(
    store: BackgroundTaskStore,
) -> None:
    first = await store.begin_tool_effect(
        _effect_intent(),
        permit_ambiguous_retry=False,
    )

    recovered = await store.recover_incomplete_tool_effects()
    blocked = await store.begin_tool_effect(
        _effect_intent(),
        permit_ambiguous_retry=False,
    )
    safe_retry = await store.begin_tool_effect(
        _effect_intent(),
        permit_ambiguous_retry=True,
    )

    assert first.admitted is True
    assert recovered == 1
    assert blocked.admitted is False
    assert blocked.blocked_by_attempt_id == first.attempt_id
    assert blocked.blocked_state is ToolEffectState.UNCERTAIN
    assert safe_retry.admitted is True


@pytest.mark.asyncio
async def test_effect_completion_and_scoped_discard_preserve_unrelated_attempts(store):
    from dataclasses import replace
    from magi.core.sqlite import sqlite_connection_async

    admitted = await store.begin_tool_effect(_effect_intent(), permit_ambiguous_retry=False)
    await store.finish_tool_effect(attempt_id=admitted.attempt_id, state=ToolEffectState.SUCCEEDED)
    assert await store.list_unresolved_tool_effects() == []
    survivors = []
    for index, overrides in enumerate(
        [{"user_id": "u-other"}, {"session_id": "s-other"}, {"turn_id": "turn-other"}]
    ):
        result = await store.begin_tool_effect(
            replace(_effect_intent(semantic_key=f"other-{index}"), tool_call_id=f"call-other-{index}", **overrides),
            permit_ambiguous_retry=False,
        )
        assert result.admitted is True
        survivors.append(result.attempt_id)
    assert (
        await store.discard_tool_effects_for_scope(
            user_id="u-alice", session_id="s-1", turn_ids={"turn-root"}
        )
        == 1
    )
    async with sqlite_connection_async(store.db_path) as db:
        async with db.execute("SELECT attempt_id FROM tool_effect_attempts") as cursor:
            assert {row[0] for row in await cursor.fetchall()} == set(survivors)
    assert {row["attempt_id"] for row in await store.list_unresolved_tool_effects()} == set(
        survivors
    )


@pytest.mark.asyncio
async def test_update_task_persists_mutable_fields(store: BackgroundTaskStore) -> None:
    task = BackgroundTask.new(_make_spec())
    await store.create_task(task)

    task.status = BackgroundTaskStatus.RUNNING
    task.started_at = 1_700_000_000.0
    await store.update_task(task)

    task.status = BackgroundTaskStatus.SUCCEEDED
    task.summary = "done"
    task.result_payload = {"answer": "42"}
    task.finished_at = 1_700_000_500.0
    await store.update_task(task)

    fetched = await store.get_task(task.task_id)

    assert fetched is not None
    assert fetched.status is BackgroundTaskStatus.SUCCEEDED
    assert fetched.summary == "done"
    assert fetched.result_payload == {"answer": "42"}
    assert fetched.started_at == 1_700_000_000.0
    assert fetched.finished_at == 1_700_000_500.0
    assert fetched.updated_at >= task.started_at  # bumped by update_task


@pytest.mark.asyncio
async def test_delete_task_removes_task_and_events(store: BackgroundTaskStore) -> None:
    task = BackgroundTask.new(_make_spec())
    await store.create_task(task)
    await store.append_event(
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=0,
            from_status=None,
            to_status=BackgroundTaskStatus.PENDING,
        )
    )

    removed = await store.delete_task(task.task_id)

    assert removed is True
    assert await store.get_task(task.task_id) is None
    assert await store.list_events(task.task_id) == []
    # Idempotent: second delete returns False instead of raising.
    assert await store.delete_task(task.task_id) is False


@pytest.mark.asyncio
async def test_clear_all_removes_tasks_events_and_completion_intents(
    store: BackgroundTaskStore,
) -> None:
    private_marker = "magi-background-private-marker-that-must-not-survive"
    task = BackgroundTask.new(_make_spec(goal=private_marker))
    await store.create_task(task)
    task.status = BackgroundTaskStatus.SUCCEEDED
    task.summary = "private completion summary"
    task.result_payload = {"private": "result"}
    await store.persist_terminal_transition(
        task,
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=task.attempt_index,
            from_status=BackgroundTaskStatus.PENDING,
            to_status=BackgroundTaskStatus.SUCCEEDED,
            message="private terminal event",
        ),
    )

    removed = await store.clear_all()

    assert removed == {
        "tool_effect_attempts": 0,
        "background_tasks": 1,
        "background_task_events": 1,
        "background_task_completion_intents": 1,
    }
    assert await store.get_task(task.task_id) is None
    assert await store.list_events(task.task_id) == []
    assert await store.count_pending_completion_intents() == 0
    assert_sqlite_fragment_absent(store.db_path, private_marker)


# ----------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_tasks_filters_by_user_and_session(store: BackgroundTaskStore) -> None:
    alice_s1 = BackgroundTask.new(_make_spec(user_id="alice", session_id="s-1"))
    alice_s2 = BackgroundTask.new(_make_spec(user_id="alice", session_id="s-2"))
    bob_s1 = BackgroundTask.new(_make_spec(user_id="bob", session_id="s-1"))

    for task in (alice_s1, alice_s2, bob_s1):
        await store.create_task(task)

    alice_all = await store.list_tasks(user_id="alice")
    alice_s1_only = await store.list_tasks(user_id="alice", session_id="s-1")
    bob_all = await store.list_tasks(user_id="bob")

    alice_ids = {task.task_id for task in alice_all}
    assert alice_ids == {alice_s1.task_id, alice_s2.task_id}
    assert [task.task_id for task in alice_s1_only] == [alice_s1.task_id]
    assert [task.task_id for task in bob_all] == [bob_s1.task_id]


@pytest.mark.asyncio
async def test_list_tasks_filters_by_status(store: BackgroundTaskStore) -> None:
    pending = BackgroundTask.new(_make_spec(origin_turn_id="t-pending"))
    running = BackgroundTask.new(_make_spec(origin_turn_id="t-running"))
    succeeded = BackgroundTask.new(_make_spec(origin_turn_id="t-ok"))
    running.status = BackgroundTaskStatus.RUNNING
    succeeded.status = BackgroundTaskStatus.SUCCEEDED
    for task in (pending, running, succeeded):
        await store.create_task(task)

    active = await store.list_tasks(
        statuses=[BackgroundTaskStatus.PENDING, BackgroundTaskStatus.RUNNING]
    )

    assert {task.task_id for task in active} == {pending.task_id, running.task_id}


@pytest.mark.asyncio
async def test_list_pending_ids_returns_fifo_order(store: BackgroundTaskStore) -> None:
    first = BackgroundTask.new(_make_spec(origin_turn_id="t-a"))
    second = BackgroundTask.new(_make_spec(origin_turn_id="t-b"))
    third = BackgroundTask.new(_make_spec(origin_turn_id="t-c"))
    # Force deterministic created_at ordering (BackgroundTask.new stamps time()
    # but the resolution may be too coarse on fast runs).
    first.created_at = 10.0
    second.created_at = 20.0
    third.created_at = 30.0
    for task in (third, first, second):  # insert out of order on purpose
        await store.create_task(task)

    for status in BackgroundTaskStatus:
        if status == BackgroundTaskStatus.PENDING:
            continue
        excluded = BackgroundTask.new(_make_spec())
        excluded.status = status
        excluded.created_at = 15.0
        await store.create_task(excluded)

    pending = await store.list_pending_ids()

    assert pending == [
        first.task_id,
        second.task_id,
        third.task_id,
    ]


# ----------------------------------------------------------------------
# Restart recovery (decision 5: mark stale running → failed)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recovery_honors_pending_cancellation_and_fails_lost_runs(
    store: BackgroundTaskStore,
) -> None:
    running = BackgroundTask.new(_make_spec(origin_turn_id="t-running"))
    running.status = BackgroundTaskStatus.RUNNING
    running.started_at = 100.0
    cancelling = BackgroundTask.new(_make_spec(origin_turn_id="t-cancelling"))
    cancelling.status = BackgroundTaskStatus.CANCELLING
    cancelling.started_at = 100.0
    suspended = BackgroundTask.new(_make_spec(origin_turn_id="t-suspended"))
    suspended.status = BackgroundTaskStatus.SUSPENDED_WAITING_USER
    suspended.started_at = 100.0
    pending = BackgroundTask.new(_make_spec(origin_turn_id="t-pending"))
    succeeded = BackgroundTask.new(_make_spec(origin_turn_id="t-ok"))
    succeeded.status = BackgroundTaskStatus.SUCCEEDED
    for task in (running, cancelling, suspended, pending, succeeded):
        await store.create_task(task)

    recovered = await store.recover_interrupted_tasks(cancel_pending=False)

    recovered_ids = {task.task_id for task in recovered}
    assert recovered_ids == {running.task_id, cancelling.task_id, suspended.task_id}

    for task in recovered:
        if task.task_id == cancelling.task_id:
            assert task.status is BackgroundTaskStatus.CANCELLED
            assert task.cancel_reason == "user_requested"
        else:
            assert task.status is BackgroundTaskStatus.FAILED
            assert task.error == "backend_restart"
        assert task.finished_at is not None
        events = await store.list_events(task.task_id)
        assert events[-1].to_status is task.status
        assert events[-1].message == (task.cancel_reason or "backend_restart")

    assert {item.task.task_id for item in await store.list_pending_completions()} == recovered_ids

    fetched_pending = await store.get_task(pending.task_id)
    fetched_succeeded = await store.get_task(succeeded.task_id)
    assert fetched_pending is not None and fetched_pending.status is BackgroundTaskStatus.PENDING
    assert (
        fetched_succeeded is not None and fetched_succeeded.status is BackgroundTaskStatus.SUCCEEDED
    )

    first_pass = [
        await store.get_task(task.task_id) for task in (running, cancelling, suspended, pending, succeeded)
    ]
    assert await store.recover_interrupted_tasks(cancel_pending=False) == []
    assert [
        await store.get_task(task.task_id) for task in (running, cancelling, suspended, pending, succeeded)
    ] == first_pass


# ----------------------------------------------------------------------
# Event log (append-only, creation order)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_event_log_orders_by_creation_time_then_event_id(
    store: BackgroundTaskStore,
) -> None:
    task = BackgroundTask.new(_make_spec())
    await store.create_task(task)
    events = [
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=0,
            from_status=None,
            to_status=BackgroundTaskStatus.PENDING,
            message="enqueued",
        ),
        BackgroundTaskEvent.transition(
            task_id=task.task_id,
            attempt_index=0,
            from_status=BackgroundTaskStatus.PENDING,
            to_status=BackgroundTaskStatus.RUNNING,
            message="slot acquired",
        ),
        BackgroundTaskEvent.progress(
            task_id=task.task_id,
            attempt_index=0,
            message="tool_call:web_search",
            payload={"query": "transformer distillation"},
        ),
    ]
    for event, timestamp, event_id in zip(events, [20.0, 10.0, 10.0], ["evt-3", "evt-2", "evt-1"]):
        event.created_at = timestamp
        event.event_id = event_id
        await store.append_event(event)
    fetched = await store.list_events(task.task_id)
    assert fetched == [events[2], events[1], events[0]]
    assert await store.list_events(task.task_id, limit=2) == [events[2], events[1]]


@pytest.mark.asyncio
async def test_list_events_scopes_to_single_task(store: BackgroundTaskStore) -> None:
    task_a = BackgroundTask.new(_make_spec(origin_turn_id="t-a"))
    task_b = BackgroundTask.new(_make_spec(origin_turn_id="t-b"))
    await store.create_task(task_a)
    await store.create_task(task_b)
    await store.append_event(
        BackgroundTaskEvent.transition(
            task_id=task_a.task_id,
            attempt_index=0,
            from_status=None,
            to_status=BackgroundTaskStatus.PENDING,
        )
    )
    await store.append_event(
        BackgroundTaskEvent.transition(
            task_id=task_b.task_id,
            attempt_index=0,
            from_status=None,
            to_status=BackgroundTaskStatus.PENDING,
        )
    )

    events_a = await store.list_events(task_a.task_id)
    events_b = await store.list_events(task_b.task_id)

    assert len(events_a) == 1
    assert len(events_b) == 1
    assert events_a[0].task_id == task_a.task_id
    assert events_b[0].task_id == task_b.task_id


# ----------------------------------------------------------------------
# Retention GC
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_purge_expired_removes_old_terminal_tasks_and_events(
    store: BackgroundTaskStore,
) -> None:
    old_success = BackgroundTask.new(_make_spec(origin_turn_id="t-old"))
    old_success.status = BackgroundTaskStatus.SUCCEEDED
    old_success.finished_at = 100.0
    old_success.updated_at = 100.0
    await store.create_task(old_success)
    await store.append_event(
        BackgroundTaskEvent.transition(
            task_id=old_success.task_id,
            attempt_index=0,
            from_status=BackgroundTaskStatus.RUNNING,
            to_status=BackgroundTaskStatus.SUCCEEDED,
        )
    )

    recent_success = BackgroundTask.new(_make_spec(origin_turn_id="t-recent"))
    recent_success.status = BackgroundTaskStatus.SUCCEEDED
    recent_success.finished_at = 10_000.0
    recent_success.updated_at = 10_000.0
    await store.create_task(recent_success)

    # now = 10_500, retention = 1000s  => cutoff = 9_500 => only the
    # 100.0 row is expired. recent_success (10_000) is preserved.
    deleted = await store.purge_expired(retention_seconds=1000.0, now=10_500.0)
    assert deleted == 1

    assert await store.get_task(old_success.task_id) is None
    assert await store.get_task(recent_success.task_id) is not None
    assert await store.list_events(old_success.task_id) == []


@pytest.mark.asyncio
async def test_purge_expired_never_touches_active_tasks(
    store: BackgroundTaskStore,
) -> None:
    running = BackgroundTask.new(_make_spec(origin_turn_id="t-run"))
    running.status = BackgroundTaskStatus.RUNNING
    running.updated_at = 0.0
    await store.create_task(running)

    pending = BackgroundTask.new(_make_spec(origin_turn_id="t-pend"))
    pending.status = BackgroundTaskStatus.PENDING
    pending.updated_at = 0.0
    await store.create_task(pending)

    deleted = await store.purge_expired(retention_seconds=1.0, now=10_000.0)

    assert deleted == 0
    assert await store.get_task(running.task_id) is not None
    assert await store.get_task(pending.task_id) is not None


@pytest.mark.asyncio
async def test_purge_expired_noop_when_retention_zero(
    store: BackgroundTaskStore,
) -> None:
    finished = BackgroundTask.new(_make_spec(origin_turn_id="t-zero"))
    finished.status = BackgroundTaskStatus.FAILED
    finished.finished_at = 1.0
    finished.updated_at = 1.0
    await store.create_task(finished)

    deleted = await store.purge_expired(retention_seconds=0.0, now=10_000.0)

    assert deleted == 0
    assert await store.get_task(finished.task_id) is not None
