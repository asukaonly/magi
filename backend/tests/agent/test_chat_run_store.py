from __future__ import annotations

from dataclasses import replace

import pytest

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt

from magi.chat.task_agent.run_store import SessionRunStore
from magi.control.run_control import CancellationRaised, null_run_control
from magi.memory.l0.attention import (
    AttentionActionType,
    AttentionKind,
    AttentionUpdateAction,
)
from magi.memory.l0.working_memory import L0WorkingMemoryStore


async def _seed_attention(
    workbench_store: L0WorkingMemoryStore,
) -> list[dict[str, object]]:
    updated = await workbench_store.apply_attention_actions(
        session_id="session-1",
        actions=[
            AttentionUpdateAction(
                action=AttentionActionType.ADD,
                kind=AttentionKind.FOCUS,
                summary="Keep discussing the login flow",
                source_turn_ids=("turn-context",),
            )
        ],
        expected_revision=0,
        last_processed_turn_id="turn-context",
    )
    assert updated is not None
    return updated["items"]


def test_request_cancel_marks_active_run_cancelling() -> None:
    store = SessionRunStore()
    root = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")

    cancelling_run = store.request_cancel(root, requested_by="local_user")

    assert cancelling_run.status == "cancelling"
    assert cancelling_run.cancel_requested_by == "local_user"
    assert cancelling_run.cancel_reason == "user_cancel"
    assert cancelling_run.cancel_anchor_turn_id == "turn-1"
    assert cancelling_run.cancel_requested_at is not None

    assert store.complete_active_run_with_pending_inputs(cancelling_run) == (True, [])
    cancelled = store.get_active_run("session-1")
    assert cancelled.status == "cancelled"
    assert cancelled.cancel_requested_by == "local_user"
    assert cancelled.cancel_reason == "user_cancel"
    assert cancelled.cancel_anchor_turn_id == "turn-1"
    assert cancelled.cancel_requested_at == cancelling_run.cancel_requested_at
    assert store.get_active_run("session-1") == cancelled


def test_complete_active_run_clears_session_state() -> None:
    store = SessionRunStore()
    expected = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")
    store.register_active_run_control(expected, null_run_control())
    store.append_pending_turn("session-1", ChatInputAttempt("turn-2", 0, 302))

    completed = store.complete_active_run_with_pending_inputs(expected)[0]

    assert completed is True
    assert store.get_active_run("session-1") is None
    assert store.get_active_run_control(expected) is None


def test_cancel_completion_unregisters_active_run_control() -> None:
    store = SessionRunStore()
    expected = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")
    store.register_active_run_control(expected, null_run_control())
    store.request_cancel(expected, requested_by="local_user")

    completed = store.complete_active_run_with_pending_inputs(expected)[0]

    assert completed is True
    assert store.get_active_run_control(expected) is None


def test_replacing_session_root_discards_only_obsolete_controls() -> None:
    store = SessionRunStore()
    old_control = null_run_control()
    new_control = null_run_control()
    expected = store.create_active_run(session_id="session-1", run_id="run-old")
    store.register_active_run_control(expected, old_control)

    new = store.create_active_run(session_id="session-1", run_id="run-new")
    store.register_active_run_control(new, new_control)

    assert store.get_active_run_control(expected) is None
    assert store.complete_active_run_with_pending_inputs(expected) == (False, [])
    assert store.get_active_run_control(new) is new_control


def test_stale_revision_completion_does_not_clear_new_revision_control() -> None:
    store = SessionRunStore()
    expected = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")
    store.register_active_run_control(expected, null_run_control())

    new = store.create_active_run("session-1", run_id="run-1", revision=1, root_turn_id="turn-1")
    new_control = null_run_control()
    store.register_active_run_control(new, new_control)

    assert store.complete_active_run_with_pending_inputs(expected) == (False, [])
    assert store.get_active_run_control(new) is new_control


