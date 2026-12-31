"""Fixed vectors for exercising SQLite indexing and retrieval without a model."""

from contextlib import asynccontextmanager

from magi.memory.embedding.embedding_service import EmbeddingProfile, EmbeddingResult, MemoryEmbeddingService


class LocalTestEmbeddings(MemoryEmbeddingService):
    """Exercise production dispatch with deterministic local model output."""

    model_name = "test-embedding"
    embedding_dimension = 4

    def __init__(self) -> None:
        super().__init__(None)

    def _is_local_mode(self) -> bool:
        return True

    def profile_from_result(self, result: EmbeddingResult, *, text_builder_version: str) -> EmbeddingProfile:
        return EmbeddingProfile(
            profile_id=result.index_identity or result.model_name, provider_name="test", model_name=result.model_name,
            dimension=result.dimension, text_builder_version=text_builder_version,
        )

    async def get_active_profile(self, *, text_builder_version: str) -> EmbeddingProfile:
        sample = EmbeddingResult(self.model_name, self.embedding_dimension, [])
        return self.profile_from_result(sample, text_builder_version=text_builder_version)

    async def _embed_text_local(self, text: str, *, history_query: bool = False) -> EmbeddingResult | None:
        return (await self.embed_texts([text]))[0]


class TrackingEmbeddings(LocalTestEmbeddings):
    terms: tuple[str, str, str]

    def __init__(self, identity: str = "test-embedding") -> None:
        super().__init__()
        self.identity = identity
        self.single_calls: list[str] = []
        self.batch_calls: list[list[str]] = []

    def _make_result(self, text: str) -> EmbeddingResult:
        vector = [float(term in text.lower()) for term in self.terms]
        vector.append(float(not any(vector)))
        return EmbeddingResult(self.model_name, len(vector), vector, index_identity=self.identity)

    async def get_active_profile(self, *, text_builder_version: str) -> EmbeddingProfile:
        return self.profile_from_result(self._make_result(""), text_builder_version=text_builder_version)

    async def embed_text(self, text: str) -> EmbeddingResult:
        self.single_calls.append(text)
        return self._make_result(text)

    async def _embed_texts_local(self, texts: list[str]) -> list[EmbeddingResult]:
        self.batch_calls.append(list(texts))
        return [self._make_result(text) for text in texts]


class LocalIndexProbe:
    """Record index calls while enforcing the rebuild contract."""

    requires_cloud_privacy = False
    rebuilding = False

    def in_rebuild_session(self) -> bool:
        return self.rebuilding

    @asynccontextmanager
    async def rebuild_session(self):
        assert not self.rebuilding
        self.rebuilding = True
        try:
            yield
        finally:
            self.rebuilding = False

    def verify_rebuild_target(self, *, model_key: str | None, dimension: int | None = None) -> None:
        assert self.rebuilding and model_key and dimension


class FakeEmbeddingService(LocalTestEmbeddings):
    async def _embed_texts_local(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed_text(text) for text in texts]

    async def embed_text(self, text: str) -> EmbeddingResult:
        if text in {"opaque-request-alpha", "opaque-request-beta", "opaque-request-gamma"}:
            vector = {
                "opaque-request-alpha": [1.0, 0.0, 0.0, 0.0],
                "opaque-request-beta": [0.0, 1.0, 0.0, 0.0],
                "opaque-request-gamma": [1.0, 0.0, 1.0, 0.0],
            }[text]
            return EmbeddingResult(model_name="test-embedding", dimension=4, vector=vector)
        lowered = text.lower()
        vector = [0.0, 0.0, 0.0, 0.0]
        if "stress" in lowered:
            vector[0] = 1.0
        if "calm" in lowered:
            vector[1] = 1.0
        if "browser" in lowered:
            vector[2] = 1.0
        if not any(vector):
            vector[3] = 1.0
        return EmbeddingResult(model_name="test-embedding", dimension=4, vector=vector)
