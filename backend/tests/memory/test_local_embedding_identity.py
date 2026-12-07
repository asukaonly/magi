import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from magi.memory.embedding import local_embedding_identity as identity, vector_admin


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
