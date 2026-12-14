import os
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from magi.memory.embedding import local_embedding_identity as identity, vector_admin


@pytest.mark.parametrize("folder", ["", "onnx"])
def test_selected_external_weights_invalidate_only_their_own_index(tmp_path, folder):
    assets = tmp_path / folder
    assets.mkdir(exist_ok=True)
    (assets / "model.onnx").write_bytes(b"unchanged graph")
    local = SimpleNamespace(model_source="external", model_dir_path=str(tmp_path))
    graph = identity.compute_local_embedding_model_fingerprint(local)
    assert graph is not None
    weights = assets / "model.onnx_data"
    weights.write_bytes(b"weights A")
    first = identity.compute_local_embedding_model_fingerprint(local)
    assert first is not None and first.identity_key != graph.identity_key
    (assets / "model_int8.onnx_data").write_bytes(b"unselected")
    assert identity.compute_local_embedding_model_fingerprint(local) == first
    stat = weights.stat()
    replacement = assets / "replacement"
    replacement.write_bytes(b"weights B")
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    replacement.replace(weights)
    second = identity.compute_local_embedding_model_fingerprint(local)
    assert second is not None and second.identity_key not in {first.identity_key, graph.identity_key}
    weights.unlink()
    assert identity.compute_local_embedding_model_fingerprint(local) == graph


def test_model_digest_and_layer_identity_reuse(tmp_path):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"original")
    local = SimpleNamespace(model_source="external", model_dir_path=str(tmp_path))
    with patch.object(identity.hashlib, "sha256", wraps=identity.hashlib.sha256) as hash_file:
        first = identity.compute_local_embedding_model_fingerprint(local)
        assert identity.compute_local_embedding_model_fingerprint(local) == first
        assert hash_file.call_count == 1
        model.write_bytes(b"replacement")
        assert identity.compute_local_embedding_model_fingerprint(local) != first
        assert hash_file.call_count == 2

    memory = SimpleNamespace(embedding=SimpleNamespace(mode="local", local=local))
    for layer in ("l1", "l2", "l3", "l4"):
        setattr(memory, layer, SimpleNamespace(enabled=True, vectors_enabled=True))
    with patch.object(vector_admin, "compute_local_embedding_model_fingerprint", return_value=first) as fingerprint:
        identities = vector_admin.build_layer_vector_identities(SimpleNamespace(memory=memory))
        assert len(identities) == 5 and all(identities.values())
        fingerprint.assert_called_once_with(local)


@pytest.mark.asyncio
async def test_counts_for_missing_empty_and_partial_databases(tmp_path, monkeypatch):
    paths = SimpleNamespace(l1_memory_db_path=tmp_path / "l1", memory_db_path=tmp_path / "shared")
    monkeypatch.setattr(vector_admin, "get_runtime_paths", lambda: paths)
    empty = dict.fromkeys(vector_admin.VECTOR_LAYERS, 0)
    assert await vector_admin.collect_vector_ready_counts() == empty
    paths.memory_db_path.touch()
    assert await vector_admin.collect_vector_ready_counts() == empty
    with sqlite3.connect(paths.l1_memory_db_path) as db:
        db.execute("CREATE TABLE fact_events (event_id TEXT, deleted_at INTEGER)")
        db.execute("CREATE TABLE l1_event_embedding_state (event_id TEXT, embedding_status INTEGER)")
        db.executemany("INSERT INTO fact_events VALUES (?, ?)", [("a", None), ("b", 5), ("c", None)])
        db.executemany("INSERT INTO l1_event_embedding_state VALUES (?, ?)", [("a", 3), ("b", 3), ("c", 1)])
    with sqlite3.connect(paths.memory_db_path) as db:
        db.execute("CREATE TABLE summaries (embedding_status TEXT)")
        db.executemany("INSERT INTO summaries VALUES (?)", [("ready",), ("pending",)])
    assert await vector_admin.collect_vector_ready_counts() == {**empty, "l1": 1, "l3": 1}
    assert await vector_admin.collect_vector_rebuild_source_counts() == {**empty, "l1": 2, "l3": 2}


