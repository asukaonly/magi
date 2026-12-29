from __future__ import annotations

import asyncio
import contextlib

import pytest

from magi.control.ask_service import ControlAskService
from magi.core.tool_capabilities import ControlAskRequest
from magi.control.common import InteractionBroker
from magi.control.session_store import ControlSessionClearedError, ControlSessionStore
from magi.core.container import get_container
from magi.events.events import EventTypes


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list = []

    async def publish(self, event) -> bool:
        self.events.append(event)
        return True


@contextlib.contextmanager
def _override(**bindings):
    container = get_container()
    providers = {key: getattr(container, key) for key in bindings}
    for key, value in bindings.items():
        providers[key].override(value)
    try:
        yield
    finally:
        for key in bindings:
            providers[key].reset_override()


@pytest.mark.asyncio
async def test_control_ask_service_owns_answer_lifecycle() -> None:
    store = ControlSessionStore()
    broker = InteractionBroker()
    bus = _RecordingBus()
    service = ControlAskService(session_store=store, interaction_broker=broker)

    async def answer_later() -> None:
        for _ in range(50):
            ask = store.ask_state("sid-service")
            if ask is not None:
                await broker.resolve(
                    interaction_id=ask.request_id,
                    kind="ask",
                    response="yes",
                )
                return
            await asyncio.sleep(0.01)

    with _override(message_bus=bus):
        answerer = asyncio.create_task(answer_later())
        outcome = await service.ask(
            ControlAskRequest(
                session_id="sid-service",
                user_id="local_user",
                turn_id="turn-1",
                question="Proceed?",
                options=["yes", "no"],
                allow_free_text=True,
                timeout_seconds=5,
            )
        )
        await answerer

    assert outcome.answered is True
    assert outcome.answer == "yes"
    assert store.ask_state("sid-service").resolution == "user"
    assert [event.type for event in bus.events] == [
        EventTypes.CONTROL_ASK_REQUESTED,
        EventTypes.CONTROL_ASK_ANSWERED,
    ]


@pytest.mark.asyncio
async def test_choice_only_ask_requires_an_available_option() -> None:
    service = ControlAskService(
        session_store=ControlSessionStore(),
        interaction_broker=InteractionBroker(),
    )

    with pytest.raises(
        ValueError,
        match="choice-only question requires at least one",
    ):
        await service.ask(
            ControlAskRequest(
                session_id="sid-service",
                user_id="local_user",
                turn_id="turn-1",
                question="Proceed?",
                options=[],
                allow_free_text=False,
                timeout_seconds=5,
            )
        )

@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["allow", "stop", "cleared"])
async def test_background_answer_must_survive_readmission_before_delivery(decision: str) -> None:
    store = ControlSessionStore()
    broker = InteractionBroker()
    service = ControlAskService(session_store=store, interaction_broker=broker)
    parked: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    queueing = asyncio.Event()
    grant = asyncio.Event()
    resumed = []

    class Background:
        async def suspend_waiting_user(self, task_id, *, request_id, reason):
            assert task_id == "task"
            parked.set_result(request_id)
            return True

        async def resume_from_wait(self, task_id, *, request_id):
            assert task_id == "task"
            assert request_id == parked.result()
            queueing.set()
            await grant.wait()
            return decision != "stop"

    async def notify(*, request, request_id):
        resumed.append(request_id)

    service._publish_background_resumed = notify
    request = ControlAskRequest(
        session_id="session", user_id="owner", turn_id="turn", question="Continue?",
        options=[], allow_free_text=True, timeout_seconds=0.5,
        background_task_id="task", background=True, background_port=Background(),
    )
    with _override(message_bus=_RecordingBus()):
        running = asyncio.create_task(service.ask(request))
        request_id = await asyncio.wait_for(parked, timeout=3)
        await broker.resolve(interaction_id=request_id, kind="ask", response="yes")
        await asyncio.wait_for(queueing.wait(), timeout=3)
        assert not resumed
        if decision == "allow":
            done, _ = await asyncio.wait({running}, timeout=0.6)
            assert not done
        if decision == "cleared":
            async with store.user_content_clear_boundary():
                pass
        grant.set()
        if decision == "allow":
            assert (await running).answer == "yes"
            assert resumed == [request_id]
        else:
            with pytest.raises(asyncio.CancelledError if decision == "stop" else ControlSessionClearedError):
                await running
            assert not resumed


@pytest.mark.asyncio
async def test_answer_losing_durable_arbitration_is_not_returned(monkeypatch) -> None:
    store = ControlSessionStore()
    broker = InteractionBroker()
    service = ControlAskService(session_store=store, interaction_broker=broker)

    async def superseded(*args, **kwargs):
        return None

    async def answer(*, ask, **kwargs):
        await broker.resolve(interaction_id=ask.request_id, kind="ask", response="yes")

    monkeypatch.setattr(store, "close_ask", superseded)
    monkeypatch.setattr(service, "_publish_opened", answer)
    request = ControlAskRequest(
        session_id="session", user_id="owner", turn_id="turn", question="Continue?",
        options=[], allow_free_text=True, timeout_seconds=3,
    )
    outcome = await service.ask(request)
    assert not outcome.answered and outcome.answer is None and outcome.resolution == "cancelled"
