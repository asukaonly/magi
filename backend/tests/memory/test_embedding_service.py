from __future__ import annotations

import asyncio

import pytest

from magi.llm.concurrency_limiter import LLMConcurrencyLimiter


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source,model_id,instructed",
    [
        ("managed", "qwen3-embedding-0.6b", True),
        ("managed", "bge-small-zh-v1.5", False),
        ("external", "qwen3-embedding-0.6b", False),
    ],
)
async def test_history_instruction_only_changes_managed_query_inputs(
    monkeypatch, source, model_id, instructed
):
    from unittest.mock import AsyncMock

    from magi.config.models import LocalEmbeddingSettings
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService
    from magi.memory.embedding.local_embedding_manager import LocalEmbeddingManager

    local = LocalEmbeddingSettings(model_source=source, managed_model_id=model_id)
    manager = LocalEmbeddingManager(local)
    encode = AsyncMock(return_value=[[1.0, 0.0]])
    monkeypatch.setattr(manager, "_encode", encode)
    service = MemoryEmbeddingService(None)
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    monkeypatch.setattr(service, "_get_local_manager", lambda: manager)

    text = "京都の喫茶店"
    prefix = (
        "Instruct: Given a personal history query, retrieve the relevant records "
        "from the user’s activity history.\nQuery: "
    )
    assert await service.embed_local_query("   ") is None
    encode.assert_not_awaited()
    assert await service.embed_local_query(f"  {text}  ") is not None
    assert await service.embed_text(text) is not None
    assert (await service.embed_texts([text]))[0] is not None
    assert [call.args[0] for call in encode.await_args_list] == [
        [prefix + text if instructed else text], [text], [text],
    ]


def test_local_embedding_manager_is_replaced_when_variant_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from magi.memory.embedding import local_embedding_manager
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    local_config = SimpleNamespace(
        model_source="managed",
        managed_model_id="local-model",
        model_dir_path=None,
        variant="fp16",
        idle_timeout_seconds=1800,
    )
    config = SimpleNamespace(
        agent=SimpleNamespace(
            memory=SimpleNamespace(
                embedding=SimpleNamespace(local=local_config),
            )
        )
    )
    created_variants: list[str] = []

    class FakeLocalManager:
        def __init__(self, manager_config):  # type: ignore[no-untyped-def]
            created_variants.append(str(manager_config.variant))

        async def shutdown(self) -> None:
            return None

    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: config,
    )
    monkeypatch.setattr(local_embedding_manager, "LocalEmbeddingManager", FakeLocalManager)

    service = MemoryEmbeddingService(None)
    first = service._get_local_manager()
    local_config.variant = "int8"
    second = service._get_local_manager()

    assert first is not second
    assert created_variants == ["fp16", "int8"]


def test_profile_from_published_result_keeps_its_index_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService

    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: SimpleNamespace(
            agent=SimpleNamespace(
                memory=SimpleNamespace(
                    embedding=SimpleNamespace(mode="remote"),
                )
            )
        ),
    )
    service = MemoryEmbeddingService(None)

    profile = service.profile_from_result(
        EmbeddingResult(
            model_name="old-model",
            dimension=2,
            vector=[1.0, 0.0],
            index_identity="published-old-profile",
        ),
        text_builder_version="l3_summary_v1",
    )

    assert profile.profile_id == "published-old-profile"


class _RecordingLimiter:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int | None]] = []
        self._delegate = LLMConcurrencyLimiter(default_limit=1)

    def build_key(self, **kwargs):  # type: ignore[no-untyped-def]
        return self._delegate.build_key(**kwargs)

    async def run_with_limit(self, key: str, operation, *, limit: int | None = None):
        self.calls.append((key, limit))
        return await operation()


class _BlockingEmbeddingAdapter:
    def __init__(self) -> None:
        self.provider_name = "openai"
        self.provider_instance_id = "openai"
        self.provider_plan = None
        self.model_name = "text-embedding-3-small"
        self.base_url = "https://api.openai.com/v1"
        self.supports_embeddings = True
        self.embedding_dimension = 3
        self.active_calls = 0
        self.max_active_calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def get_embedding(self, text: str):
        _ = text
        self.active_calls += 1
        self.max_active_calls = max(self.max_active_calls, self.active_calls)
        self.started.set()
        await self.release.wait()
        self.active_calls -= 1
        return [1.0, 0.0, 0.0]

    async def get_embedding_with_usage(self, text: str, model=None):
        # Mirrors the LLMAdapter contract: delegate and report 0 tokens.
        return (await self.get_embedding(text), 0)


class _EmbeddingScenarioPool:
    def __init__(self, adapter: object) -> None:
        self._adapter = adapter

    def get(self, scenario):  # type: ignore[no-untyped-def]
        from magi.config.models import LLMScenario

        assert scenario == LLMScenario.EMBEDDING
        return self._adapter


