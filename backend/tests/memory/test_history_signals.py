"""History similarities must not query a remote recipient or infer membership from time."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.history_signals import Similarities, linked_pairs, related_pairs
from magi.memory.l1.embeddings.search import L1EventEmbeddingSearchMixin
from magi.memory.personal_history import PersonalHistory
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.asyncio
async def test_only_local_profile_and_authorized_chunks(monkeypatch):
    service = MemoryEmbeddingService(None)
    remote = AsyncMock()
    monkeypatch.setattr(service, "_embed_text_remote", remote)
    monkeypatch.setattr(service, "_is_local_mode", lambda: False)
    assert await service.embed_local_query("my note") is None
    remote.assert_not_awaited()
    profile = SimpleNamespace(profile_id="p", identity_kind="local", dimension=2)
    index = SimpleNamespace(local_vector_reads=False, get_vectors=AsyncMock(return_value={
        "x:0": [0, 1], "x:1": [1, 0], "y:0": [1, 0],
    }))
    host = SimpleNamespace(
        _embedding_service=service, _vector_index=index, _vectors_enabled=lambda: True,
        event_repository=SimpleNamespace(visible_embedding_chunk_ids=AsyncMock(return_value={"x:0", "x:1"})),
        _chunk_id_for_event=lambda key, n: f"{key}:{n}",
    )
    monkeypatch.setattr(service, "get_active_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(service, "embed_local_query", AsyncMock(return_value=EmbeddingResult("model", 2, [1, 0])))
    monkeypatch.setattr(service, "result_for_index", lambda *args, **kwargs: SimpleNamespace(index_identity="p"))
    rows = [{"event_id": "x", "embedding_chunk_count": 2}, {"event_id": "y", "embedding_chunk_count": 1}]
    read = L1EventEmbeddingSearchMixin.history_vectors
    assert await read(host, rows, query="test") == ({}, None)
    service.embed_local_query.assert_not_awaited()
    index.local_vector_reads = True
    data, encoded = await read(host, rows, query="test")
    assert Similarities.build(data).scores(query=encoded) == {"x": 1.0}
    index.get_vectors.assert_awaited_once_with(entity_ids=["x:0", "x:1"], model_key="p", dimension=2)
    profile.identity_kind = "remote"
    assert await read(host, rows, query="test") == ({}, None)
    service.embed_local_query.assert_awaited_once()


@pytest.mark.asyncio
async def test_pairs_require_actual_evidence_and_device_access(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
        for key, text in (("1", "Japanese Grammar Guide"), ("2", "Learn Japanese Grammar"),
                          ("3", "Breakfast"), ("4", "Japanese Grammar Examples")):
            await memory.l1.store(replace(
                _event(key, content=text), metadata_json={"local_only": key == "4"},
            ))
        rows = await history.originals(["1", "2", "3", "4"])
        paired = PersonalHistory(memory, user_id="u1", client_id="paired")
        monkeypatch.setattr(memory.l1, "history_vectors", AsyncMock(return_value=(
            {"1": [[0, 1]], "2": [[0, 1]], "3": [[1, 0]]}, None,
        )))
        result = await related_pairs(paired, rows)
        assert len(result) == 1 and result[0][:2] == ("1", "2")
        assert set(result[0][2]) == {"semantic", "terms", "nearby"}
        assert {item["event_id"] for item in memory.l1.history_vectors.await_args.args[0]} == {"1", "2", "3"}
        assert not await related_pairs(paired, [dict(item, correction_status="unknown") for item in rows])
    finally:
        await memory.shutdown()


def test_unrelated_tracks_and_browser_suffix_do_not_create_topics():
    def row(key, title, source):
        return dict(event_id=key, content=title, source=source, timestamp=1, correction_status="uncorrected")
    rows = [row("1", "sandwich - Google Search", "chrome_history"),
            row("2", "pottery - Google Search", "chrome_history")]
    assert linked_pairs(rows, {}, Similarities.build({})) == []
