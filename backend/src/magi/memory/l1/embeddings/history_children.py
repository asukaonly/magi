"""Compact validated child selections, usable only at the pinned L1 revision."""
from __future__ import annotations

from array import array
from dataclasses import dataclass
from typing import Any

from ..ports import LocalHistoryEvent
from .history import visible_chunks


@dataclass(frozen=True, slots=True)
class HistoryChildren:
    """A complete run of visible chunks per parent. Holes require an exact read."""

    counts: bytes
    singles: bool

    @classmethod
    async def prepare(cls, l1: Any, rows: list[dict[str, Any]]) -> HistoryChildren | None:
        counts = [int(row.get("embedding_chunk_count") or 0) for row in rows]
        if min(counts) < 0 or sum(counts) > 2048:
            return None
        unchecked = [
            row for row, count in zip(rows, counts, strict=True)
            if count != 1 or not isinstance(row, LocalHistoryEvent) or row.single_parent != row["event_id"]
        ]
        seen = len(rows) - len(unchecked)
        async for mapping in visible_chunks(l1, unchecked):
            seen += len(mapping)
        if seen != sum(counts):
            return None
        return cls(array("H", counts).tobytes(), all(count == 1 for count in counts))

    def records(self, keys: tuple[str, ...]) -> list[dict[str, Any]]:
        return [
            {"event_id": key, "embedding_chunk_count": count}
            for key, count in zip(keys, memoryview(self.counts).cast("H"), strict=True)
        ]

    def select(self, l1: Any, keys: tuple[str, ...]) -> dict[str, str]:
        """Recreate the authorized child mapping without retaining a million dictionaries."""
        return {
            l1._chunk_id_for_event(key, index): key
            for key, count in zip(keys, memoryview(self.counts).cast("H"), strict=True)
            for index in range(count)
        }
