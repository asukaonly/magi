"""Bounded result selection for one authorized archive pass."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import heapq

from ..retrieval_budget import DEFAULT_BUDGET
from .models import ArchivedL1Evidence, ArchiveRecord
from .progress import ArchiveRanker, ArchiveScan, Position

_Hit = tuple[bool, float, str, str, ArchiveRecord]


@dataclass(slots=True)
class ArchiveWindow:
    """Merge lexical hits and indexed matches without retaining all originals."""

    query: str
    limit: int
    offset: int
    scan: ArchiveScan | None
    ranker: ArchiveRanker | None
    text_filter: Callable[[str], bool] | None
    max_encodings: int
    _hits: list[_Hit] = field(default_factory=list, init=False)
    _fallback: list[ArchivedL1Evidence] = field(default_factory=list, init=False)
    _bytes: int = field(default=0, init=False)
    _checkpoint: Position | None = field(default=None, init=False)
    _overflow: bool = field(default=False, init=False)
    total: int = field(default=0, init=False)

    def batch_size(self, size: int) -> int:
        if self.ranker and self._checkpoint is None:
            return min(size, self.max_encodings - len(self._fallback))
        return size

    def _observe(self, item: ArchiveRecord) -> None:
        if self.scan and self.scan.observe_l1 and isinstance(item, ArchivedL1Evidence):
            self.scan.observe_l1(item)
        self.total += 1
        literal = bool(self.scan and self.query and self.query in item.content.casefold())
        entry = (literal, item.occurred_at, item.layer, item.record_id, item)
        if len(self._hits) < self.offset + self.limit:
            heapq.heappush(self._hits, entry)
        elif entry[:4] > self._hits[0][:4]:
            heapq.heapreplace(self._hits, entry)

    async def add(
        self, candidates: list[tuple[ArchiveRecord, bool]], sizes: dict[str, int], position: Position,
    ) -> None:
        """Reserve encoding capacity only for records without a usable vector."""
        approved = []
        for item, lexical in candidates:
            if self.ranker and isinstance(item, ArchivedL1Evidence):
                approved.append(item)
                if self.text_filter and not self.text_filter(item.content):
                    continue
            if lexical:
                self._observe(item)
        if not self.ranker or not approved:
            return
        missing = await self.ranker.add(approved, encode=False)
        if self._checkpoint:
            self._overflow |= bool(missing)
            return
        self._fallback.extend(missing)
        self._bytes += sum(sizes[item.record_id] for item in missing)
        if len(self._fallback) >= self.max_encodings or self._bytes >= DEFAULT_BUDGET.max_batch_bytes:
            self._checkpoint = position

    def continuation(self) -> Position | None:
        """A dated continuation after a lexical miss can skip a redundant tail scan."""
        if self.scan and self.scan.cursor and not self.scan.bounded and not self.total and self._overflow:
            return self._checkpoint
        return None

    async def finish(
        self, stop: Position | None, *, readable: bool,
    ) -> tuple[list[ArchiveRecord], Position | None]:
        ordered = sorted(self._hits, key=lambda row: row[:4], reverse=True)
        items = [row[4] for row in ordered[self.offset:]]
        if not readable or self.ranker is None or self.scan is None:
            return items, stop
        matches, self.scan.semantic_incomplete = await self.ranker.finish(self._fallback)
        existing = {item.record_id for item in items}
        # Preserve the top literal even when the ranker supplies a full page.
        capacity = self.limit - int(bool(items))
        extra = [item for item in matches if item.record_id not in existing][:capacity]
        self.scan.semantic_ids = {item.record_id for item in extra}
        self.total += len(extra)
        return [*items[:self.limit - len(extra)], *extra], self._checkpoint if self._overflow else stop
