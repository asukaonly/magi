from __future__ import annotations

import pytest

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.chat.task_agent.fact_classifier import classify_chat_batch
from magi.chat.task_agent.session_run_coordinator import SessionRunCoordinator
from magi.control.run_control import DetachSignal, null_run_control
from magi.events.events import EventTypes


def _user_fact(
    content: str,
    *,
    turn_id: str,
    run_disposition: str = "message",
) -> FactRecord:
    return FactRecord(
        agent_id="chat:u-chat",
        event_type=EventTypes.USER_MESSAGE,
        payload={
            "user_id": "u-chat",
            "session_id": "s-chat",
            "content": content,
            "turn_id": turn_id,
            "run_disposition": run_disposition,
        },
        agent_type="chat",
        agent_instance_id="u-chat",
        correlation_id=f"corr-{turn_id}",
    )


def _route_user(
    coordinator: SessionRunCoordinator,
    content: str,
    *,
    turn_id: str,
    run_disposition: str = "message",
):
    fact = _user_fact(
        content,
        turn_id=turn_id,
        run_disposition=run_disposition,
    )
    classified = classify_chat_batch(
        agent_id="u-chat",
        batch_facts=[fact],
    )
    return coordinator.route(classified)


def test_first_turn_creates_root_run_without_auxiliary_router() -> None:
    coordinator = SessionRunCoordinator()

    routed = _route_user(
        coordinator,
        "Help me inspect the login flow.",
        turn_id="turn-1",
    )

    assert routed is not None
    assert routed.revision == 0
    assert routed.root_turn_id == "turn-1"
    assert routed.root_user_message == "Help me inspect the login flow."


@pytest.mark.asyncio
@pytest.mark.parametrize("fixed_root", [False, True])
async def test_fixed_reasoning_is_never_shared_with_an_interjection(fixed_root):
    from magi.chat.task_agent.session_control import ChatSessionControlMixin
    from magi.core.reasoning import FixedReasoning

    fixed = FixedReasoning.model_validate({"model_key": "a" * 64, "effort": "xhigh"})
    control = ChatSessionControlMixin()
    coordinator = control._session_run_coordinator = SessionRunCoordinator()
    fact = _user_fact("Inspect the login flow.", turn_id="turn-1")
    if fixed_root:
        fact.payload["fixed_reasoning"] = fixed.model_dump(mode="json")
    active = coordinator.route(classify_chat_batch(agent_id="u-chat", batch_facts=[fact]))
    assert bool(active.trigger.payload.get("isolated_reasoning")) is fixed_root
    payload = UserMessagePayload(
        session_id="s-chat", user_id="u-chat", turn_id="turn-2", content="Review the second screen.",
        fixed_reasoning=None if fixed_root else fixed,
    )
    assert not await control._admit_run_input(payload, active, ChatInputAttempt("turn-2", 0, 108))
    assert not active.pending_turns


def test_active_run_message_is_queued_with_one_uniform_disposition() -> None:
    coordinator = SessionRunCoordinator()
    _route_user(coordinator, "Inspect the login flow.", turn_id="turn-1")

    payload = UserMessagePayload(
        session_id="s-chat", user_id="u-chat", turn_id="turn-2", content="Also use the staging endpoint.",
    )
    attempt = ChatInputAttempt("turn-2", 0, 108)
    coordinator.queue_admitted_message(payload, attempt)
    coordinator.queue_admitted_message(payload, attempt)
    run = coordinator.get_active_run("s-chat")
    assert [(item.attempt, item.disposition) for item in run.pending_turns] == [(attempt, "message")]


def test_second_turn_starts_new_root_after_completion() -> None:
    coordinator = SessionRunCoordinator()
    first = _route_user(coordinator, "Inspect login.", turn_id="turn-1")
    assert first is not None
    assert coordinator.complete_run_with_pending_inputs(first) == (True, [])

    second = _route_user(coordinator, "Inspect checkout.", turn_id="turn-2")

    assert second is not None
    assert second.root_turn_id == "turn-2"
    assert second.pending_turns == []


def test_replacement_cannot_bypass_the_durable_admission_boundary() -> None:
    coordinator = SessionRunCoordinator()
    first = _route_user(coordinator, "Inspect login.", turn_id="turn-1")
    assert first is not None
    with pytest.raises(ValueError, match="durable cancellation"):
        _route_user(coordinator, "Work on checkout instead.", turn_id="turn-2", run_disposition="replace")
    active = coordinator.get_active_run("s-chat")
    assert active.status == "running" and not active.pending_turns


@pytest.mark.asyncio
async def test_cancel_completion_returns_each_unconsumed_input_once() -> None:
    coordinator = SessionRunCoordinator()
    root = _route_user(coordinator, "Finish the root task.", turn_id="turn-1")
    assert root is not None
    coordinator.queue_admitted_message(
        UserMessagePayload(user_id="u-chat", session_id="s-chat", content="Handle this too.", turn_id="turn-2"),
        ChatInputAttempt("turn-2", 0, 108),
    )
    control = null_run_control()
    coordinator.register_active_run_control(root, control)
    cancelling = coordinator.request_cancel(root, requested_by="user")
    assert cancelling is not None

    first_completed, first_inputs = coordinator.complete_run_with_pending_inputs(cancelling)
    second_completed, second_inputs = coordinator.complete_run_with_pending_inputs(cancelling)

    assert first_completed is True
    assert [item.turn_id for item in first_inputs] == ["turn-2"]
    assert second_completed is False
    assert second_inputs == []
    assert await control.cancel_token.is_cancelled()


def test_request_detach_flags_bound_signal() -> None:
    coordinator = SessionRunCoordinator()
    root = _route_user(coordinator, "Inspect login.", turn_id="turn-1")
    assert root is not None
    signal = DetachSignal()
    control = null_run_control()
    control.detach_signal = signal
    coordinator.register_active_run_control(root, control)
    for user, anchor in [("other", "turn-1"), ("u-chat", "stale"), ("u-chat", "")]:
        assert coordinator.request_detach(
            "s-chat", user_id=user, anchor_turn_id=anchor, requested_by="user",
        ) is None
    assert not signal.is_requested()

    detached = coordinator.request_detach(
        session_id="s-chat",
        user_id="u-chat", anchor_turn_id="turn-1",
        requested_by="user",
        reason="user_detach",
        note="continue in background",
    )

    assert detached is not None
    assert signal.is_requested() is True
    assert signal.payload is not None
    assert signal.payload.note == "continue in background"


def test_execution_source_requires_one_distinct_user_command():
    commands = [_user_fact("first", turn_id="t1"), _user_fact("later", turn_id="t2")]
    with pytest.raises(ValueError, match="multiple user"):
        classify_chat_batch(agent_id="u-chat", batch_facts=commands)
    with pytest.raises(ValueError, match="empty"):
        classify_chat_batch(agent_id="u-chat", batch_facts=[])
    command = classify_chat_batch(agent_id="u-chat", batch_facts=commands[:1])
    assert command.kind == IncomingFactKind.USER_MESSAGE
    assert command.source_fact is commands[0]


def test_correlation_id_cannot_supply_missing_user_turn_identity():
    with pytest.raises(ValueError, match="original user turn"):
        _route_user(SessionRunCoordinator(), "one request", turn_id="")
