from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from _shared.chat_inputs import accept_chat_input
from magi.agent.runtime.contracts import FactRecord
from magi.agent.runtime.task_agent import TaskAgentBatchDiscarded
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.events.events import EventTypes
from magi.runtime_trace.work_attribution import AuxiliaryDispatch
from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.task_budget import (
    TaskBudgetExceeded,
    current_task_budget,
    consume_task_llm_calls,
    prepay_task_llm_calls,
    reserve_task_worker_launches,
    task_execution_budget_scope,
)
from _shared.chat_continuation import verify_completed_continuation
from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.chat.task_agent.postprocess.constants import CHAT_TOOL_LOOP_STEP_EVENT_TYPE
from magi.core.sqlite import sqlite_connection_async


@pytest.fixture
def chat_db_path(tmp_path: Path, ensure_db_schema) -> Path:
    db_path = tmp_path / "chat.db"
    ensure_db_schema("chat", db_path)
    return db_path


async def _create_root_turn(store: ChatStore, turn_id: str = "turn-root") -> None:
    await accept_chat_input(store,
        session_id="session-budget",
        user_id="user-budget",
        turn_id=turn_id,
        message_text="Run one bounded task.",
        created_at_ms=100,
    )


@pytest.mark.asyncio
async def test_budget_survives_store_restart_and_preserves_original_limits(
    chat_db_path: Path,
) -> None:
    db_path = str(chat_db_path)
    store = ChatStore(db_path=db_path)
    await _create_root_turn(store)

    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"),
        store=store,
        max_llm_calls=2,
        max_worker_launches=1,
    ):
        await consume_task_llm_calls()
        await reserve_task_worker_launches()

    restarted = ChatStore(db_path=db_path)
    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"),
        store=restarted,
        max_llm_calls=99,
        max_worker_launches=99,
    ) as budget:
        assert budget.max_llm_calls == 2
        assert budget.llm_calls == 1
        assert budget.max_worker_launches == 1
        assert budget.worker_launches == 1
        await consume_task_llm_calls()
        with pytest.raises(TaskBudgetExceeded, match="llm_calls"):
            await consume_task_llm_calls()
        with pytest.raises(TaskBudgetExceeded, match="worker_launches"):
            await reserve_task_worker_launches()


@pytest.mark.asyncio
async def test_concurrent_admissions_cannot_oversell_durable_budget(
    chat_db_path: Path,
) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)

    async def reserve_once() -> bool:
        async with task_execution_budget_scope(
            root=TaskBudgetRoot("chat", "turn-root"),
            store=store,
            max_llm_calls=3,
        ):
            try:
                await consume_task_llm_calls()
            except TaskBudgetExceeded:
                return False
            return True

    outcomes = await asyncio.gather(*(reserve_once() for _ in range(7)))

    assert outcomes.count(True) == 3
    assert outcomes.count(False) == 4
    state = await store.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=3,
        max_worker_launches=8,
    )
    assert state == (3, 3, 8, 0)


@pytest.mark.asyncio
async def test_concurrent_worker_admissions_cannot_oversell_durable_budget(
    chat_db_path: Path,
) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)

    async def reserve_once() -> bool:
        async with task_execution_budget_scope(
            root=TaskBudgetRoot("chat", "turn-root"),
            store=store,
            max_worker_launches=3,
        ):
            try:
                await reserve_task_worker_launches()
            except TaskBudgetExceeded:
                return False
            return True

    outcomes = await asyncio.gather(*(reserve_once() for _ in range(9)))

    assert outcomes.count(True) == 3
    assert outcomes.count(False) == 6
    state = await store.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=30,
        max_worker_launches=3,
    )
    assert state == (60, 0, 3, 3)


@pytest.mark.asyncio
async def test_independent_store_instances_serialize_reserve_and_refund(
    chat_db_path: Path,
) -> None:
    first = ChatStore(db_path=str(chat_db_path))
    second = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(first)

    async def reserve_then_refund(store: ChatStore) -> None:
        async with task_execution_budget_scope(
            root=TaskBudgetRoot("chat", "turn-root"),
            store=store,
            max_llm_calls=12,
        ):
            await prepay_task_llm_calls()

    await asyncio.gather(
        *(reserve_then_refund(first if index % 2 == 0 else second) for index in range(12))
    )

    state = await first.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=12,
        max_worker_launches=8,
    )
    assert state == (12, 0, 8, 0)


@pytest.mark.asyncio
async def test_unused_prepaid_capacity_is_released_durably(
    chat_db_path: Path,
) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)

    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"),
        store=store,
        max_llm_calls=2,
    ) as budget:
        await prepay_task_llm_calls()
        assert budget.llm_calls == 1

    reloaded = await store.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=2,
        max_worker_launches=8,
    )
    assert reloaded == (2, 0, 8, 0)


