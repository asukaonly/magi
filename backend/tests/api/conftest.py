"""Shared fixtures for API tests."""

from __future__ import annotations

import pytest_asyncio

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_api import MemoryApiStub


@pytest_asyncio.fixture
async def l2_store_for_tests(tmp_path):
    from magi.memory.l2.store import L2CognitionStore

    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()
    return store


@pytest_asyncio.fixture
async def unified_memory_for_tests(l2_store_for_tests):
    return MemoryApiStub(l2=l2_store_for_tests, memory_db_path=l2_store_for_tests.db_path)
