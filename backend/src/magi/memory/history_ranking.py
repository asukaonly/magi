"""Independent owner-search rankings and evidence for displaying originals."""

from __future__ import annotations

import re
from array import array
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import inf, log, sqrt

import numpy as np

from .history_lexical import DocumentHit, LexicalPool, Match
from .history_text import TextSegment, document_text, repeat_identities
from .hybrid_retrieval.answerability import extract_query_tokens
from .hybrid_retrieval.handler_base import rrf_fuse
from .personal_history import Event

Ranked = list[tuple[str, tuple[str, ...]]]
SemanticScores = Mapping[str, float] | Sequence[float] | np.ndarray
_VECTOR_WINDOW = 40
_CLUE_LIMIT = 5


@dataclass(frozen=True)
class SemanticThresholds:
    """Estimate separation within this encoder, query and authorized scope."""

    clue: float
    strong: float

    @classmethod
    def estimate(cls, population: array, leaders: dict[str, float], repeats: dict[str, str]) -> SemanticThresholds:
        # Partition a packed scalar buffer. Drop repeated leaders exactly once,
        # including ties, without sorting or allocating a Python float per event.
        scores = np.frombuffer(population, dtype=np.float64).copy()
        if repeats:
            split = len(scores) - len(leaders)
            scores.partition(split)
            scores = scores[:len(scores) - len(repeats)]
            scores[split:] = [value for key, value in leaders.items() if key not in repeats]
        if not len(scores):
            return cls(inf, inf)
        highest = float(scores.max())
        # In a narrow date window there may be no background population at all.
        # A close pair may be inspected, but cannot establish a strong match.
        if len(scores) < 10:
            if len(scores) > 2 and highest - float(scores.min()) < .02:
                return cls(inf, inf)
            return cls(max(.65, highest - .08), inf)
        mean = float(scores.mean())
        deviation = float(scores.std())
        # A tightly clustered model can have large absolute cosines even for
        # unrelated queries. Require a visible gap beyond its own upper tail.
        index = len(scores) - 1 - max(2, len(scores) // 100)
        scores.partition(index)
        background = float(scores[index])
        spread = max(deviation, .01)
        # A larger collection offers more chances for an accidental maximum.
        peak = max(3., sqrt(2 * log(len(scores))))
        if highest < max(mean + peak * spread, background + .75 * spread):
            return cls(inf, inf)
        return cls(
            max(0., mean + 2.5 * spread, background + .25 * spread, highest - 1.5 * spread),
            # Even an extreme outlier in a narrow distribution must close
            # substantial cosine headroom before it can stand on its own.
            max((1 + background) / 2, mean + 6 * spread, background + 2.5 * spread),
        )


def _repetitions(keys: list[str], matches: dict[str, Match]) -> dict[str, str]:
    first: dict[str, str] = {}
    repeats = {}
    for key in keys:
        for identity in matches[key].identities:
            if (original := first.setdefault(identity, key)) != key:
                repeats[key] = original
                break
    return repeats


def _diverse(candidates: Ranked, matches: dict[str, Match]) -> Ranked:
    """Keep the best hit, then cover recurring objects and new query terms."""
    repeats = _repetitions([key for key, _ in candidates], matches)
    # For a purely semantic query, retain the model's order across objects.
    recurring = set(repeats.values()) if candidates and matches[candidates[0][0]].tokens else set()
    covered: set[str] = set()
    leaders: Ranked = []
    others: Ranked = []
    deferred: Ranked = []
    for hit in candidates:
        key, _ = hit
        if key in repeats:
            deferred.append(hit)
        elif not leaders or key in recurring or matches[key].tokens - covered:
            leaders.append(hit)
            covered.update(matches[key].tokens)
        else:
            others.append(hit)
    # Preserve the best reciprocal rank. Repeat visits can affect ordering
    # among approved matches but never supply evidence for a new candidate.
    if leaders:
        leaders[1:] = sorted(leaders[1:], key=lambda hit: hit[0] not in recurring)
    return leaders + others + deferred


class HistoryRanking:
    """Accumulate scoped statistics across pages without retaining original text or vectors."""

    def __init__(self, query: str, indexed: list[str] | None) -> None:
        self.text = query.casefold().strip()
        ordered = [
            word for word in extract_query_tokens(self.text, stem_latin=False)
            if len(word) > 1 and not word.isdecimal()
        ]
        self.tokens = set(ordered)
        self.latin = [
            re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")
            for word in sorted(self.tokens) if word.isascii()
        ]
        self.other = [word for word in self.tokens if not word.isascii()]
        self.phrases = [
            (a, b, re.compile(re.escape(a) + r"[\W_]*" + re.escape(b)))
            for a, b in pairwise(ordered) if a != b
        ]
        self.pool = LexicalPool(self.tokens)
        self.indexed = dict.fromkeys(indexed) if indexed is not None else None
        self.count = 0
        self.matches: dict[str, Match] = {}
        self.neighbors: dict[str, float] = {}
        self.background = array("d")

    def close(self) -> None:
        self.pool.close()

    def _score(self, keys: Sequence[str], semantic: SemanticScores) -> set[int]:
        """Retain the entire background in occurrence order and the stable global leaders."""
        if isinstance(semantic, Mapping):
            values = np.fromiter((semantic.get(key, np.nan) for key in keys), dtype=np.float64)
        else:
            values = np.asarray(semantic, dtype=np.float64)
        if values.shape != (len(keys),):
            raise ValueError("Expected one semantic score per original")
        self.count += len(keys)
        valid = np.flatnonzero(np.isfinite(values))
        self.background.frombytes(values[valid].tobytes())
        best = valid[np.argsort(-values[valid], kind="stable")[:_VECTOR_WINDOW]]
        scores = dict(self.neighbors)
        scores.update((keys[i], float(values[i])) for i in best)
        leaders = sorted(scores, key=scores.__getitem__, reverse=True)[:_VECTOR_WINDOW]
        self.neighbors = {key: scores[key] for key in leaders}
        for key in scores:
            if key not in self.neighbors and not (self.indexed and key in self.indexed):
                self.matches.pop(key, None)
        keep = {int(i) for i in best if keys[i] in self.neighbors}
        if self.indexed:
            keep.update(i for i, key in enumerate(keys) if key in self.indexed)
        return keep

    def _analyze(self, document: str) -> DocumentHit | None:
        counts = Counter(match.group() for expression in self.latin for match in expression.finditer(document))
        counts.update({word: document.count(word) for word in self.other if word in document})
        literal = bool(self.text) and self.text in document
        if not counts and not literal:
            return None
        length = max((len(a) + len(b) for a, b, pattern in self.phrases
                      if a in counts and b in counts and pattern.search(document)), default=0)
        return DocumentHit(counts, literal, length)

    def add(self, rows: list[Event], semantic: SemanticScores) -> None:
        """Score a direct scan or a not-yet-indexed tail with the same feature semantics."""
        keep = self._score([row["event_id"] for row in rows], semantic)
        for i, event in enumerate(rows):
            key = event["event_id"]
            document = document_text(event)
            self.pool.length += len(document)
            hit = self._analyze(document)
            if hit:
                match = hit.occurrence(repeat_identities(event))
                self.pool.add(key, match, len(document), hit.counts)
                if i in keep:
                    self.matches[key] = match
            elif i in keep:
                self.matches[key] = Match(set(), False, 0, repeat_identities(event))

    def add_segment(self, segment: TextSegment, semantic: SemanticScores) -> None:
        """Score one eligible indexed batch. Dense scores use NaN for missing originals."""
        keep = self._score(segment.keys, semantic)
        hits = {
            code: hit for code in segment.candidates((self.text, *self.tokens))
            if (hit := self._analyze(segment.documents[code])) is not None
        }
        for i in keep:
            hit = hits.get(segment.codes[i])
            identities = segment.identities[i]
            self.matches[segment.keys[i]] = (
                hit.occurrence(identities) if hit else Match(set(), False, 0, identities)
            )
        self.pool.add_segment(segment, hits)

    def finish(self) -> Ranked:
        """Fuse independent rankings only after every allowed page has contributed."""
        if not self.text:
            return []
        try:
            literal, terms, bm25, weights = self.pool.rank(self.count, self.matches, self.indexed)
        finally:
            self.close()
        threshold = 2 * log(min(100, (self.count + 1) / 2))
        vectors = list(self.neighbors)
        fused = rrf_fuse([literal, terms, bm25, vectors], [2., 1., .65, 1.35], k=10)
        repeats = _repetitions(vectors, self.matches)
        tail = SemanticThresholds.estimate(self.background, self.neighbors, repeats)
        direct: Ranked = []
        clues: Ranked = []
        for key, _ in fused:
            match = self.matches[key]
            exact = match.literal or bool(match.tokens and (
                len(self.tokens) == 1 or (len(self.tokens) < 4 and len(match.tokens) >= 2)
                or (match.phrase_length and (match.phrase_length >= 5 or sum(weights[w] for w in sorted(match.tokens)) >= threshold))
            ))
            score = self.neighbors.get(key, -inf)
            similar = score >= tail.clue
            if not exact and not similar:
                continue
            reasons: tuple[str, ...] = ("terms",) if exact or match.tokens else ()
            if similar:
                reasons += ("semantic",)
            if exact or score >= tail.strong:
                direct.append((key, reasons))
            else:
                clues.append((key, (*reasons, "possible")))
        return _diverse(direct, self.matches) + _diverse(clues, self.matches)[:_CLUE_LIMIT]


def rank(rows: list[Event], query: str, indexed: list[str], semantic: dict[str, float]) -> Ranked:
    """Rank one complete in-memory scope."""
    ranking = HistoryRanking(query, indexed)
    ranking.add(rows, semantic)
    return ranking.finish()
