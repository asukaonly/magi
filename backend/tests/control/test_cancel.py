from __future__ import annotations

import asyncio

import pytest

from magi.control.cancel import (
    EventCancelToken,
    NullCancelToken,
)


@pytest.mark.asyncio
async def test_null_cancel_token_never_signals_its_waiter():
    token = NullCancelToken()
    waiter = asyncio.create_task(token.wait())
    try:
        await asyncio.sleep(0)
        assert await token.is_cancelled() is False
        assert token.reason is None
        assert not waiter.done()
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)


@pytest.mark.asyncio
async def test_event_cancel_token_wakes_waiter_once_and_keeps_original_reason():
    token = EventCancelToken()
    assert await token.is_cancelled() is False
    assert token.reason is None
    waiter = asyncio.create_task(token.wait())
    try:
        await asyncio.sleep(0)
        assert not waiter.done()
        token.cancel(reason="user_interrupt")
        token.cancel(reason="later_timeout")
        await asyncio.wait_for(waiter, timeout=1)
        assert await token.is_cancelled() is True
        assert token.reason == "user_interrupt"
        await asyncio.wait_for(token.wait(), timeout=1)
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
