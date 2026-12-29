"""Root controls must match both the live and admitted owner before changing either."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.chat_delivery import reply_port

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt
from magi.control.run_control import null_run_control

from agent.test_chat_postprocess_service import (
    _create_admitted_user_turn,
    _plain_non_streamed_context_and_result,
    chat_store as chat_store,
)
from magi.control.run_control import CancellationRaised
from magi.control.session_store import ControlSessionStore
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("bound_chat_reader")]


@pytest.fixture
async def running(chat_store, monkeypatch):
    children = SimpleNamespace(cancel_run_workers=AsyncMock(return_value=[]))
    plans = ControlSessionStore()
    monkeypatch.setattr(plans, "cancel_run_plan", AsyncMock())
    agent = ChatTaskAgent(
        agent_id="session-1", llm_adapter=SimpleNamespace(), chat_store=chat_store,
        child_runs=children, run_plan_store=plans,
    )
    post = agent._postprocess_service
    monkeypatch.setattr(post, "emit_turn_trace", AsyncMock())
    monkeypatch.setattr(post, "emit_execution_control_notification", AsyncMock())
    await _create_admitted_user_turn(chat_store, turn_id="turn-1")
    context, _ = _plain_non_streamed_context_and_result()
    run = context.active_run = agent._session_run_coordinator.handle_user_turn(
        context.latest_payload, source_fact=context.latest_fact,
    )
    context.session_run_id = run.run_id
    return agent, context


async def _follow_up(store, *, text="New request", disposition="message"):
    await _create_admitted_user_turn(
        store, turn_id="next", command_id=102, message_text=text, run_disposition=disposition,
    )
    fact = _plain_non_streamed_context_and_result(turn_id="next")[0].latest_fact
    fact.payload.update(content=text, run_disposition=disposition)
    fact.runtime_command_id = 102
    return fact


async def _redrive(chat_store, turn_id):
    await chat_store.prepare_user_turn_delivery_attempt(
        turn_id=turn_id, expected_attempt_no=0, updated_at_ms=1710000001000,
    )
    assert await chat_store.mark_user_turn_delivery_queued(
        turn_id=turn_id, delivery_attempt_no=1, command_id=103, updated_at_ms=1710000001001,
    )
    assert await chat_store.mark_user_turn_delivery_admitted(
        turn_id=turn_id, delivery_attempt_no=1, command_id=103, updated_at_ms=1710000001002,
    )


def _assert_unchanged(agent):
    run = agent._session_run_coordinator.get_active_run("session-1")
    assert (run.status, run.pending_turns) == ("running", [])
    agent._run_cleanup.children.cancel_run_workers.assert_not_awaited()
    agent._run_cleanup.plans.cancel_run_plan.assert_not_awaited()


@pytest.mark.parametrize("entry", ["control", "result"])
@pytest.mark.parametrize("mismatch", ["revision", "run", "cancelled", "foreign"])
async def test_stale_run_cannot_cancel_a_new_owner(running, chat_store, mismatch, entry):
    agent, context = running
    turn = await chat_store.get_turn("turn-1")
    await chat_store.upsert_turn(replace(
        turn, run_id="other" if mismatch in {"run", "cancelled"} else context.session_run_id,
        run_revision=1 if mismatch == "revision" else 0,
        user_id="other" if mismatch == "foreign" else turn.user_id,
        status="cancelled" if mismatch == "cancelled" else turn.status,
    ))
    if entry == "result":
        await agent._postprocess_service._finalize_session_run(context, stopped=True)
        agent._postprocess_service.emit_execution_control_notification.assert_not_awaited()
    else:
        assert await agent.request_session_cancel(
            session_id="session-1", user_id="local_user", requested_by="user", anchor_turn_id="turn-1",
        ) is None
        _assert_unchanged(agent)
    assert (await chat_store.get_user_turn_delivery(turn_id="turn-1")).delivery_state == "admitted"
    agent._postprocess_service.emit_turn_trace.assert_not_awaited()


async def test_queued_cancellation_cannot_promote_the_active_roots_context(running, chat_store, monkeypatch):
    agent, context = running
    await _follow_up(chat_store)
    original = chat_store.cancel_user_turn_delivery_if_active
    observed = AsyncMock(wraps=original)
    monkeypatch.setattr(chat_store, "cancel_user_turn_delivery_if_active", observed)
    result = await agent.request_session_cancel(
        session_id="session-1", user_id="local_user", requested_by="user", anchor_turn_id="next",
    )
    assert result["run_id"] is None
    assert observed.await_args.kwargs["run_id"] is None
    trace = agent._postprocess_service.emit_turn_trace.await_args.kwargs
    assert trace["turn_id"] == "next" and trace["run_id"] is None
    assert context.latest_user_message not in str(trace)
    _assert_unchanged(agent)


@pytest.mark.parametrize(("text", "disposition"), [
    ("stop", "message"), ("Do something else", "replace"), ("不要查我的记录。", "message"),
])
@pytest.mark.parametrize("sender", ["wrong_user", "stale_attempt", "wrong_command"])
async def test_only_the_current_admitted_sender_may_steer(running, chat_store, text, disposition, sender):
    agent, _ = running
    fact = await _follow_up(chat_store, text=text, disposition=disposition)
    if sender == "wrong_user":
        fact.payload["user_id"] = "other"
    elif sender == "stale_attempt":
        fact.delivery_attempt_no = 1
    else:
        fact.runtime_command_id = 103
    assert not await agent.add_fact(fact)
    assert agent._fact_queue.empty()
    _assert_unchanged(agent)
    assert (await chat_store.get_user_turn_delivery(turn_id="turn-1")).delivery_state == "admitted"


@pytest.mark.parametrize(("text", "disposition"), [
    ("Do something else", "replace"), ("不要查我的记录。", "message"),
])
async def test_late_replacement_is_queued_as_an_independent_fact(running, chat_store, text, disposition):
    agent, _ = running
    turn = await chat_store.get_turn("turn-1")
    await chat_store.upsert_turn(replace(turn, status="completed", response_mode="none"))
    fact = await _follow_up(chat_store, text=text, disposition=disposition)
    assert await agent.add_fact(fact)
    _assert_unchanged(agent)
    assert agent._fact_queue.get_nowait() == fact
    assert (await chat_store.get_turn("turn-1")).status == "completed"


async def test_committed_cancellation_persists_identity_and_survives_trace_failure(running, chat_store):
    agent, context = running
    post = agent._postprocess_service
    post.emit_turn_trace.side_effect = RuntimeError("trace sink unavailable")
    fact = await _follow_up(chat_store, disposition="replace")
    assert await agent.add_fact(fact)
    old = await chat_store.get_turn("turn-1")
    assert (old.run_id, old.run_revision, old.status) == (context.session_run_id, 0, "cancelled")
    assert (await chat_store.get_user_turn_delivery(turn_id="turn-1")).delivery_state == "terminal"
    live = agent._session_run_coordinator.get_active_run("session-1")
    assert live.status == "cancelling"
    assert [item.turn_id for item in live.pending_turns] == ["next"]
    agent._run_cleanup.children.cancel_run_workers.assert_awaited_once()
    agent._run_cleanup.plans.cancel_run_plan.assert_awaited_once()


async def test_delayed_cancel_ack_does_not_signal_a_new_session_run(running, chat_store):
    agent, old = running
    coordinator = agent._session_run_coordinator

    async def rotate(**kwargs):
        assert coordinator.complete_run_with_pending_inputs(old.active_run) == (True, [])
        coordinator.handle_user_turn(replace(old.latest_payload, turn_id="new", content="A new request"))

    agent._postprocess_service.emit_turn_trace.side_effect = rotate
    result = await agent.request_session_cancel(
        session_id="session-1", user_id="local_user", requested_by="user", anchor_turn_id="turn-1",
    )
    active = coordinator.get_active_run("session-1")
    assert result["run_id"] == old.session_run_id
    assert active.root_turn_id == "new" and active.status == "running"
    assert agent._run_cleanup.children.cancel_run_workers.await_args.kwargs["run_id"] == old.session_run_id
    assert agent._run_cleanup.plans.cancel_run_plan.await_args.kwargs["run_id"] == old.session_run_id


@pytest.mark.parametrize("text", ["stop", "This belongs to the other session."])
async def test_foreign_input_cannot_consume_the_admission_slot(running, chat_store, text):
    agent, _ = running
    fact = await _follow_up(chat_store, text=text)
    fact.payload.update(user_id="different")
    admit = AsyncMock(return_value=True)
    result = await agent.add_fact_with_admission(fact, admit=admit)
    assert not result.queued
    admit.assert_not_awaited()
    _assert_unchanged(agent)


@pytest.mark.parametrize("issue", ["cancelled", "closed_root", "redriven", "foreign", "recreated", "none"])
async def test_pending_input_is_accepted_only_under_the_admitted_owner(running, chat_store, issue):
    agent, context = running
    fact = await _follow_up(chat_store, text="Please use English.")
    fact.payload["content"] = "This was changed in memory."
    assert await agent.add_fact(fact)
    coordinator = agent._session_run_coordinator
    queue = coordinator.create_run_input_queue(
        session_id="session-1", user_id="local_user", root=ChatInputAttempt("turn-1", 0, 101),
        run_id=context.session_run_id, revision=0, merge_inputs=agent._postprocess_service.merge_run_inputs,
    )
    if issue in {"cancelled", "closed_root"}:
        turn_id = "next" if issue == "cancelled" else "turn-1"
        assert await chat_store.cancel_user_turn_delivery_if_active(
            expected_attempt=ChatInputAttempt("turn-1", 0, 101) if issue == "closed_root" else None,
            turn_id=turn_id, expected_session_id="session-1", expected_user_id="local_user",
            run_id=context.session_run_id if issue == "closed_root" else None,
            run_revision=0, reason="user_cancel", updated_at_ms=1710000001000,
        )
    if issue == "redriven":
        await _redrive(chat_store, "next")
    if issue in {"foreign", "recreated"}:
        next_turn = await chat_store.get_turn("next")
        await chat_store.upsert_turn(
            replace(next_turn, user_id="other") if issue == "foreign" else replace(next_turn, run_id="another")
        )
    before = await chat_store.get_turn("next")
    record = await chat_store.get_user_turn_delivery(turn_id="next")
    if issue == "closed_root":
        with pytest.raises(CancellationRaised):
            await queue.drain()
        assert not queue.is_empty()
        assert await chat_store.get_turn("next") == before
        assert await chat_store.get_user_turn_delivery(turn_id="next") == record
        agent._postprocess_service.emit_turn_trace.assert_not_awaited()
        return
    inputs = await queue.drain()
    if issue != "none":
        assert inputs == []
        assert await chat_store.get_turn("next") == before
        assert await chat_store.get_user_turn_delivery(turn_id="next") == record
        agent._postprocess_service.emit_turn_trace.assert_not_awaited()
        return
    assert [item.content for item in inputs] == ["Please use English."]
    assert (await chat_store.get_turn("next")).status == "merged"
    assert (await chat_store.get_user_turn_delivery(turn_id="next")).delivery_state == "terminal"
    assert await queue.drain() == []


@pytest.mark.parametrize("entry", ["control", "result", "stop", "replace"])
async def test_obsolete_run_cannot_close_a_redriven_root(running, chat_store, entry):
    agent, context = running
    await _redrive(chat_store, "turn-1")
    before = await chat_store.get_turn("turn-1")
    delivery = await chat_store.get_user_turn_delivery(turn_id="turn-1")
    assert (delivery.delivery_attempt_no, delivery.current_command_id) == (1, 103)
    assert before.run_id is None
    if entry == "result":
        await agent._postprocess_service._finalize_session_run(context, stopped=True)
        agent._postprocess_service.emit_execution_control_notification.assert_not_awaited()
    elif entry == "control":
        assert await agent.request_session_cancel(
            session_id="session-1", user_id="local_user", requested_by="user", anchor_turn_id="turn-1",
        ) is None
    else:
        fact = await _follow_up(
            chat_store, text="stop" if entry == "stop" else "Do this instead",
            disposition="message" if entry == "stop" else "replace",
        )
        assert await agent.add_fact(fact)
        assert (await chat_store.get_user_turn_delivery(turn_id="next")).delivery_state == "admitted"
    assert await chat_store.get_turn("turn-1") == before
    assert await chat_store.get_user_turn_delivery(turn_id="turn-1") == delivery
    agent._postprocess_service.emit_turn_trace.assert_not_awaited()
    if entry != "result":
        _assert_unchanged(agent)


@pytest.mark.parametrize("moment", ["before_reply", "while_planning", "same_id_new_attempt"])
async def test_replaced_session_owner_rejects_late_reply_before_delivery(
    running, chat_store, monkeypatch, moment,
):
    agent, context = running
    sessions = agent._session_run_coordinator
    post = agent._postprocess_service
    emitter = AsyncMock()
    monkeypatch.setattr(post, "_get_event_emitter", lambda: emitter)
    _, result = _plain_non_streamed_context_and_result()
    before = await chat_store.get_turn("turn-1")

    def rotate():
        sessions._run_store.create_active_run(
            "session-1", root_turn_id="turn-1", root_attempt=ChatInputAttempt("turn-1", 1, 202),
            run_id=context.session_run_id if moment == "same_id_new_attempt" else "other",
        )

    async def plan(ctx):
        if moment == "while_planning":
            rotate()
        return None

    if moment != "while_planning":
        rotate()
    monkeypatch.setattr(post, "_delivery", reply_port(AsyncMock(), plan=plan))
    assert not (await post.handle(context, result)).emitted
    assert await chat_store.get_turn("turn-1") == before
    assert (await chat_store.get_user_turn_delivery(turn_id="turn-1")).delivery_state == "admitted"
    assert sessions.get_active_run("session-1").root_attempt == ChatInputAttempt("turn-1", 1, 202)
    emitter.emit_chat_response_event.assert_not_awaited()


@pytest.mark.parametrize("status", ["redriven", "terminal", "partial", "active"])
async def test_reconciliation_transfers_unconsumed_commands_only_when_the_root_has_ended(
    running, chat_store, monkeypatch, status,
):
    agent, context = running
    post = agent._postprocess_service
    release = AsyncMock()
    monkeypatch.setattr(post, "_release_pending_inputs", release)
    assert await agent.add_fact(await _follow_up(chat_store, text="Please use English."))
    if status == "redriven":
        await _redrive(chat_store, "turn-1")
    elif status == "terminal":
        assert await chat_store.cancel_user_turn_delivery_if_active(
            turn_id="turn-1", expected_attempt=context.active_run.root_attempt,
            expected_session_id="session-1", expected_user_id="local_user",
            run_id=context.session_run_id, run_revision=0, reason="user_cancel", updated_at_ms=1710000001000,
        )
    elif status == "partial":
        turn = await chat_store.get_turn("turn-1")
        await chat_store.upsert_turn(replace(turn, status="partial"))
    for _ in range(2):
        await agent._reconcile_finished_active_run("session-1")
    run = agent._session_run_coordinator.get_active_run("session-1")
    if status == "active":
        release.assert_not_awaited()
        assert run.run_id == context.session_run_id
        assert [item.turn_id for item in run.pending_turns] == ["next"]
    else:
        assert run is None
        release.assert_awaited_once()
        session, released = release.await_args.args
        assert session == "session-1"
        assert [item.attempt for item in released] == [ChatInputAttempt("next", 0, 102)]
        assert (await chat_store.get_user_turn_delivery(turn_id="turn-1")).delivery_state == (
            "admitted" if status == "redriven" else "terminal"
        )


@pytest.mark.parametrize("change", ["revision", "admission"])
async def test_obsolete_finalizer_cannot_disarm_the_next_command(running, change):
    agent, context = running
    _, result = _plain_non_streamed_context_and_result()
    sessions = agent._session_run_coordinator
    new = sessions._run_store.create_active_run(
        "session-1", root_turn_id="turn-1", run_id=context.session_run_id,
        revision=1 if change == "revision" else 0,
        root_attempt=ChatInputAttempt("turn-1", 1, 202) if change == "admission" else context.active_run.root_attempt,
    )
    control = null_run_control()
    sessions.register_active_run_control(new, control)
    await agent.finalize_result(context, result)
    assert sessions.get_active_run_control(new) is control
