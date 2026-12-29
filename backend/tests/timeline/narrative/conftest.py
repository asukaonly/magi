"""Isolated L1 provider and migrated memory database for diary tests."""

import pytest_asyncio

from _shared.timeline import build_timeline_service
from memory.test_durable_forgetting import _build_memory


@pytest_asyncio.fixture
async def store(tmp_path):
    memory = _build_memory(tmp_path)
    timeline = build_timeline_service(memory)
    await memory.initialize(start_workers=False)
    try:
        yield memory, timeline
    finally:
        await memory.shutdown()
