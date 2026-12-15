"""Query-local term statistics for a single authorized history snapshot."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from heapq import heappush, heapreplace
import json
from math import log
from tempfile import TemporaryFile
from typing import TextIO

from .history_text import TextSegment

# Limit each independent ranking, never the number of documents counted or scored.
_WINDOW = 2048
_MAX_TIE_GROUPS = 256
_Tie = tuple[bool, int, tuple[tuple[str, int], ...]]


@dataclass(slots=True)
class Match:
    tokens: set[str]
    literal: bool
    phrase_length: int
    identities: tuple[str, ...]


@dataclass(slots=True)
class DocumentHit:
    """One exact lexical analysis shared by all occurrences of the same text."""

    counts: dict[str, int]
    literal: bool
    phrase_length: int

    def occurrence(self, identities: tuple[str, ...]) -> Match:
        return Match(set(self.counts), self.literal, self.phrase_length, identities)


_Row = tuple[str, Match, int, dict[str, int]]
_Heap = list[tuple[float, int, str, Match]]


def _offer(heap: _Heap, score: float, order: int, key: str, match: Match) -> None:
    item = score, -order, key, match
    if len(heap) < _WINDOW:
        heappush(heap, item)
    elif item > heap[0]:
        heapreplace(heap, item)


class LexicalPool:
    """Compute global document frequencies before ranking even very common terms.

    Spill only IDs, hashed identities and numeric features. No original, title,
    URL, query or embedding is written to the anonymous work file.
    """

    def __init__(self, tokens: set[str]) -> None:
        self.words = sorted(tokens)
        self.indices = {word: i for i, word in enumerate(self.words)}
        self.frequency: Counter[str] = Counter()
        self.length = 0
        self._buffer: list[_Row] = []
        self._file: TextIO | None = None
        self._ties: Counter[_Tie] = Counter()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def add(self, key: str, match: Match, length: int, counts: dict[str, int]) -> None:
        self.frequency.update(match.tokens)
        self._store(key, match, length, counts)

    def add_segment(self, segment: TextSegment, hits: dict[int, DocumentHit]) -> None:
        """Count every document, skipping only provable losers of all lexical ties.

        Equal counts and length yield identical BM25 and specificity for any
        future corpus statistics. Once a full window of earlier occurrences
        has the same literal flag too, no later one can enter any lexical
        list. Provider and semantic candidates are tracked independently.
        """
        self.length += segment.length
        pending: Counter[_Tie] = Counter()
        retained: set[int] = set()
        for code, hit in hits.items():
            count = segment.frequency[code]
            for word in hit.counts:
                self.frequency[word] += count
            # A bounded set of common groups suffices. Untracked groups take
            # the exact spill path. Commit counts only after this segment so
            # interleaved equal-scoring documents retain their original order.
            if len(hit.counts) <= 32:
                tie = (hit.literal, len(segment.documents[code]), tuple(sorted(hit.counts.items())))
                if self._ties[tie] >= _WINDOW:
                    continue
                if tie in self._ties or len(self._ties) + len(pending) < _MAX_TIE_GROUPS:
                    pending[tie] += count
            retained.add(code)
        self._ties.update(pending)
        if not retained:
            return
        for i, code in enumerate(segment.codes):
            if code in retained:
                hit = hits[code]
                match = hit.occurrence(segment.identities[i])
                self._store(segment.keys[i], match, len(segment.documents[code]), hit.counts)

    def _store(self, key: str, match: Match, length: int, counts: dict[str, int]) -> None:
        if len(self._buffer) < _WINDOW:
            self._buffer.append((key, match, length, counts))
            return
        if self._file is None:
            self._file = TemporaryFile(mode="w+t", encoding="utf-8")
        features = [(self.indices[word], value) for word, value in counts.items()]
        self._file.write(json.dumps((
            key, match.literal, match.phrase_length, match.identities, length, features,
        ), separators=(",", ":")) + "\n")

    def _rows(self) -> Iterator[_Row]:
        yield from self._buffer
        if self._file is not None:
            self._file.seek(0)
            for row in self._file:
                key, literal, phrase, identities, length, features = json.loads(row)
                counts = {self.words[i]: value for i, value in features}
                yield key, Match(set(counts), literal, phrase, tuple(identities)), length, counts

    def rank(
        self, count: int, matches: dict[str, Match], indexed: dict[str, None] | None,
    ) -> tuple[list[str], list[str], list[str], dict[str, float]]:
        """Use the same scoped corpus for BM25 and term evidence on merged reads."""
        weights = {w: log((count + 1) / df) for w, df in self.frequency.items()}
        idf = {w: log((count + 1) / (df + .5)) for w, df in self.frequency.items()}
        average = self.length / max(1, count)
        literal: list[str] = []
        terms: _Heap = []
        bm25: _Heap = []
        for order, (key, match, length, counts) in enumerate(self._rows()):
            if match.literal and len(literal) < _WINDOW:
                literal.append(key)
                matches[key] = match
            if counts:
                words = sorted(counts)
                _offer(terms, sum(weights[w] for w in words), order, key, match)
                if indexed is None:
                    norm = 1.2 * (.25 + .75 * length / average)
                    score = sum(idf[w] * counts[w] * 2.2 / (counts[w] + norm) for w in words)
                    _offer(bm25, score, order, key, match)
        self._buffer.clear()
        for heap in (terms, bm25):
            heap.sort(reverse=True)
            matches.update((key, match) for _, _, key, match in heap)
        indexed_ids = ([key for key in indexed if key in matches] if indexed is not None
                       else [entry[2] for entry in bm25[:500]])
        return literal, [entry[2] for entry in terms], indexed_ids, weights
