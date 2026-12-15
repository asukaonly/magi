"""Supplement empty lexical archive windows with native-only semantic leads."""
from __future__ import annotations

from dataclasses import dataclass
from inspect import iscoroutinefunction
import sqlite3
from typing import Any

from ...core.persistence_errors import PersistenceUnavailableError
from ..archives.models import ArchivedL1Evidence


@dataclass(frozen=True, slots=True)
class ArchivedOriginalRanker:
    store: Any
    query: str
    identity: tuple[str, int]

    @classmethod
    async def prepare(cls, store: Any, query: str) -> ArchivedOriginalRanker | None:
        """Only the L1 owner can opt in to local document comparison."""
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

    async def rank(
        self, records: list[ArchivedL1Evidence],
    ) -> tuple[list[ArchivedL1Evidence], bool]:
        """Compare approved originals under the same identity used to bind the scan."""
        from ..history_ranking import SemanticThresholds
        from ..history_signals import Similarities
        from ..l1.embeddings.search import HistoryVectorSession

        session = HistoryVectorSession(self.query, identity=self.identity)
        events = [{**row.event, "archived": True, "archived_at": row.archived_at} for row in records]
        try:
            vectors, query = await self.store.history_vectors(events, query=self.query, session=session)
            if not query or not vectors:
                return [], True
            scores = Similarities.build(vectors).scores(query=query)
        except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
            return [], True
        threshold = SemanticThresholds.estimate(sorted(scores.values(), reverse=True)).clue
        leads = [row for row in records if row.record_id in scores and scores[row.record_id] >= threshold]
        leads.sort(key=lambda row: scores[row.record_id], reverse=True)
        return leads[:5], session.archive_incomplete or len(scores) != len(records)
