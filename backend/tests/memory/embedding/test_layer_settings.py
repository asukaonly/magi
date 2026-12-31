"""Live memory settings must govern every layer on the same store."""

import pytest

from _shared.memory_stores import build_memory_store
from magi.config.memory_models import EmbeddingMode, MemorySettings
from magi.memory.embedding.embedding_service import MemoryEmbeddingService


@pytest.mark.parametrize("switch", ["off", "unavailable", "disabled_layer", "disabled_vectors"])
def test_live_embedding_policy_cannot_revert_to_enabled_at_startup(tmp_path, switch):
    settings = MemorySettings()
    settings.embedding.mode = EmbeddingMode.LOCAL
    offline = False

    def load() -> MemorySettings:
        if offline:
            raise OSError("Unavailable settings")
        return settings

    store = build_memory_store(
        persist_dir=str(tmp_path), embedding_service=MemoryEmbeddingService(None), memory_config_getter=load,
    )
    layers = (store.l1, store.l2_entity_catalog, store.l3, store.l4)
    assert all(layer._vectors_enabled() for layer in layers)
    if switch == "off":
        settings.embedding.mode = EmbeddingMode.OFF
    elif switch == "unavailable":
        offline = True
    else:
        for layer in (settings.l1, settings.l2, settings.l3, settings.l4):
            if switch == "disabled_layer":
                layer.enabled = False
            else:
                layer.vectors_enabled = False
    assert [layer._vectors_enabled() for layer in layers] == [False] * 4
    offline = False
    settings = MemorySettings()
    settings.embedding.mode = EmbeddingMode.REMOTE
    assert all(layer._vectors_enabled() for layer in layers)


@pytest.mark.asyncio
@pytest.mark.parametrize("layer", ["l3", "l4"])
async def test_reopening_derived_layer_reopens_index_and_starts_one_worker(tmp_path, layer):
    store = build_memory_store(persist_dir=str(tmp_path), embedding_service=MemoryEmbeddingService(None))
    current = getattr(store, layer)
    for _ in range(2):
        await current.initialize(start_workers=False)
        try:
            assert current._vector_index._initialized
            assert current._embedding_worker is None
            await current.initialize()
            worker = current._embedding_worker
            assert worker is not None
            await current.initialize()
            assert current._embedding_worker is worker
        finally:
            await current.shutdown()
        assert worker.done()
        assert not current._vector_index._initialized
