"""In-process operations share the earliest active deadline."""

import asyncio

import pytest

from magi_plugin_sdk.deadline import Deadline, current_deadline, remaining_seconds


@pytest.mark.asyncio
async def test_prepared_child_cannot_extend_a_live_deadline():
    prepared = Deadline.after(120, source="tool")
    parent = Deadline.after(30, source="host")

    async def observe():
        assert current_deadline() is parent
        assert 0 < remaining_seconds(60) <= 30
        return remaining_seconds(2)

    async def dispatch():
        assert await prepared.run(observe) == 2
        assert current_deadline() is parent

    await parent.run(dispatch)
    assert current_deadline() is None
    assert remaining_seconds() is None


@pytest.mark.asyncio
async def test_shorter_deadline_stops_before_dispatch_and_restores_parent():
    parent = Deadline.after(30, source="host")

    async def dispatch():
        expired = Deadline("tool", 0)
        with pytest.raises(asyncio.TimeoutError, match="tool"):
            await expired.run(lambda: asyncio.sleep(0))
        assert current_deadline() is parent

    await parent.run(dispatch)
    assert current_deadline() is None
