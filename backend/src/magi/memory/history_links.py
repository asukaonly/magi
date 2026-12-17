"""Query-independent labels and optional exact postings for governed direct links."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from sys import getsizeof
import zlib

from .history_signals import LinkInput, Pair, contains_phrase, match_pair, pair_ceiling
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event


@dataclass(slots=True)
class VectorCoverage:
    complete_at: tuple[object, ...] | None = None


def _fragments(title: str, words: set[str]) -> set[str]:
    """Return necessary substrings for a shared term or a phrase in either direction.

    The Latin suffix stemmer preserves the first two characters of every retained
    token. CJK tokens occur verbatim. A reverse phrase may cross the origin's token
    boundaries, but must include a four-character span containing non-ASCII text.
    """
    fragments = {word[:2] if word.isascii() else word for word in words}
    if not title.isascii():
        for i in range(len(title) - 3):
            part = title[i:i + 4]
            if not part.isascii():
                fragments.add(part)
    return fragments


def _direct_candidates(
    records: list[LinkInput], origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
) -> list[tuple[LinkInput, int, bool]]:
    """Tokenize only rows that could satisfy at least one direct admission path."""
    fragments = _fragments(origin.title, words)
    segments: dict[str, list[str]] = {}
    selected = []
    for row in records:
        if row.key == origin.key:
            continue
        independent = (row.key in links or (origin.ref and row.ref == origin.ref)
                       or abs(row.timestamp - origin.timestamp) <= 300)
        if not independent and not any(map(row.title.__contains__, fragments)):
            continue
        record, terms = row.tokenize(segments)
        shared = len(terms & words)
        phrase = contains_phrase(words, row.title) or contains_phrase(terms, origin.title)
        if independent or shared or phrase:
            selected.append((record, shared, phrase))
    return selected


@dataclass(frozen=True, slots=True, repr=False)
class LinkBlock:
    """Keep no membership, visibility decisions, vectors or response data."""

    records: list[LinkInput]
    postings: dict[str, list[int]] | None
    children: HistoryChildren
    coverage: VectorCoverage = field(default_factory=VectorCoverage)

    @classmethod
    def project(
        cls, rows: list[Event], children: HistoryChildren, *, coverage: VectorCoverage | None = None,
    ) -> LinkBlock:
        """Keep a complete label projection even when no postings will be retained."""
        return cls([LinkInput.project(row) for row in rows], None, children, coverage or VectorCoverage())

    @classmethod
    def build(cls, rows: list[Event], children: HistoryChildren) -> LinkBlock:
        return cls.project(rows, children).indexed()

    def indexed(self) -> LinkBlock:
        """Promote the entire projection without changing any active reader's view."""
        if self.postings is not None:
            return self
        records = []
        postings: dict[str, list[int]] = {}
        segments: dict[str, list[str]] = {}
        for i, row in enumerate(self.records):
            record, terms = row.tokenize(segments)
            records.append(record)
            for word in terms:
                postings.setdefault(word, []).append(i)
        return LinkBlock(records, postings, self.children, self.coverage)

    def contenders(
        self, origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
        scores: dict[str, float], floor: float,
    ) -> list[tuple[LinkInput, int, bool]]:
        """Only later occurrences compete here. A tie cannot displace an earlier hit."""
        rows = [
            row for row in self.records
            if pair_ceiling(origin, row, links, scores.get(row.key, 0.0)) > floor
        ]
        return _direct_candidates(rows, origin, words, links) if rows else []

    def candidates(
        self, origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
    ) -> list[tuple[LinkInput, int, bool]]:
        """Union every direct admission path. Reciprocal page clues use the full population."""
        if self.postings is None:
            return _direct_candidates(self.records, origin, words, links)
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
