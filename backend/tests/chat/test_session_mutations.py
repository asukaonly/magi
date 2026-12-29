"""Tests for process-local chat mutation serialization."""

import asyncio

import pytest

from magi.chat import session_mutations
from magi.chat.session_mutations import chat_session_mutation, chat_turn_mutation


@pytest.mark.parametrize(("mutation", "locks"), [
    (chat_session_mutation, session_mutations._SESSION_LOCKS),
    (chat_turn_mutation, session_mutations._TURN_LOCKS),
])
async def test_cancelled_waiter_releases_only_its_registration(mutation, locks):
    key = "cancelled-waiter"
    entered = []

    async def enter_once():
        async with mutation(key):
            entered.append(key)

    async with mutation(key):
        first = asyncio.create_task(enter_once())
        second = asyncio.create_task(enter_once())
        await asyncio.sleep(0)
        assert locks[key].users == 3
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert locks[key].users == 2
        assert not entered
    await second
    assert entered == [key]
    assert key not in locks
    await enter_once()
    assert key not in locks


async def test_turn_and_session_lock_namespaces_are_independent():
    async with chat_session_mutation("same"), chat_turn_mutation("same"):
        assert session_mutations._SESSION_LOCKS["same"] is not session_mutations._TURN_LOCKS["same"]