@pytest.mark.asyncio
async def test_embedding_requests_share_global_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from magi.llm.concurrency_limiter import LLMConcurrencyLimiter
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    adapter = _BlockingEmbeddingAdapter()
    pool = _EmbeddingScenarioPool(adapter)
    first_service = MemoryEmbeddingService(pool)
    second_service = MemoryEmbeddingService(pool)

    limiter = LLMConcurrencyLimiter(default_limit=1)
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_llm_concurrency_limiter", lambda: limiter
    )
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: SimpleNamespace(
            llm=SimpleNamespace(
                selections={},
                model_runtime_overrides={
                    "openai::openai::api::api.openai.com::text-embedding-3-small::embedding": SimpleNamespace(
                        max_concurrency=1
                    )
                },
            ),
            agent=SimpleNamespace(
                memory=SimpleNamespace(
                    embedding=SimpleNamespace(mode="remote"),
                ),
            ),
        ),
    )
    limiter_entered = asyncio.Event()
    calls = []
    run_with_limit = limiter.run_with_limit

    async def observed_limit(key, operation, **kwargs):
        calls.append(key)
        if len(calls) == 2:
            limiter_entered.set()
        return await run_with_limit(key, operation, **kwargs)

    monkeypatch.setattr(limiter, "run_with_limit", observed_limit)
    first_task = asyncio.create_task(first_service.embed_text("alpha"))
    await asyncio.wait_for(adapter.started.wait(), timeout=1.0)

    second_task = asyncio.create_task(second_service.embed_text("beta"))

    try:
        await asyncio.wait_for(limiter_entered.wait(), timeout=1)
        assert len(calls) == 2 and calls[0] == calls[1]
        assert limiter.get_stats(calls[0]).active == 1
        assert limiter.get_stats(calls[0]).waiting == 1
        assert adapter.max_active_calls == 1
        assert not second_task.done()
    finally:
        adapter.release.set()
        results = await asyncio.gather(first_task, second_task)
    assert all(result is not None for result in results)
    assert adapter.max_active_calls == 1


@pytest.mark.asyncio
async def test_embedding_limit_uses_embedding_family_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    adapter = _BlockingEmbeddingAdapter()
    pool = _EmbeddingScenarioPool(adapter)
    service = MemoryEmbeddingService(pool)

    limiter = _RecordingLimiter()
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_llm_concurrency_limiter", lambda: limiter
    )
    monkeypatch.setattr(
        "magi.memory.embedding.embedding_service.get_config",
        lambda: SimpleNamespace(
            llm=SimpleNamespace(
                selections={
                    "embedding": SimpleNamespace(
                        provider_id="openai", model="text-embedding-3-small"
                    ),
                },
                model_runtime_overrides={
                    "openai::openai::api::api.openai.com::text-embedding-3-small::embedding": SimpleNamespace(
                        max_concurrency=7
                    )
                },
            ),
            agent=SimpleNamespace(
                memory=SimpleNamespace(
                    embedding=SimpleNamespace(mode="remote"),
                ),
            ),
        ),
    )
    adapter.release.set()
    result = await service.embed_text("alpha")

    assert result is not None
    assert limiter.calls
    key, limit = limiter.calls[0]
    assert key.endswith("::embedding")
    assert limit == 7


@pytest.mark.parametrize("mode", ["off", "local"])
async def test_remote_embeddings_stop_after_queue_or_authorization(
    mode: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from magi.memory.embedding.embedding_service import MemoryEmbeddingService

    settings = SimpleNamespace(mode="remote")
    config = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(embedding=settings)))
    monkeypatch.setattr("magi.memory.embedding.embedding_service.get_config", lambda: config)
    adapter = SimpleNamespace(
        supports_embeddings=True, base_url="https://embedding.invalid",
        get_embedding_with_usage=AsyncMock(return_value=([1.0], 7)),
        get_embeddings_with_usage=AsyncMock(return_value=([[1.0]], 7)),
    )
    service = MemoryEmbeddingService(_EmbeddingScenarioPool(adapter))
    publish = AsyncMock()
    monkeypatch.setattr("magi.memory.embedding.embedding_service.publish_llm_usage_span", publish)

    async def switch_while_queued(*, adapter, operation):
        settings.mode = mode
        return await operation()

    with monkeypatch.context() as queue:
        queue.setattr(service, "_run_with_embedding_concurrency_limit", switch_while_queued)
        assert await service.embed_text("ordinary query") is None
        settings.mode = "remote"
        assert await service.embed_texts(["ordinary chunk"]) == [None]

    async def authorize(positions):
        settings.mode = mode
        return positions

    settings.mode = "remote"
    recipient = service.recipient(remote_storage=False)
    assert await service.embed_for_recipient(["chunk"], recipient, authorize=authorize) == [None]
    settings.mode = "off"
    assert await service.embed_text("ordinary query") is None
    assert await service.embed_texts(["ordinary chunk"]) == [None]
    assert service.recipient(remote_storage=False).adapter is None
    adapter.get_embedding_with_usage.assert_not_awaited()
    adapter.get_embeddings_with_usage.assert_not_awaited()
    publish.assert_not_awaited()