async def _admit_root(store: ChatStore, attempt: int) -> tuple[ChatTaskAgent, ChatRuntimeContext]:
    command = 103 + attempt
    if attempt:
        assert await store.prepare_user_turn_delivery_attempt(
            turn_id="turn-root", expected_attempt_no=attempt - 1, updated_at_ms=300 * attempt,
        )
    assert await store.mark_user_turn_delivery_queued(
        turn_id="turn-root", delivery_attempt_no=attempt, command_id=command, updated_at_ms=150 + 300 * attempt,
    )
    assert await store.mark_user_turn_delivery_admitted(
        turn_id="turn-root", delivery_attempt_no=attempt, command_id=command, updated_at_ms=200 + 300 * attempt,
    )
    agent = ChatTaskAgent(agent_id="user-budget", chat_store=store)
    fact = FactRecord(
        agent_id="chat:user-budget", event_type=EventTypes.USER_MESSAGE,
        payload=dict(user_id="user-budget", session_id="session-budget", turn_id="turn-root", content="Run one bounded task."),
        delivery_attempt_no=attempt, runtime_command_id=command,
    )
    return agent, await agent.build_context(await agent.merge_facts([fact]))


@pytest.mark.asyncio
async def test_chat_redrive_reopens_the_original_budget_in_a_new_actor(chat_db_path, bound_chat_reader):
    path = str(chat_db_path)
    store = ChatStore(db_path=path)
    await _create_root_turn(store)
    first, initial = await _admit_root(store, 0)
    async with first.execution_scope(initial):
        await consume_task_llm_calls()
        await reserve_task_worker_launches()
    reopened = ChatStore(db_path=path)
    second, replay = await _admit_root(reopened, 1)
    assert initial.active_run.run_id and replay.active_run.run_id != initial.active_run.run_id
    async with second.execution_scope(replay):
        budget = current_task_budget()
        assert budget is not None
        assert (budget.llm_calls, budget.worker_launches) == (1, 1)
        attempt = AuxiliaryDispatch().attributes
        assert (attempt["root_kind"], attempt["root_id"], attempt["branch_id"]) == (
            "chat", "turn-root", replay.active_run.run_id,
        )
        await consume_task_llm_calls()
    state = await reopened.ensure_task_execution_budget(root_turn_id="turn-root", max_llm_calls=9, max_worker_launches=2)
    assert state == (60, 2, 8, 1)


@pytest.mark.asyncio
async def test_passive_chat_events_cannot_claim_the_session_budget(chat_db_path, bound_chat_reader):
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    agent, initial = await _admit_root(store, 0)
    event = FactRecord(
        agent_id="chat:user-budget", event_type=CHAT_TOOL_LOOP_STEP_EVENT_TYPE,
        payload=dict(user_id="user-budget", session_id="session-budget", root_turn_id="turn-root"),
    )
    passive = await agent.build_context(await agent.merge_facts([event]))
    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"), store=store, branch_id=initial.active_run.run_id,
    ):
        original = current_task_budget()
        assert original is not None
        async with agent.execution_scope(passive):
            assert current_task_budget() is None
            assert "root_id" not in AuxiliaryDispatch().attributes
        assert current_task_budget() is original
        assert AuxiliaryDispatch().attributes["branch_id"] == initial.active_run.run_id


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["redrive", "revision", "missing", "payload"])
async def test_only_the_live_admitted_command_can_bind_a_chat_budget(chat_db_path, bound_chat_reader, change):
    path = str(chat_db_path)
    store = ChatStore(db_path=path)
    await _create_root_turn(store)
    agent, context = await _admit_root(store, 0)
    if change == "redrive":
        await _admit_root(ChatStore(db_path=path), 1)
    elif change == "revision":
        context.active_run.revision += 1
    elif change == "missing":
        context.latest_fact = None
    else:
        context.latest_payload.turn_id = "unrelated"
    with pytest.raises(TaskAgentBatchDiscarded):
        async with agent.execution_scope(context):
            await consume_task_llm_calls()
    assert await store.ensure_task_execution_budget(
        root_turn_id="turn-root", max_llm_calls=9, max_worker_launches=2,
    ) == (9, 0, 2, 0)


@pytest.mark.asyncio
async def test_deleting_root_turn_cascades_execution_budget(
    chat_db_path: Path,
) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    await store.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=30,
        max_worker_launches=8,
    )

    async with sqlite_connection_async(store.db_path, profile="mixed") as db:
        await db.execute("DELETE FROM chat_turns WHERE turn_id = ?", ("turn-root",))
        await db.commit()
        cursor = await db.execute("SELECT COUNT(*) FROM chat_task_execution_budgets")
        row = await cursor.fetchone()

    assert row is not None
    assert int(row[0]) == 0


@pytest.mark.asyncio
async def test_deleting_root_while_prepaid_scope_unwinds_is_safe(
    chat_db_path: Path,
) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)

    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"),
        store=store,
    ):
        await prepay_task_llm_calls()
        async with sqlite_connection_async(store.db_path, profile="mixed") as db:
            await db.execute("DELETE FROM chat_turns WHERE turn_id = ?", ("turn-root",))
            await db.commit()


