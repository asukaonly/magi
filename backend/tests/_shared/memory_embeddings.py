"""Fixed vectors for exercising SQLite indexing and retrieval without a model."""

from magi.memory.embedding.embedding_service import EmbeddingProfile, EmbeddingResult


class FakeEmbeddingService:
    def profile_from_result(self, result: EmbeddingResult, *, text_builder_version: str) -> EmbeddingProfile:
        return EmbeddingProfile(
            profile_id=result.model_name, provider_name="test", model_name=result.model_name,
            dimension=result.dimension, text_builder_version=text_builder_version,
        )

    async def get_active_profile(self, *, text_builder_version: str) -> EmbeddingProfile:
        return self.profile_from_result(await self.embed_text(""), text_builder_version=text_builder_version)

    async def embed_texts(self, texts: list[str]) -> list[EmbeddingResult]:
        return [await self.embed_text(text) for text in texts]

    def result_for_index(self, result: EmbeddingResult, *, text_builder_version: str) -> EmbeddingResult:
        return result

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
