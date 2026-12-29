"""One authorized input set reaches one native embedding request."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.llm.embeddings import EmbeddingAdapter, EmbeddingBatch
from magi.llm.openai import OpenAIAdapter


@pytest.fixture
async def endpoint(monkeypatch):
    adapter = OpenAIAdapter(api_key="offline", model="embedding-3", provider="glm", embedding_dimension=2)
    async with adapter._client:
        create = AsyncMock()
        monkeypatch.setattr(adapter._client.embeddings, "create", create)
        yield adapter, create


@pytest.mark.asyncio
@pytest.mark.parametrize("dimension", [None, 2])
async def test_single_request_uses_scenario_model_and_selected_width(monkeypatch, dimension):
    adapter = OpenAIAdapter(
        api_key="offline", model="embedding-3", provider="glm", embedding_dimension=dimension,
    )
    assert isinstance(adapter, EmbeddingAdapter)
    assert adapter.embedding_dimension == dimension
    async with adapter._client:
        create = AsyncMock(return_value=SimpleNamespace(
            data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])],
            usage=SimpleNamespace(prompt_tokens=7),
        ))
        monkeypatch.setattr(adapter._client.embeddings, "create", create)
        assert await adapter.request_embeddings(["hello"]) == EmbeddingBatch([[0.1, 0.2]], 7)
    expected = {"model": "embedding-3", "input": "hello"}
    if dimension is not None:
        expected["dimensions"] = dimension
    create.assert_awaited_once_with(**expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("inputs", [[], [""], ["a", "  "]])
async def test_rejects_unprepared_embeddings_without_sending(endpoint, inputs):
    adapter, create = endpoint
    with pytest.raises(ValueError, match="nonblank"):
        await adapter.request_embeddings(inputs)
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_batch_cannot_fan_out_inside_the_adapter(endpoint):
    adapter, create = endpoint
    create.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        await adapter.request_embeddings(["x", "y"])
    create.assert_awaited_once_with(model="embedding-3", dimensions=2, input=["x", "y"])


@pytest.mark.asyncio
@pytest.mark.parametrize("index,vector", [
    (-1, [0.1, 0.2]), (True, [0.1, 0.2]), (1, [0.1, 0.2]), (None, [0.1, 0.2]),
    (0, [0.1, float("nan")]), (0, []), (0, [1.0, "0.0"]), (0, [1.0, True]),
])
async def test_unusable_vectors_do_not_erase_reported_usage(endpoint, index, vector):
    adapter, create = endpoint
    create.return_value = SimpleNamespace(data=[SimpleNamespace(index=index, embedding=vector)],
                                          usage=SimpleNamespace(prompt_tokens=4))
    assert await adapter.request_embeddings(["x"]) == EmbeddingBatch([], 4)


@pytest.mark.asyncio
@pytest.mark.parametrize("usage", [None, -1, False, "1"])
async def test_missing_or_invalid_usage_is_unknown(endpoint, usage):
    adapter, create = endpoint
    create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])], usage=SimpleNamespace(prompt_tokens=usage),
    )
    assert await adapter.request_embeddings(["x"]) == EmbeddingBatch([[0.1, 0.2]], None)
