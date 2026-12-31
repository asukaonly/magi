"""Embedding worker wiring preserves task ownership across initialization and shutdown."""

from __future__ import annotations

from _shared.memory_stores import build_memory_store

from pathlib import Path
from unittest.mock import MagicMock

import pytest


def _make_embedding_service() -> MagicMock:
    """Return a minimal mock embedding service."""
    svc = MagicMock()
    return svc


@pytest.mark.asyncio
async def test_edge_embedding_worker_started_on_initialize(tmp_path: Path) -> None:
    """After initialize(), _edge_embedding_worker exists and its task is live."""
    from magi.memory.unified_store import MemoryStoreTuning

    store = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"),
        l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False,
        enable_l3=False,
        enable_l4=False,
        embedding_service=_make_embedding_service(),
        tuning=MemoryStoreTuning(
            enable_l1_vectors=False,
            enable_l2_vectors=True,
            enable_l3_vectors=False,
            enable_l4_vectors=False,
            enable_l3_llm_summary=False,
            async_embeddings=False,
        ),
    )

    await store.initialize()
    try:
        assert hasattr(
            store, "_edge_embedding_worker"
        ), "UnifiedMemoryStore must expose _edge_embedding_worker after initialize()"
        worker = store._edge_embedding_worker
        assert worker is not None
        assert worker._task is not None, "worker task must be running after initialize()"
        assert not worker._task.done(), "worker task must not have already finished"
        running_task = worker._task
    finally:
        await store.shutdown()
    assert running_task.done()
    assert worker._task is None


@pytest.mark.asyncio
async def test_edge_embedding_worker_not_started_without_embedding_service(tmp_path: Path) -> None:
    """When embedding_service is None, _edge_embedding_worker is created but never started."""
    from magi.memory.unified_store import MemoryStoreTuning

    store = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"),
        l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False,
        enable_l3=False,
        enable_l4=False,
        embedding_service=None,
        tuning=MemoryStoreTuning(
            enable_l1_vectors=False,
            enable_l2_vectors=True,
            enable_l3_vectors=False,
            enable_l4_vectors=False,
            enable_l3_llm_summary=False,
            async_embeddings=False,
        ),
    )

    await store.initialize()
    try:
        # Worker attribute exists but task must not be running
        assert hasattr(store, "_edge_embedding_worker")
        worker = store._edge_embedding_worker
        assert worker is not None
        assert worker._task is None, "worker must not be started when embedding_service is None"
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "interval,expected", [(None, 30.0), (42.0, 42.0)], ids=["default", "override"]
)
async def test_edge_embedding_worker_uses_config_interval(
    tmp_path: Path, interval, expected
) -> None:
    """Worker construction must use the validated startup settings."""
    from magi.bootstrap.context import RuntimeBootstrapContext
    from magi.config.memory_models import MemorySettings
    from magi.memory.lifecycle import MemoryStoreModule

    config = MemorySettings()
    if interval is not None:
        config.l2.edge_embedding_drain_interval_seconds = interval
    module = MemoryStoreModule(RuntimeBootstrapContext(), enable_embedding=False)
    store = build_memory_store(
        memory_db_path=str(tmp_path / "memory.db"),
        l1_db_path=str(tmp_path / "l1.db"),
        enable_l0=False,
        enable_l3=False,
        enable_l4=False,
        tuning=module._build_store_tuning(config),
    )

    await store.initialize()
    try:
        worker = store._edge_embedding_worker
        assert worker._idle_interval == expected
    finally:
        await store.shutdown()
