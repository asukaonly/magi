"""Vector storage contracts independent of index engine and source database."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeAlias, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from .embedding_service import EmbeddingResult

EntityVisibility = Callable[[list[str]], Awaitable[set[str]]]
MutationGuard = Callable[[], AbstractAsyncContextManager[None]]
VectorLayer = Literal["l1", "l2_entities", "l2_edges", "l3", "l4"]
LocalVector: TypeAlias = NDArray[np.float32]


@runtime_checkable
class LocalVectorReader(Protocol):
    """Explicit opt-in to reading local-only vectors for authorized originals."""

    local_vector_reads: bool

    async def get_local_vectors(
        self, *, entity_ids: list[str], model_key: str, dimension: int
    ) -> dict[str, LocalVector]: ...


@dataclass(slots=True)
class LocalScores:
    """Best float32 cosine and number of scored children per present parent."""

    scores: dict[str, float]
    counts: dict[str, int]


@runtime_checkable
class LocalVectorScorer(LocalVectorReader, Protocol):
    """Exact dense or sparse scoring of an ordered, pre-authorized child mapping."""

    async def score_local_vectors(
        self, *, parents: dict[str, str], model_key: str, dimension: int, query: list[float]
    ) -> LocalScores: ...

    async def local_vector_revision(self) -> tuple[object, ...] | None:
        """An opaque in-process read fence. None disallows result reuse."""
        ...


@runtime_checkable
class OrderedLocalVectorScorer(LocalVectorScorer, Protocol):
    """One authorized vector per original. Return NaN for holes and count present rows."""

    async def score_ordered_vectors(
        self, *, entity_ids: list[str], model_key: str, dimension: int, query: list[float]
    ) -> tuple[LocalVector, int]: ...


class EmbeddingRebuildIdentityChangedError(RuntimeError):
    """A rebuild produced incompatible model or dimension identities."""


@dataclass(slots=True)
class VectorSearchHit:
    entity_id: str
    distance: float


class VectorIndex(Protocol):
    """Derived vectors; source owners authorize every result and orphan removal."""

    requires_cloud_privacy: bool

    async def initialize(self) -> None: ...
    async def close(self) -> None: ...
    def source_write_guard(self) -> AbstractAsyncContextManager[None]: ...
    def rebuild_session(self) -> AbstractAsyncContextManager[None]: ...
    def in_rebuild_session(self) -> bool: ...
    def verify_rebuild_target(
        self, *, model_key: str | None, dimension: int | None = None
    ) -> None: ...
    async def upsert(
        self, *, entity_id: str, embedding: EmbeddingResult, metadata: dict[str, Any] | None = None
    ) -> None: ...
    async def upsert_many(self, items: list[dict[str, Any]]) -> None: ...
    async def delete_entity(self, *, entity_id: str) -> None: ...
    async def delete_embedding(self, *, entity_id: str, embedding: EmbeddingResult) -> None: ...
    async def clear(self) -> None: ...
    async def prune_orphans(
        self,
        *,
        valid_entity_ids: EntityVisibility,
        batch_size: int = 250,
        mutation_guard_factory: MutationGuard | None = None,
    ) -> int: ...
    async def search(
        self,
        *,
        embedding: EmbeddingResult,
        limit: int,
        max_distance: float | None = None,
        partition_value: str | None = None,
    ) -> list[VectorSearchHit]: ...
    async def get_vectors(
        self, *, entity_ids: list[str], model_key: str | None = None, dimension: int | None = None
    ) -> dict[str, list[float]]: ...


class VectorIndexFactory(Protocol):
    async def start_recovery(self) -> None: ...
    def create(self, layer: VectorLayer) -> VectorIndex: ...
    async def clear_all(self) -> None: ...
    async def close(self) -> None: ...
