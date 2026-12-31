"""L4 procedural memory store."""

from __future__ import annotations

from magi_plugin_sdk.runtime_paths import get_magi_home

from ...config.memory_models import MemoryL4Settings
from ..layer_settings import MemorySettingsGetter, read_memory_settings
from ..embedding.embedding_service import MemoryEmbeddingService
from ..embedding.ports import VectorIndexFactory
from .embeddings.service import L4SkillEmbeddingMixin
from .recording import L4ProceduralRecordingMixin
from .retrieval.operations import L4ProceduralRetrievalMixin
from .source_event_governance import L4SourceEventGovernanceMixin
from .task_preferences import L4TaskPreferenceMixin


class L4ProceduralMemoryStore(
    L4SkillEmbeddingMixin,
    L4TaskPreferenceMixin,
    L4SourceEventGovernanceMixin,
    L4ProceduralRecordingMixin,
    L4ProceduralRetrievalMixin,
):
    """Tracks procedural skills and breaker state from historical attempts."""

    def __init__(
        self,
        *,
        db_path: str = str(get_magi_home() / "data/memory/memory.db"),
        embedding_service: MemoryEmbeddingService | None = None,
        vector_index_factory: VectorIndexFactory | None = None,
        memory_config_getter: MemorySettingsGetter | None = None,
        vector_enabled: bool = True,
        async_embeddings: bool = True,
        breaker_failure_threshold: int = 3,
        breaker_recovery_successes: int = 2,
    ) -> None:
        super().__init__(
            layer="l4", db_path=db_path, embedding_service=embedding_service,
            vector_index_factory=vector_index_factory, memory_config_getter=memory_config_getter,
            vector_enabled=vector_enabled, async_embeddings=async_embeddings,
        )
        self.breaker_failure_threshold = int(breaker_failure_threshold)
        self.breaker_recovery_successes = int(breaker_recovery_successes)

    def _learning_settings(self) -> MemoryL4Settings | None:
        """An unavailable configured policy never grants permission to learn."""
        if self._memory_config_getter is None:
            return MemoryL4Settings()
        config = read_memory_settings(self._memory_config_getter)
        return config.l4 if config is not None else None


__all__ = ["L4ProceduralMemoryStore"]
