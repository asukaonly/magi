"""Read the live memory policy for store operations."""

from collections.abc import Callable
from typing import Literal

from ..config.memory_models import EmbeddingBackend, EmbeddingMode, MemorySettings
from ..core.logger import get_logger

logger = get_logger(__name__)
MemorySettingsGetter = Callable[[], MemorySettings]
VectorLayer = Literal["l1", "l2", "l3", "l4"]


def read_memory_settings(getter: MemorySettingsGetter) -> MemorySettings | None:
    try:
        return getter()
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("Memory settings unavailable", error_type=type(exc).__name__)
        return None


def layer_vectors_enabled(config: MemorySettings | None, layer: VectorLayer) -> bool:
    if config is None:
        return False
    policy = getattr(config, layer)
    return bool(
        config.embedding.mode in (EmbeddingMode.LOCAL, EmbeddingMode.REMOTE)
        and config.embedding.backend == EmbeddingBackend.SQLITE_VEC
        and policy.enabled
        and policy.vectors_enabled
    )


def configured_vectors(getter: MemorySettingsGetter | None, layer: VectorLayer, default: bool) -> bool:
    """Only a standalone store with no configured reader uses constructor defaults."""
    return default if getter is None else layer_vectors_enabled(read_memory_settings(getter), layer)


def async_embeddings_enabled(getter: MemorySettingsGetter | None, default: bool) -> bool:
    config = read_memory_settings(getter) if getter is not None else None
    return default if config is None else config.async_embeddings
