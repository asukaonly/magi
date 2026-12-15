"""Exercise the native-only vector path for previously authorized archive inputs."""

from types import SimpleNamespace
import time
from unittest.mock import AsyncMock

import pytest

from magi.memory.embedding.chunking import chunk_sentences
from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.embedding.embedding_text_builders import build_l1_embedding_text
from magi.memory.l1.embeddings.common import EMBEDDING_TEXT_BUILDER_VERSION
from magi.memory.l1.embeddings.retained import retained_vectors

from .test_durable_forgetting import _event


@pytest.fixture
def native(monkeypatch):
    service = MemoryEmbeddingService(None)
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    index = SimpleNamespace(local_vector_reads=True, get_local_vectors=AsyncMock())
    host = SimpleNamespace(_embedding_service=service, _vector_index=index, _vectors_enabled=lambda: True)
    vector = EmbeddingResult("local", 2, [0.5, 1.0], model_identity="pinned")
    profile = service.profile_from_result(vector, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
    return host, profile, vector


@pytest.mark.asyncio
async def test_archive_uses_canonical_chunks_including_long_tail(native, monkeypatch):
    host, profile, vector = native
    event = _event("long", content="An old local landmark. " * 750)
    event.metadata_json = {"projection": {"embedding_head": "Diary", "retrieval_terms": ["Moon", "moon"]}}
    expected = [chunk.text for chunk in chunk_sentences(build_l1_embedding_text(event))]
    assert len(expected) > 32
    encode = AsyncMock(side_effect=lambda texts: [vector] * len(texts))
    monkeypatch.setattr(host._embedding_service, "_embed_texts_local", encode)
    rows = [event.to_dict(), _event("last", content="Second original").to_dict()]
    result = await retained_vectors(host, rows, profile=profile)
    assert len(result["long"]) == len(expected)
    assert len(result["last"]) == 1
    assert max(len(call.args[0]) for call in encode.await_args_list) <= 16
    assert [text for call in encode.await_args_list for text in call.args[0]] == expected + ["Second original"]
    host._vector_index.get_local_vectors.assert_not_awaited()


@pytest.mark.asyncio
async def test_archive_rechecks_native_mode_and_embedding_identity(native, monkeypatch):
    host, profile, vector = native
    service = host._embedding_service
    rows = [_event("note").to_dict()]
    remote, local = AsyncMock(), AsyncMock(return_value=[vector])
    monkeypatch.setattr(service, "_embed_texts_remote", remote)
    monkeypatch.setattr(service, "_embed_texts_local", local)
    host._vector_index.local_vector_reads = False
    assert not await retained_vectors(host, rows, profile=profile)
    host._vector_index.local_vector_reads = True
    monkeypatch.setattr(service, "_is_local_mode", lambda: False)
    assert not await retained_vectors(host, rows, profile=profile)
    remote.assert_not_awaited()
    local.assert_not_awaited()
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    vector.model_identity = "replaced"
    assert not await retained_vectors(host, rows, profile=profile)


@pytest.mark.asyncio
async def test_interrupted_document_never_appears_complete(native, monkeypatch):
    host, profile, vector = native
    encode = AsyncMock(side_effect=[[vector] * 16, RuntimeError("native failure")])
    monkeypatch.setattr(host._embedding_service, "_embed_texts_local", encode)
    rows = [_event("note").to_dict(), _event("long", content="An old local landmark. " * 750).to_dict()]
    assert not await retained_vectors(host, rows, profile=profile, deadline=time.monotonic() - 1)
    encode.assert_not_awaited()
    result = await retained_vectors(host, rows, profile=profile)
    assert list(result) == ["note"]
