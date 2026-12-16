"""Short-lived exact discovery pages. No bodies, raw queries or vectors are retained."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import sqlite3
from typing import Any

import numpy as np

from ..core.persistence_errors import PersistenceUnavailableError
from .history_ranking import Ranked
from .history_scan import HistoryScan
from .l1.embeddings.history import HistoryVectorSession, local_profile

_READ_ERRORS = (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError)


def _query_identity(session: HistoryVectorSession) -> bytes | None:
    if not session.encoded:
        return None
    return sha256(np.asarray(session.encoded, dtype="<f4").tobytes()).digest()


@dataclass(frozen=True, slots=True)
class _Page:
    embedding: bytes
    hits: tuple[tuple[str, tuple[str, ...]], ...]


class HistoryResults:
    """Reuse a full-coverage page only within one verifiable local ranking space."""

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        self._pages: OrderedDict[tuple[Any, ...], _Page] = OrderedDict()

    async def lookup(
        self, scan: HistoryScan, session: HistoryVectorSession, limit: int, separate_literals: bool,
    ) -> tuple[tuple[Any, ...] | None, Ranked | None]:
        if scan.reader is None or scan.partial or not session.query:
            return None, None
        l1 = scan.history.memory.l1
        try:
            scan.vector_revision = await l1.history_vector_revision()
            if not self._enabled or scan.vector_revision is None or not scan.archived or limit > 100:
                return None, None
            key = (
                scan.scope, scan.history.client_id, scan.generation, scan.visibility,
                scan.revisions, scan.archive_revision, scan.vector_revision,
                sha256(session.query.encode()).digest(), limit, separate_literals,
            )
            page = self._pages.get(key)
            if page is not None:
                # Re-encode locally to handle changes within the same named profile.
                await local_profile(l1, session)
                if (page.embedding == _query_identity(session)
                        and session.identity == scan.vector_revision[:2]
                        and await l1.history_vector_revision() == scan.vector_revision
                        and self._pages.get(key) is page):
                    self._pages.move_to_end(key)
                    return key, list(page.hits)
            return key, None
        except _READ_ERRORS:
            return None, None

    async def publish(
        self, scan: HistoryScan, session: HistoryVectorSession, key: tuple[Any, ...] | None,
        ranked: Ranked, states: set[str],
    ) -> None:
        if (key is None or scan.partial or scan.retained or session.archive_incomplete
                or states != {"available"} or scan.vector_revision is None
                or session.identity != scan.vector_revision[:2]):
            return
        digest = _query_identity(session)
        if digest is None:
            return
        try:
            if await scan.history.memory.l1.history_vector_revision() != scan.vector_revision:
                return
        except _READ_ERRORS:
            return
        self._pages[key] = _Page(digest, tuple(ranked))
        self._pages.move_to_end(key)
        if len(self._pages) > 24:
            self._pages.popitem(last=False)