@pytest.mark.asyncio
async def test_active_profile_hashes_off_loop_and_observes_model_replacement(tmp_path, monkeypatch):
    from magi.config.models import EmbeddingMode, LocalEmbeddingSettings
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    owner = threading.get_ident()
    local = LocalEmbeddingSettings(model_source="external", model_dir_path=str(tmp_path))
    settings = SimpleNamespace(mode=EmbeddingMode.LOCAL, local=local)
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(embedding=settings)))
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    model = tmp_path / "model.onnx"
    model.write_bytes(b"original")
    original_time = model.stat()
    (tmp_path / "config.json").write_text('{"hidden_size": 2}')
    service = MemoryEmbeddingService(None)
    actual_fingerprint = identity.compute_local_embedding_model_fingerprint
    hashed = []

    def fingerprint(config):
        assert threading.get_ident() != owner
        result = actual_fingerprint(config)
        hashed.append(result.identity_key)
        return result

    monkeypatch.setattr(identity, "compute_local_embedding_model_fingerprint", fingerprint)
    actual_manager = service._get_local_manager

    def get_manager():
        assert threading.get_ident() == owner
        return actual_manager()

    monkeypatch.setattr(service, "_get_local_manager", get_manager)
    first = await service.get_active_profile(text_builder_version="test_v1")
    loaded = get_manager()
    loaded._model_identity = hashed[-1]
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"modified")
    os.utime(replacement, ns=(original_time.st_atime_ns, original_time.st_mtime_ns))
    replacement.replace(model)
    second = await service.get_active_profile(text_builder_version="test_v1")
    assert first.profile_id != second.profile_id and len(set(hashed)) == 2
    assert get_manager() is not loaded

    def get_adapter():
        assert threading.get_ident() == owner
        return SimpleNamespace(supports_embeddings=True, model_name="remote", embedding_dimension=2)

    settings.mode = EmbeddingMode.REMOTE
    monkeypatch.setattr(service, "_get_adapter", get_adapter)
    assert (await service.get_active_profile(text_builder_version="test_v1")).model_name == "remote"


@pytest.mark.asyncio
@pytest.mark.parametrize("switch_mode", [False, True])
async def test_pending_local_profile_lookup_resolves_the_current_identity(tmp_path, monkeypatch, switch_mode):
    import asyncio

    from magi.config.models import EmbeddingMode, LocalEmbeddingSettings
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    model = tmp_path / "model.onnx"
    model.write_bytes(b"original")
    local = LocalEmbeddingSettings(model_source="external", model_dir_path=str(tmp_path))
    settings = SimpleNamespace(mode=EmbeddingMode.LOCAL, local=local)
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: SimpleNamespace(
        agent=SimpleNamespace(memory=SimpleNamespace(embedding=settings)),
    ))
    service = MemoryEmbeddingService(None)
    manager = service._get_local_manager()
    actual_fingerprint = identity.compute_local_embedding_model_fingerprint
    manager._model_identity = actual_fingerprint(local).identity_key
    model.write_bytes(b"replacement")
    started = [asyncio.Event(), asyncio.Event()]
    release = [threading.Event(), threading.Event()]
    loop = asyncio.get_running_loop()
    lock = threading.Lock()
    calls = 0

    def controlled_fingerprint(config):
        nonlocal calls
        with lock:
            position = calls
            calls += 1
        if position < 2:
            loop.call_soon_threadsafe(started[position].set)
            assert release[position].wait(5)
        return actual_fingerprint(config)

    monkeypatch.setattr(identity, "compute_local_embedding_model_fingerprint", controlled_fingerprint)
    monkeypatch.setattr(service, "_get_adapter", lambda: SimpleNamespace(
        supports_embeddings=True, model_name="remote", embedding_dimension=2,
    ))
    first = asyncio.create_task(service.get_active_profile(text_builder_version="v1"))
    second = None
    try:
        await asyncio.wait_for(started[0].wait(), 2)
        second = asyncio.create_task(service.get_active_profile(text_builder_version="v1"))
        await asyncio.wait_for(started[1].wait(), 2)
        if switch_mode:
            settings.mode = EmbeddingMode.REMOTE
        release[0].set()
        first_profile = await asyncio.wait_for(first, 2)
        release[1].set()
        second_profile = await asyncio.wait_for(second, 2)
        assert first_profile is not None and second_profile is not None
        assert second_profile.profile_id == first_profile.profile_id
        assert first_profile.model_name == ("remote" if switch_mode else tmp_path.name)
        if not switch_mode:
            assert service._get_local_manager() is not manager
    finally:
        for gate in release:
            gate.set()
        await asyncio.gather(first, *([second] if second else []), return_exceptions=True)
