"""Storage-neutral contract for previously indexed local projections."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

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