def test_complete_active_run_atomically_returns_current_unconsumed_inputs() -> None:
    store = SessionRunStore()
    expected = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")
    pending = store.append_pending_turn("session-1", ChatInputAttempt("turn-input", 0, 302))

    assert pending.turn_id == "turn-input"
    assert pending.revision == 0
    assert pending.attempt == ChatInputAttempt("turn-input", 0, 302)
    assert store.get_active_run("session-1").pending_turns == [pending]

    completed, pending_inputs = store.complete_active_run_with_pending_inputs(expected)

    assert completed is True
    assert pending_inputs == [pending]
    assert store.get_active_run("session-1") is None


def test_complete_active_run_mismatch_does_not_detach_pending_inputs() -> None:
    store = SessionRunStore()
    expected = store.create_active_run(session_id="session-1", run_id="run-current")
    store.append_pending_turn("session-1", ChatInputAttempt("turn-input", 0, 302))

    completed, pending_inputs = store.complete_active_run_with_pending_inputs(replace(expected, run_id="run-stale"))

    active_run = store.get_active_run("session-1")
    assert completed is False
    assert pending_inputs == []
    assert active_run is not None
    assert [turn.turn_id for turn in active_run.pending_turns] == [
        "turn-input"
    ]


@pytest.mark.asyncio
async def test_run_lifecycle_preserves_existing_attention_at_each_transition(tmp_path):
    workbench_store = L0WorkingMemoryStore(
        checkpoint_db_path=str(tmp_path / "memory.db"), restore_on_restart=False
    )
    store = SessionRunStore(workbench_store=workbench_store)
    attention_before = await _seed_attention(workbench_store)
    run = store.create_active_run(
        session_id="session-1",
        run_id="run-1",
        root_turn_id="turn-1",
        root_user_message="Inspect the login flow",
    )
    assert (run.session_id, run.run_id, run.revision) == ("session-1", "run-1", 0)
    assert run.pending_turns == []
    assert store.get_active_run("session-1") == run
    assert (await workbench_store.get_workbench("session-1"))["attention_items"] == attention_before
    store.create_active_run(
        "session-1", run_id="run-1", revision=1,
        root_turn_id="turn-2", root_user_message="Switch to the checkout issue instead",
    )
    current = store.get_active_run("session-1")
    assert current.root_turn_id == "turn-2"
    assert current.root_user_message == "Switch to the checkout issue instead"
    assert current.revision == 1
    assert (await workbench_store.get_workbench("session-1"))["attention_items"] == attention_before
    assert store.complete_active_run_with_pending_inputs(current)[0] is True
    assert store.get_active_run("session-1") is None
    assert (await workbench_store.get_workbench("session-1"))["attention_items"] == attention_before


def test_run_snapshot_cannot_replace_an_owner_or_remove_real_input() -> None:
    store = SessionRunStore()
    store.create_active_run("s", root_turn_id="root", run_id="r")
    item = store.append_pending_turn("s", ChatInputAttempt("next", 0, 302))
    copy = store.get_active_run("s")
    copy.pending_turns.clear()
    copy.status = "cancelled"
    assert store.get_active_run("s").pending_turns == [item]
    assert store.get_active_run("s").status == "running"


@pytest.mark.parametrize(("run_id", "revision", "anchor"), [
    ("old", 0, "root"), ("r", 1, "root"), ("r", 0, "other"),
])
def test_cancellation_must_match_the_live_run_revision_and_root(run_id, revision, anchor):
    store = SessionRunStore()
    original = store.create_active_run("s", root_turn_id="root", run_id="r")
    assert store.request_cancel(
        replace(original, run_id=run_id, revision=revision, root_turn_id=anchor), requested_by="owner",
    ) is None
    assert store.get_active_run("s") == original


