"""Storage-neutral contract for previously indexed local projections."""
from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from ..embedding.ports import LocalVector


@dataclass(frozen=True, slots=True)
class RetainedVectors:
    profile_id: str
    dimension: int
    documents: Mapping[str, list[LocalVector]]


class RetainedVectorReader(Protocol):
    async def read_vectors(
        self, versions: Mapping[str, float], *, profile_id: str, dimension: int,
    ) -> dict[str, list[LocalVector]]: ...


@dataclass(frozen=True, slots=True)
class RetainedSource:
    """An authorized original and owner-supplied publication fence."""

    event: dict[str, Any]
    archived_at: float
    fingerprint: bytes

    @property
    def key(self) -> str:
        return str(self.event["event_id"])


@runtime_checkable
class RetainedVectorMaintenance(RetainedVectorReader, Protocol):
    """Only archive owners capable of rechecking the source can persist repairs."""

    def projection_batches(self) -> AsyncGenerator[list[RetainedSource], None]: ...

    async def publish_retained_vectors(
        self, sources: list[RetainedSource], vectors: RetainedVectors,
    ) -> None: ...
