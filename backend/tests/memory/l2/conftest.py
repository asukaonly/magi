"""Shared fixtures for L2 memory tests."""

from __future__ import annotations

from _shared.user_projections import build_user_projection_repositories

import pytest_asyncio

from _shared.memory_schema import apply_memory_shared_schema
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.user_profile.correction_derivation import (
    build_user_profile_correction_derivation_handlers,
)


@pytest_asyncio.fixture
async def identity_catalog(tmp_path):
    """Identity changes can open the vector index even when embedding is disabled."""
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    try:
        yield catalog
    finally:
        await catalog.close()


@pytest_asyncio.fixture
async def l2_store_with_schema(tmp_path):
    """An L2CognitionStore backed by a tmp_path DB with all memory_shared schema applied.

    Use this fixture for any test that needs L2CognitionStore.initialize() to succeed.
    """
    from magi.memory.l2.store import L2CognitionStore

    db_path = str(tmp_path / "l2.db")
    await apply_memory_shared_schema(db_path)
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()
    for job_kind, handler in build_user_profile_correction_derivation_handlers(
        repositories=build_user_projection_repositories(db_path),
        dependencies=store.derivation_dependencies,
        l2_store=store,
    ).items():
        store.register_memory_correction_job_handler(job_kind, handler)
    return store
