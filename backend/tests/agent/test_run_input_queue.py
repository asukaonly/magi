"""The safe boundary consumes only committed input attempts from its own live run."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim
from magi.agent.run_triggers import build_user_message_trigger

from magi.chat.task_agent.run_input_queue import RunInputQueue
from magi.chat.task_agent.run_store import SessionRunStore
from magi.control.run_control import CancellationRaised

pytestmark = pytest.mark.asyncio

ROOT = ChatInputAttempt("root", 0, 1)
INPUT = ChatInputAttempt("follow", 0, 2)
NEXT = ChatInputAttempt("later", 0, 3)
CLAIM = ChatRunClaim(ChatInputOwner("session", "owner", ROOT), "run", 1)


def _prepare():
    store = SessionRunStore()
    run = store.create_active_run(
        "session", run_id="run", revision=1, root_turn_id="root", root_attempt=ROOT,
        trigger=build_user_message_trigger(source="api", requester="owner", content="hi", turn_id="root"),
    )
    assert run.claim == CLAIM
    return store


def _reader(store, merge, *, claim=CLAIM):
    return RunInputQueue(run_store=store, claim=claim, merge_inputs=merge)


def _committed(attempt):
    return SimpleNamespace(turn=SimpleNamespace(turn_id=attempt.turn_id), content=f"Visible {attempt.turn_id}")


async def test_concurrent_drains_read_the_original_turn_once():
    store = _prepare()
    store.append_pending_turn("session", INPUT)
    merge = AsyncMock(return_value=(_committed(INPUT),))
    queue = _reader(store, merge)
    assert not queue.is_empty()
    first, second = await asyncio.gather(queue.drain(), queue.drain())
    assert queue.is_empty() and not second
    merge.assert_awaited_once_with(
        claim=CLAIM, inputs=(INPUT,),
    )
    assert [item.content for item in first] == ["Visible follow"]
    assert first[0].metadata == {"turn_id": "follow", "run_id": "run", "revision": 1}
    assert not hasattr(queue, "push")


@pytest.mark.parametrize("mismatch", [
    replace(CLAIM, run_id="old"), replace(CLAIM, revision=0),
    replace(CLAIM, owner=replace(CLAIM.owner, attempt=NEXT)),
    replace(CLAIM, owner=replace(CLAIM.owner, user_id="other")),
])
async def test_stale_queue_does_not_consume_current_revision_input(mismatch):
    store = _prepare()
    store.append_pending_turn("session", INPUT)
    before = store.get_active_run("session")
    merge = AsyncMock(return_value=(_committed(INPUT),))
    queue = _reader(store, merge, claim=mismatch)
    with pytest.raises(CancellationRaised):
        queue.is_empty()
    with pytest.raises(CancellationRaised):
        await queue.drain()
    assert store.get_active_run("session") == before
    merge.assert_not_awaited()
    assert [m.content for m in await _reader(store, merge).drain()] == ["Visible follow"]


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_failed_or_cancelled_commit_preserves_order_during_new_arrivals(failure):
    store = _prepare()
    store.append_pending_turn("session", INPUT)

    async def fail(**kwargs):
        store.append_pending_turn("session", NEXT)
        raise failure()

    with pytest.raises(failure):
        await _reader(store, fail).drain()
    assert [p.attempt for p in store.get_active_run("session").pending_turns] == [INPUT, NEXT]


async def test_rotation_while_storage_is_busy_cannot_edit_or_inject_into_the_next_run():
    store = _prepare()
    store.append_pending_turn("session", INPUT)

    async def rotate(**kwargs):
        store.create_active_run("session", run_id="another", revision=1, root_turn_id="new")
        store.append_pending_turn("session", NEXT)
        return (_committed(INPUT),)

    with pytest.raises(CancellationRaised):
        await _reader(store, rotate).drain()
    assert [p.attempt for p in store.get_active_run("session").pending_turns] == [NEXT]


async def test_acknowledgement_preserves_later_attempts_and_replacements():
    store = _prepare()
    store.append_pending_turn("session", INPUT)
    store.append_pending_turn("session", NEXT, disposition="replace")
    newer = ChatInputAttempt("follow", 1, 4)

    async def retry(**kwargs):
        assert kwargs["inputs"] == (INPUT,)
        store.append_pending_turn("session", newer)
        return ()

    assert not await _reader(store, retry).drain()
    merge = AsyncMock(return_value=(_committed(newer),))
    queue = _reader(store, merge)
    assert [msg.content for msg in await queue.drain()] == ["Visible follow"]
    assert not await queue.drain()
    merge.assert_awaited_once()
    assert merge.await_args.kwargs["inputs"] == (newer,)
    assert [p.attempt for p in store.get_active_run("session").pending_turns] == [NEXT]


@pytest.mark.parametrize("rotate", [False, True])
async def test_no_live_root_authority_must_stop_the_decision(rotate):
    store = _prepare()
    store.append_pending_turn("session", INPUT)
    newer = ChatInputAttempt("root", 1, 4)

    async def merge(**kwargs):
        if rotate:
            store.create_active_run(
                "session", run_id="run", revision=1, root_turn_id="root", root_attempt=newer,
                trigger=build_user_message_trigger(source="api", requester="owner", content="hi", turn_id="root"),
            )
            store.append_pending_turn("session", INPUT)
            return (_committed(INPUT),)
        return None

    with pytest.raises(CancellationRaised):
        await _reader(store, merge).drain()
    assert [p.attempt for p in store.get_active_run("session").pending_turns] == [INPUT]


async def test_concurrent_producers_preserve_per_sender_order_across_drains():
    store = _prepare()
    admitted = []

    async def producer(start):
        for i in range(start, start + 5):
            attempt = ChatInputAttempt(str(i), 0, i)
            store.append_pending_turn("session", attempt)
            admitted.append(attempt)
            await asyncio.sleep(0)

    async def merge(**kwargs):
        await asyncio.sleep(0)
        return tuple(_committed(attempt) for attempt in kwargs["inputs"])

    reader = _reader(store, merge)
    assert reader.is_empty()
    tasks = [asyncio.create_task(producer(i)) for i in (10, 20)]
    await asyncio.sleep(0)
    first = await reader.drain()
    await asyncio.gather(*tasks)
    later = await reader.drain()
    assert first and later and reader.is_empty()
    assert [item.metadata["turn_id"] for item in first + later] == [item.turn_id for item in admitted]
    assert len(admitted) == 10 and await reader.drain() == []