@pytest.mark.asyncio
async def test_budget_rejects_unknown_root_turn(chat_db_path: Path) -> None:
    store = ChatStore(db_path=str(chat_db_path))

    with pytest.raises(ValueError, match="root turn does not exist"):
        async with task_execution_budget_scope(
            root=TaskBudgetRoot("chat", "missing-turn"),
            store=store,
        ):
            pass


@pytest.mark.asyncio
async def test_rollback_only_restores_reserved_worker_capacity(chat_db_path):
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    async with task_execution_budget_scope(root=TaskBudgetRoot("chat", "turn-root"), store=store) as budget:
        await consume_task_llm_calls()
        await budget.reserve_worker_launches(3)
        await budget.release_worker_launches(2)
        assert (budget.llm_calls, budget.worker_launches) == (1, 1)
        with pytest.raises(ValueError):
            await budget.release_worker_launches(2)
    async with task_execution_budget_scope(root=TaskBudgetRoot("chat", "turn-root"), store=ChatStore(db_path=str(chat_db_path))) as budget:
        assert (budget.llm_calls, budget.worker_launches) == (1, 1)

@pytest.mark.asyncio
async def test_chat_cannot_upgrade_an_admitted_budget_after_restart(chat_db_path: Path, bound_chat_reader) -> None:
    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    await store.ensure_task_execution_budget(root_turn_id="turn-root", max_llm_calls=30, max_worker_launches=2)
    chat_agent, context = await _admit_root(ChatStore(db_path=str(chat_db_path)), 0)
    async with chat_agent.execution_scope(context):
        await consume_task_llm_calls(30)
        with pytest.raises(TaskBudgetExceeded):
            await consume_task_llm_calls()

@pytest.mark.asyncio
async def test_single_resume_claim_needs_an_existing_root_and_survives_reopen(chat_db_path: Path) -> None:
    async def claim(**override: str) -> bool:
        origin = dict(root_turn_id="turn-root", user_id="user-budget", session_id="session-budget", run_id="run-1")
        return await ChatStore(db_path=str(chat_db_path)).claim_task_continuation(**(origin | override))

    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    assert not await claim()
    async with task_execution_budget_scope(root=TaskBudgetRoot("chat", "turn-root"), store=store, max_llm_calls=4) as root:
        await root.reserve_llm_calls(3)
        await root.reserve_worker_launches()
    assert not await claim(user_id="other")
    assert not await claim(session_id="other")
    assert sum(await asyncio.gather(*(claim() for _ in range(6)))) == 1
    assert not await claim(run_id="run-renamed")
    assert await store.ensure_task_execution_budget(
        root_turn_id="turn-root", max_llm_calls=60, max_worker_launches=8,
    ) == (4, 3, 8, 1)

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", [
        "run_id = 'other'", "superseded_by_turn_id = 'new'",
        *(f"status = '{status}'" for status in (
            "cancelled", "completed", "partial", "uncertain", "blocked", "interrupted", "merged", "failed",
        )),
    ],
)
async def test_no_continuation_after_replacement_or_cancellation(chat_db_path: Path, change: str) -> None:
    import sqlite3
    from contextlib import closing

    store = ChatStore(db_path=str(chat_db_path))
    await _create_root_turn(store)
    await store.ensure_task_execution_budget(root_turn_id="turn-root", max_llm_calls=5, max_worker_launches=2)
    with closing(sqlite3.connect(chat_db_path)) as db, db:
        db.execute(f"UPDATE chat_turns SET {change} WHERE turn_id='turn-root'")
    assert not await store.claim_task_continuation(
        root_turn_id="turn-root", user_id="user-budget", session_id="session-budget", run_id="run-1",
    )

@pytest.mark.asyncio
async def test_completed_continuation_requires_the_matching_receipt(chat_db_path: Path) -> None:
    await verify_completed_continuation(ChatStore(db_path=str(chat_db_path)))


@pytest.mark.asyncio
async def test_a_second_actor_cannot_claim_the_same_attempt(chat_db_path, bound_chat_reader):
    path = str(chat_db_path)
    store = ChatStore(db_path=path)
    await _create_root_turn(store)
    agent, initial = await _admit_root(store, 0)
    other = ChatTaskAgent(agent_id="user-budget", chat_store=ChatStore(db_path=path))
    with pytest.raises(TaskAgentBatchDiscarded):
        await other.build_context(await other.merge_facts([initial.latest_fact]))
    assert other._session_run_coordinator.get_active_run("session-budget") is None
    turn = await store.get_turn("turn-root")
    assert turn.run_id == initial.active_run.run_id and turn.status == "running"
    async with agent.execution_scope(initial):
        assert AuxiliaryDispatch().attributes["branch_id"] == initial.active_run.run_id