def test_live_run_stores_own_independent_state_and_controls():
    first = SessionRunStore()
    second = SessionRunStore()
    run = first.create_active_run(session_id="session-1", run_id="run-1")
    control = null_run_control()
    first.register_active_run_control(run, control)
    first.append_pending_turn("session-1", ChatInputAttempt("first-input", 0, 302))
    assert second.get_active_run("session-1") is None
    assert second.get_active_run_control(run) is None
    other = second.create_active_run(session_id="session-1", run_id="run-2")
    assert second.complete_active_run_with_pending_inputs(other)[0] is True
    active = first.get_active_run("session-1")
    assert active.run_id == "run-1"
    assert [turn.turn_id for turn in active.pending_turns] == ["first-input"]
    assert first.get_active_run_control(run) is control


def test_running_revision_clears_previous_cancel_metadata() -> None:
    store = SessionRunStore()
    root = store.create_active_run(session_id="session-1", run_id="run-1", root_turn_id="turn-1")
    store.request_cancel(root, requested_by="local_user")

    store.create_active_run("session-1", run_id="run-1", revision=1, root_turn_id="turn-1")
    active_run = store.get_active_run("session-1")

    assert active_run is not None
    assert active_run.status == "running"
    assert active_run.cancel_requested_at is None
    assert active_run.cancel_requested_by is None
    assert active_run.cancel_reason is None
    assert active_run.cancel_anchor_turn_id is None


def test_same_run_id_and_revision_do_not_authorize_a_redriven_command() -> None:
    store = SessionRunStore()
    old = store.create_active_run(
        "session-1", run_id="run-1", root_turn_id="turn-1", root_attempt=ChatInputAttempt("turn-1", 0, 301),
    )
    new = store.create_active_run(
        "session-1", run_id="run-1", root_turn_id="turn-1", root_attempt=ChatInputAttempt("turn-1", 1, 303),
    )
    pending = store.append_pending_turn("session-1", ChatInputAttempt("turn-input", 0, 302))
    assert store.complete_active_run_with_pending_inputs(old) == (False, [])
    assert store.complete_active_run_with_pending_inputs(new) == (True, [pending])


def test_control_binding_rejects_stale_snapshots_and_foreign_finalizers() -> None:
    store = SessionRunStore()
    old = store.create_active_run("session-1", run_id="run-1", revision=0)
    new = store.create_active_run("session-1", run_id="run-1", revision=1)
    control = null_run_control()
    store.register_active_run_control(new, control)
    with pytest.raises(CancellationRaised, match="root_superseded"):
        store.register_active_run_control(old, null_run_control())
    with pytest.raises(ValueError, match="already owns"):
        store.register_active_run_control(new, null_run_control())
    store.unregister_active_run_control(old, control)
    store.unregister_active_run_control(new, null_run_control())
    assert store.get_active_run_control(new) is control


@pytest.mark.asyncio
async def test_cancellation_is_bound_to_the_exact_admission_without_polling():
    import asyncio

    store = SessionRunStore()

    def bind(attempt):
        run = store.create_active_run(
            "session", run_id="shared", root_turn_id="root",
            root_attempt=ChatInputAttempt("root", attempt, 300 + attempt),
        )
        control = null_run_control()
        store.register_active_run_control(run, control)
        return run, control

    old, previous = bind(0)
    current, live = bind(1)
    assert not store.owns_run(old) and store.owns_run(current)
    assert store.request_cancel(old, requested_by="user", replacement=ChatInputAttempt("next", 0, 401)) is None
    assert store.get_active_run("session") == current
    assert not await live.cancel_token.is_cancelled()

    waiter = asyncio.create_task(live.cancel_token.wait())
    await asyncio.sleep(0)
    stopped = store.request_cancel(current, requested_by="user", reason="first")
    assert stopped is not None
    assert store.request_cancel(current, requested_by="system", reason="later") == stopped
    assert store.complete_active_run_with_pending_inputs(current) == (True, [])
    await asyncio.wait_for(waiter, 1)
    assert live.cancel_token.reason == "first"
    assert not await previous.cancel_token.is_cancelled()
