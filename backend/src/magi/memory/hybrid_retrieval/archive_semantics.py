"""Rank governed native projections across batches, limiting only missing-index inference."""
from __future__ import annotations

import asyncio
from array import array
from inspect import iscoroutinefunction
import sqlite3
from typing import Any

from ...core.persistence_errors import PersistenceUnavailableError
from ..archives.models import ArchivedL1Evidence
from .vector_window import L1VectorWindow
from ..l1.embeddings.search import HistoryVectorSession


class ArchivedOriginalRanker:
    """One query encoding and score distribution per request, independent of batch layout."""

    def __init__(self, store: Any, query: str, identity: tuple[str, int]) -> None:
        self.store = store
        self.identity = identity
        self.session = HistoryVectorSession(query, identity=identity)
        self._population = array("d")
        self._leaders: list[tuple[float, ArchivedL1Evidence]] = []
        self._incomplete = False
        self.window: L1VectorWindow | None = None

    @classmethod
    async def prepare(cls, store: Any, query: str) -> ArchivedOriginalRanker | None:
        lookup = getattr(store, "retained_vector_identity", None)
        if not iscoroutinefunction(lookup) or not query.strip():
            return None
        try:
            identity = await lookup()
        except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
            return None
        if not (
            isinstance(identity, tuple) and len(identity) == 2
            and isinstance(identity[0], str) and identity[0]
            and isinstance(identity[1], int) and identity[1] > 0
        ):
            return None
        return cls(store, query, identity)

    async def add(self, records: list[ArchivedL1Evidence], *, encode: bool) -> list[ArchivedL1Evidence]:
        """Return unindexed records so the caller can checkpoint native fallback separately."""
        from ..history_signals import Similarities

        if not records:
            return []
        events = [{**row.event, "archived": True, "archived_at": row.archived_at} for row in records]
        try:
            vectors, query = await self.store.history_vectors(
                events, query=self.session.query, session=self.session, encode_missing=encode,
            )
            if not vectors or not query:
                return records
            def compare() -> dict[str, float]:
                return Similarities.build(vectors).scores(query=query)

            scores = await asyncio.to_thread(compare)
        except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
            self._incomplete = True
            return records
        self._population.extend(scores.values())
        self._leaders.extend((scores[row.record_id], row) for row in records if row.record_id in scores)
        self._leaders.sort(key=lambda pair: (-pair[0], -pair[1].occurred_at, pair[1].record_id))
        del self._leaders[5:]
        return [row for row in records if row.record_id not in scores]

    async def finish(self, fallback: list[ArchivedL1Evidence]) -> tuple[list[ArchivedL1Evidence], bool]:
        missing = await self.add(fallback, encode=True)
        matches, self.window = await asyncio.to_thread(self._select)
        return matches, bool(missing or self._incomplete)

    def _select(self) -> tuple[list[ArchivedL1Evidence], L1VectorWindow]:
        from ..history_ranking import SemanticThresholds

        threshold = SemanticThresholds.estimate(self._population, {}, {}).clue
        hits = [(score, row) for score, row in self._leaders if score >= threshold]
        window = L1VectorWindow.from_cosines({row.record_id: score for score, row in hits}, self._population)
        return [row for _, row in hits], window
