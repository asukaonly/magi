"""One original's local vectors, reused across authorized link windows."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import sqlite3
from typing import Any

import numpy as np

from ..core.persistence_errors import PersistenceUnavailableError
from .history_links import LinkBlock
from .history_scan import HistoryScan
from .history_signals import Similarities, Vectors, read_vectors
from .l1.embeddings.history import HistoryVectorSession, Scores
from .personal_history import Event, HistoryChanged

_ERRORS = (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError)


def _point_scores(vectors: Vectors, key: str) -> dict[str, float]:
    if key not in vectors:
        return {}
    inputs = Similarities.build(vectors)
    # Use the same row-wise reduction for a raw read and a compact storage plan.
    if len(vectors[key]) == 1:
        return inputs.scores(query=np.asarray(vectors[key][0], dtype=np.float32).tolist())
    return inputs.scores(key)


@dataclass(slots=True)
class AnchorVectors:
    origin: str
    raw: Vectors
    state: str
    query: HistoryVectorSession | None
    revision: tuple[object, ...] | None

    @classmethod
    async def load(cls, scan: HistoryScan, session: HistoryVectorSession, anchor: Event) -> AnchorVectors:
        origin = anchor["event_id"]
        revision = None
        if scan.reader and not anchor.get("archived"):
            try:
                revision = await scan.history.memory.l1.history_vector_revision()
            except _ERRORS:
                pass
        raw, _, state = await read_vectors(scan.history, [anchor], session=session)
        vectors = {origin: raw[origin]} if origin in raw else {}
        query = None
        if (revision and revision[:2] == session.identity and state == "available"
                and len(vectors[origin]) == 1):
            query = HistoryVectorSession("", session.identity, np.asarray(vectors[origin][0]).tolist())
        return cls(origin, vectors, state, query, revision)

    async def score(
        self, scan: HistoryScan, session: HistoryVectorSession, block: LinkBlock,
        candidates: list[str] | None,
    ) -> Scores:
        keys = tuple(row.key for row in block.records)
        if self.query and self.revision:
            try:
                result = await self._compact(scan.history.memory.l1, block, keys, candidates)
            except _ERRORS:
                result = None
            if result is not None:
                return result
        rows = block.children.records(keys)
        raw, _, state = await read_vectors(scan.history, rows, session=session)
        if self.state != state:
            state = "partial"
        scores = await asyncio.to_thread(_point_scores, {**raw, **self.raw}, self.origin)
        return scores, state

    async def _compact(
        self, l1: Any, block: LinkBlock, keys: tuple[str, ...], candidates: list[str] | None,
    ) -> Scores | None:
        assert self.query is not None
        if block.children.singles:
            # Only a complete score pass at this exact vector revision proves that
            # skipping non-candidates preserves the reported vector coverage.
            selected = keys
            if candidates is not None and block.coverage.complete_at == self.revision:
                selected = tuple(candidates)
            if not selected:
                return {}, "available"
            ordered = await l1.score_visible_history_singles(selected, session=self.query)
            if ordered is not None:
                values, state = ordered
                if state != "available" or len(values) != len(selected) or not np.isfinite(values).all():
                    return None
                block.coverage.complete_at = self.revision
                return dict(zip(selected, values.tolist(), strict=True)), state
        parents = block.children.select(l1, keys)
        result = await l1.score_visible_history_chunks(parents, session=self.query)
        if result is None:
            return None
        scores, state = result
        return scores, state if len(scores) == len(keys) else "partial"

    async def verify(self, scan: HistoryScan) -> None:
        if self.query is not None:
            try:
                current = await scan.history.memory.l1.history_vector_revision()
            except _ERRORS as exc:
                raise HistoryChanged from exc
            if self.revision != current:
                raise HistoryChanged
