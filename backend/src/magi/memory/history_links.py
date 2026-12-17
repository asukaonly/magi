"""Query-independent labels and optional exact postings for governed direct links."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
import json
from sys import getsizeof
import zlib

from .history_signals import PHRASE_LENGTH, LinkInput, Pair, contains_phrase, is_phrase, match_pair, pair_ceiling
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event

# Bound substring checks per candidate. Overflow uses the full tokenizer.
_FRAGMENT_LIMIT = 64


@dataclass(slots=True)
class VectorCoverage:
    complete_at: tuple[object, ...] | None = None


def _fragments(title: str, words: set[str]) -> set[str] | None:
    """Return necessary substrings for a shared term or a phrase in either direction.

    The Latin suffix stemmer preserves the first two characters of every retained
    token. CJK tokens occur verbatim. A reverse phrase may cross the origin's token
    boundaries, but must include a four-character span containing non-ASCII text.
    """
    if len(words) > _FRAGMENT_LIMIT:
        return None
    fragments = {word[:2] if word.isascii() else word for word in words}
    if not title.isascii():
        if len(title) > PHRASE_LENGTH * _FRAGMENT_LIMIT:
            return None
        for i in range(len(title) - PHRASE_LENGTH + 1):
            part = title[i:i + PHRASE_LENGTH]
            if is_phrase(part):
                fragments.add(part)
                if len(fragments) > _FRAGMENT_LIMIT:
                    return None
    return fragments


def _direct_candidates(
    records: Iterable[LinkInput], origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
) -> list[tuple[LinkInput, int, bool]]:
    """Tokenize only rows that could satisfy at least one direct admission path."""
    fragments = _fragments(origin.title, words)
    phrases = tuple(filter(is_phrase, words))
    segments: dict[str, list[str]] = {}
    selected = []
    for row in records:
        if row.key == origin.key:
            continue
        independent = (row.key in links or (origin.ref and row.ref == origin.ref)
                       or abs(row.timestamp - origin.timestamp) <= 300)
        if fragments is not None and not independent and not any(map(row.title.__contains__, fragments)):
            continue
        record, terms = row.tokenize(segments)
        shared = len(terms & words)
        phrase = any(map(row.title.__contains__, phrases)) or contains_phrase(terms, origin.title)
        if independent or shared or phrase:
            selected.append((record, shared, phrase))
    return selected


@dataclass(frozen=True, slots=True, repr=False)
class PackedTerms:
    """Optional lexical evidence in occurrence order, with no duplicate labels or IDs."""

    payload: bytes

    @property
    def size(self) -> int:
        return getsizeof(self.payload) + 128

    @classmethod
    def build(cls, records: list[LinkInput]) -> PackedTerms:
        sizes = []
        postings: dict[str, list[int]] = {}
        segments: dict[str, list[str]] = {}
        for i, row in enumerate(records):
            _, terms = row.tokenize(segments)
            sizes.append(len(terms))
            for word in terms:
                postings.setdefault(word, []).append(i)
        return cls.pack(sizes, postings)

    @classmethod
    def pack(cls, sizes: list[int], postings: dict[str, list[int]]) -> PackedTerms:
        # A deterministic vocabulary order keeps compressed budgets reproducible.
        data = json.dumps((sizes, postings), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return cls(zlib.compress(data.encode("utf-8", "surrogatepass"), 1))

    def select(
        self, records: list[LinkInput], indices: Sequence[int], origin: LinkInput,
        words: set[str], links: dict[str, set[tuple[str, str]]],
    ) -> list[tuple[LinkInput, int, bool]]:
        """Expand only when there are contenders. Positions refer to the original block."""
        sizes, postings = json.loads(zlib.decompress(self.payload).decode("utf-8", "surrogatepass"))
        counts = [0] * len(records)
        for word in words:
            for i in postings.get(word, ()):
                counts[i] += 1
        phrases = tuple(filter(is_phrase, words))
        reverse = bytearray(len(counts))
        for word, positions in postings.items():
            if is_phrase(word) and word in origin.title:
                for i in positions:
                    reverse[i] = 1
        selected = []
        for i in indices:
            row = records[i]
            if row.key == origin.key:
                continue
            phrase = bool(reverse[i]) or any(term in row.title for term in phrases)
            if (counts[i] or phrase or row.key in links or (origin.ref and row.ref == origin.ref)
                    or abs(row.timestamp - origin.timestamp) <= 300):
                selected.append((row._replace(term_count=sizes[i]), counts[i], phrase))
        return selected


@dataclass(frozen=True, slots=True, repr=False)
class LinkBlock:
    """Keep no membership, visibility decisions, vectors or response data."""

    records: list[LinkInput]
    postings: PackedTerms | None
    children: HistoryChildren
    coverage: VectorCoverage = field(default_factory=VectorCoverage)

    @classmethod
    def project(
        cls, rows: list[Event], children: HistoryChildren, *, coverage: VectorCoverage | None = None,
    ) -> LinkBlock:
        """Keep a complete label projection even when no postings will be retained."""
        return cls([LinkInput.project(row) for row in rows], None, children, coverage or VectorCoverage())

    def indexed(self) -> LinkBlock:
        """Promote the entire projection without changing any active reader's view."""
        return self if self.postings is not None else replace(self, postings=PackedTerms.build(self.records))

    def contenders(
        self, origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
        scores: dict[str, float], floor: float,
    ) -> list[tuple[LinkInput, int, bool]]:
        """Only later occurrences compete here. A tie cannot displace an earlier hit."""
        indices = [
            i for i, row in enumerate(self.records)
            if pair_ceiling(origin, row, links, scores.get(row.key, 0.0)) > floor
        ]
        if not indices:
            return []
        if self.postings is not None:
            return self.postings.select(self.records, indices, origin, words, links)
        return _direct_candidates((self.records[i] for i in indices), origin, words, links)

    def candidates(
        self, origin: LinkInput, words: set[str], links: dict[str, set[tuple[str, str]]],
    ) -> list[tuple[LinkInput, int, bool]]:
        """Union every direct admission path. Reciprocal page clues use the full population."""
        if self.postings is None:
            return _direct_candidates(self.records, origin, words, links)
        return self.postings.select(self.records, range(len(self.records)), origin, words, links)


def score_candidates(
    origin: LinkInput, candidates: list[tuple[LinkInput, int, bool]],
    links: dict[str, set[tuple[str, str]]], rejected: set[tuple[str, str]], scores: dict[str, float],
) -> list[Pair]:
    """Scan order is the stable tiebreaker, independent of packing or work-unit size."""
    return [
        pair for row, shared, phrase in candidates
        if (pair := match_pair(origin, row, links, rejected, shared, phrase, scores.get(row.key, 0.0)))
    ]
