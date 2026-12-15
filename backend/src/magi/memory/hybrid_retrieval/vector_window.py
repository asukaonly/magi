"""Query-local distance evidence for L1 reranking."""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import math
from typing import Any

_NEIGHBORS = 20


@dataclass(frozen=True, slots=True)
class L1VectorWindow:
    """Keep the authorized background when only qualified matches are hydrated."""

    distances: dict[str, float]
    reference: float | None = None

    @classmethod
    def from_cosines(cls, matches: dict[str, float], population: array) -> L1VectorWindow:
        """Convert a normalized cosine neighborhood to Euclidean distances."""
        import numpy as np

        def distance(score: float) -> float:
            return math.sqrt(2 * (1 - min(1., max(-1., score))))

        if not matches or not population:
            return cls({})
        scores = np.frombuffer(population, dtype=np.float64)
        index = max(0, len(scores) - _NEIGHBORS)
        background = float(np.partition(scores, index)[index])
        return cls({key: distance(score) for key, score in matches.items()}, distance(background))

    def relevance(self, candidates: list[dict[str, Any]]) -> dict[str, float]:
        """Compare only eligible results. Distant tails must not inflate the nearest hits."""
        usable = {}
        for item in candidates:
            event_id = str(item.get("event_id") or "")
            distance = self.distances.get(event_id)
            if distance is not None and math.isfinite(distance) and distance >= 0:
                usable[event_id] = distance
        if not usable:
            return {}
        reference = self.reference
        if reference is None:
            ordered = sorted(usable.values())
            reference = ordered[min(len(ordered), _NEIGHBORS) - 1]
        nearest = min(usable.values())
        if reference <= nearest or math.isclose(nearest, reference, rel_tol=1e-6):
            return {}
        return {key: max(0., (reference - distance) / reference) for key, distance in usable.items()}
