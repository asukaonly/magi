"""Independent owner-search rankings and evidence for displaying originals."""

from __future__ import annotations

import re
from array import array
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from math import inf, isfinite, log, sqrt

from ..events.source_activity_snapshot import activity_snapshot_from_metadata
from .history_objects import BROWSERS, object_ref
from .history_signals import label
from .hybrid_retrieval.answerability import extract_query_tokens
from .hybrid_retrieval.handler_base import rrf_fuse
from .personal_history import Event, _title

Ranked = list[tuple[str, tuple[str, ...]]]
_VECTOR_WINDOW = 40
_CLUE_LIMIT = 5


@dataclass(frozen=True)
class SemanticThresholds:
    """Estimate separation within this encoder, query and authorized scope."""

    clue: float
    strong: float

    @classmethod
    def estimate(cls, scores: list[float]) -> SemanticThresholds:
        if not scores:
            return cls(inf, inf)
        # In a narrow date window there may be no background population at all.
        # A close pair may be inspected, but cannot establish a strong match.
        if len(scores) < 10:
            if len(scores) > 2 and scores[0] - scores[-1] < .02:
                return cls(inf, inf)
            return cls(max(.65, scores[0] - .08), inf)
        mean = sum(scores) / len(scores)
        deviation = sqrt(sum((score - mean) ** 2 for score in scores) / len(scores))
        # A tightly clustered model can have large absolute cosines even for
        # unrelated queries. Require a visible gap beyond its own upper tail.
        background = scores[max(2, len(scores) // 100)]
        spread = max(deviation, .01)
        # A larger collection offers more chances for an accidental maximum.
        peak = max(3., sqrt(2 * log(len(scores))))
        if scores[0] < max(mean + peak * spread, background + .75 * spread):
            return cls(inf, inf)
        return cls(
            max(0., mean + 2.5 * spread, background + .25 * spread, scores[0] - 1.5 * spread),
            # Even an extreme outlier in a narrow distribution must close
            # substantial cosine headroom before it can stand on its own.
            max((1 + background) / 2, mean + 6 * spread, background + 2.5 * spread),
        )


@dataclass(slots=True)
class _Match:
    tokens: set[str]
    literal: bool
    phrase_length: int
    identities: tuple[tuple[str, ...], ...]


def _identities(event: Event) -> tuple[tuple[str, ...], ...]:
    """Group repeat visits without keeping the original body or URL."""
    ref = object_ref(event)
    identities: list[tuple[str, ...]] = [ref] if ref else []
    if event["source"] in BROWSERS and (title := label(event)):
        metadata = event.get("metadata_json") or {}
        provenance = activity_snapshot_from_metadata(metadata).get("provenance") or {}
        profile = provenance.get("profile") if isinstance(provenance, dict) else None
        identities.append((event["source"], str(metadata.get("source_connection_id") or ""), str(profile or ""), title))
    return tuple(identities)


def _repetitions(keys: list[str], matches: dict[str, _Match]) -> dict[str, str]:
    first: dict[tuple[str, ...], str] = {}
    repeats = {}
    for key in keys:
        for identity in matches[key].identities:
            if (original := first.setdefault(identity, key)) != key:
                repeats[key] = original
                break
    return repeats


def _diverse(candidates: Ranked, matches: dict[str, _Match]) -> Ranked:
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

    def __init__(self, query: str, indexed: list[str]) -> None:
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
        self.indexed = dict.fromkeys(indexed)
        self.count = 0
        self.matches: dict[str, _Match] = {}
        self.neighbors: dict[str, float] = {}
        self.background = array("d")

    def add(self, rows: list[Event], semantic: dict[str, float]) -> None:
        """Keep exact term evidence and one scalar per scored original, including the long tail."""
        self.count += len(rows)
        scores = dict(self.neighbors)
        for event in rows:
            key = event["event_id"]
            score = semantic.get(key)
            if score is not None and isfinite(score):
                self.background.append(score)
                scores[key] = score
        leaders = sorted(scores, key=scores.__getitem__, reverse=True)[:_VECTOR_WINDOW]
        self.neighbors = {key: scores[key] for key in leaders}
        for key in scores:
            if key not in self.neighbors and key in self.matches:
                item = self.matches[key]
                if not item.tokens and not item.literal and key not in self.indexed:
                    del self.matches[key]
        for event in rows:
            key = event["event_id"]
            document = (_title(event) + "\n" + event["content"]).casefold()
            hits = {word for word in self.other if word in document}
            hits.update(match.group() for expression in self.latin for match in expression.finditer(document))
            literal = self.text in document
            if not (hits or literal or key in self.neighbors or key in self.indexed):
                continue
            length = max((len(a) + len(b) for a, b, pattern in self.phrases
                          if a in hits and b in hits and pattern.search(document)), default=0)
            self.matches[key] = _Match(hits, literal, length, _identities(event))

    def finish(self) -> Ranked:
        """Fuse independent rankings only after every allowed page has contributed."""
        if not self.text:
            return []
        frequency = Counter(token for item in self.matches.values() for token in item.tokens)
        weight = {word: log((self.count + 1) / count) for word, count in frequency.items()}
        evidence = {key: sum(weight[w] for w in sorted(item.tokens))
                    for key, item in self.matches.items() if item.tokens}
        threshold = 2 * log(min(100, (self.count + 1) / 2))
        literal = [key for key, item in self.matches.items() if item.literal]
        terms = sorted(evidence, key=evidence.__getitem__, reverse=True)
        bm25 = [key for key in self.indexed if key in self.matches]
        vectors = list(self.neighbors)
        fused = rrf_fuse([literal, terms, bm25, vectors], [2., 1., .65, 1.35], k=10)
        repeats = _repetitions(vectors, self.matches)
        # The first scores are exactly the leading neighbors, including ties.
        # Remove repeated leaders once. Lower-ranked samples remain in the population.
        background = sorted(self.background, reverse=True)
        background[:len(vectors)] = [self.neighbors[k] for k in vectors if k not in repeats]
        tail = SemanticThresholds.estimate(background)
        direct: Ranked = []
        clues: Ranked = []
        for key, _ in fused:
            match = self.matches[key]
            exact = match.literal or bool(match.tokens and (
                len(self.tokens) == 1 or (len(self.tokens) < 4 and len(match.tokens) >= 2)
                or (match.phrase_length and (match.phrase_length >= 5 or evidence[key] >= threshold))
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
