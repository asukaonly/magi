"""Exact, disposable posting lists for a governed block of direct-link candidates."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from sys import getsizeof
import zlib

from .history_signals import LinkInput, Pair, describe, match_pair
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event


@dataclass(slots=True)
class VectorCoverage:
    complete_at: tuple[object, ...] | None = None


@dataclass(frozen=True, slots=True, repr=False)
class LinkBlock:
    """Keep no membership, visibility decisions, vectors or response data."""

    records: list[LinkInput]
    postings: dict[str, list[int]]
    children: HistoryChildren
    coverage: VectorCoverage = field(default_factory=VectorCoverage)

    @classmethod
    def build(cls, rows: list[Event], children: HistoryChildren) -> LinkBlock:
        records = []
        postings: dict[str, list[int]] = {}
        segments: dict[str, list[str]] = {}
        for i, row in enumerate(rows):
            record, terms = describe(row, segments)
            records.append(record)
            for word in terms:
                postings.setdefault(word, []).append(i)
        return cls(records, postings, children)

    def candidates(
        self, origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
    ) -> list[tuple[LinkInput, int, bool]]:
        """Union every direct admission path. Reciprocal page clues use the full population."""
        counts = [0] * len(self.records)
        for word in words:
            for i in self.postings.get(word, ()):
                counts[i] += 1
        # A long phrase can occur in a title even if the other tokenizer split it.
        phrases = [word for word in words if len(word) >= 4 and not word.isascii()]
        reverse = bytearray(len(counts))
        for word, positions in self.postings.items():
            if len(word) >= 4 and not word.isascii() and word in origin.title:
                for i in positions:
                    reverse[i] = 1
        selected = []
        for i, row in enumerate(self.records):
            if row.key == origin.key:
                continue
            phrase = bool(reverse[i]) or any(term in row.title for term in phrases)
            if (counts[i] or phrase or row.key in links or (origin.ref and row.ref == origin.ref)
                    or abs(row.timestamp - origin.timestamp) <= 300):
                selected.append((row, counts[i], phrase))
        return selected

    def pack(self) -> PackedLinks:
        # A deterministic vocabulary order also keeps compressed budgets reproducible.
        data = json.dumps((self.records, self.postings), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return PackedLinks(zlib.compress(data.encode("utf-8", "surrogatepass"), 1), self.children, self.coverage)


@dataclass(frozen=True, slots=True, repr=False)
class PackedLinks:
    payload: bytes
    children: HistoryChildren
    coverage: VectorCoverage = field(default_factory=VectorCoverage)

    @property
    def size(self) -> int:
        return getsizeof(self.payload) + getsizeof(self.children.counts) + 256

    def expand(self) -> LinkBlock:
        rows, postings = json.loads(zlib.decompress(self.payload).decode("utf-8", "surrogatepass"))
        return LinkBlock([
            LinkInput(key, stamp, title, (ref[0], ref[1]) if ref else None, source, page, count)
            for key, stamp, title, ref, source, page, count in rows
        ], postings, self.children, self.coverage)


def score_candidates(
    origin: LinkInput, candidates: list[tuple[LinkInput, int, bool]],
    links: dict[str, set[tuple[str, str]]], rejected: set[tuple[str, str]], scores: dict[str, float],
) -> list[Pair]:
    """Scan order is the stable tiebreaker, independent of packing or work-unit size."""
    return [
        pair for row, shared, phrase in candidates
        if (pair := match_pair(origin, row, links, rejected, shared, phrase, scores.get(row.key, 0.0)))
    ]
