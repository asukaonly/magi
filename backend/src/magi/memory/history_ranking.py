"""Independent owner-search rankings and evidence for displaying originals."""

from __future__ import annotations

import re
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
class _Tail:
    """Estimate separation within this encoder, query and authorized scope."""

    clue: float
    strong: float

    @classmethod
    def estimate(cls, scores: list[float]) -> _Tail:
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


@dataclass
class _Words:
    literal: set[str]
    hits: dict[str, set[str]]
    order: list[str]
    distinctive: set[str]


def _match_words(rows: list[Event], query: str) -> _Words:
    text = query.casefold()
    ordered = [word for word in extract_query_tokens(text, stem_latin=False) if len(word) > 1 and not word.isdecimal()]
    tokens = set(ordered)
    documents = {row["event_id"]: (_title(row) + "\n" + row["content"]).casefold() for row in rows}
    latin = [re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")
             for word in sorted(tokens) if word.isascii()]
    other = [word for word in tokens if not word.isascii()]
    hits = {key: ({word for word in other if word in value}
                  | {match.group() for expression in latin if (match := expression.search(value))})
            for key, value in documents.items()}
    frequency = Counter(token for words in hits.values() for token in words)
    weight = {word: log((len(rows) + 1) / count) for word, count in frequency.items()}
    literal = {key for key, value in documents.items() if text in value}
    threshold = 2 * log(min(100, (len(rows) + 1) / 2))
    phrases = [(a, b, re.compile(re.escape(a) + r"[\W_]*" + re.escape(b)))
               for a, b in pairwise(ordered) if a != b]
    evidence = {key: sum(weight[w] for w in sorted(words)) for key, words in hits.items() if words}
    distinctive = {
        key for key, score in evidence.items()
        if len(tokens) == 1 or (len(tokens) < 4 and len(hits[key]) >= 2) or any(
            a in hits[key] and b in hits[key] and pattern.search(documents[key])
            and (len(a) + len(b) >= 5 or score >= threshold) for a, b, pattern in phrases
        )
    }
    return _Words(literal, hits, sorted(evidence, key=lambda key: -evidence[key]), distinctive)


def _repetitions(keys: list[str], events: dict[str, Event]) -> dict[str, str]:
    """Identify repeated results for display only. Never merge originals."""
    first: dict[tuple[str, ...], str] = {}
    repeats = {}
    for key in keys:
        event = events[key]
        ref = object_ref(event)
        if ref and (original := first.setdefault(ref, key)) != key:
            repeats[key] = original
            continue
        # Different navigation URLs can show the same title in one profile.
        if event["source"] in BROWSERS and (title := label(event)):
            metadata = event.get("metadata_json") or {}
            provenance = activity_snapshot_from_metadata(metadata).get("provenance") or {}
            profile = provenance.get("profile") if isinstance(provenance, dict) else None
            group = (event["source"], str(metadata.get("source_connection_id") or ""), str(profile or ""), title)
            if (original := first.setdefault(group, key)) != key:
                repeats[key] = original
    return repeats


def _diverse(candidates: Ranked, events: dict[str, Event], words: _Words) -> Ranked:
    """Keep the best hit, then cover recurring objects and new query terms."""
    repeats = _repetitions([key for key, _ in candidates], events)
    # For a purely semantic query, retain the model's order across objects.
    recurring = set(repeats.values()) if candidates and words.hits[candidates[0][0]] else set()
    covered: set[str] = set()
    leaders: Ranked = []
    others: Ranked = []
    deferred: Ranked = []
    for hit in candidates:
        key, _ = hit
        if key in repeats:
            deferred.append(hit)
        elif not leaders or key in recurring or words.hits[key] - covered:
            leaders.append(hit)
            covered.update(words.hits[key])
        else:
            others.append(hit)
    # Preserve the best reciprocal rank. Repeat visits can affect ordering
    # among approved matches but never supply evidence for a new candidate.
    if leaders:
        leaders[1:] = sorted(leaders[1:], key=lambda hit: hit[0] not in recurring)
    return leaders + others + deferred


def rank(rows: list[Event], query: str, indexed: list[str], semantic: dict[str, float]) -> Ranked:
    """Fuse ranks before assessing evidence. A rank alone is never proof."""
    if not query.strip():
        return []
    words = _match_words(rows, query)
    ids = words.hits.keys()
    literal = [key for key in ids if key in words.literal]
    bm25 = list(dict.fromkeys(key for key in indexed if key in ids))
    scores = {key: semantic[key] for key in ids if key in semantic and isfinite(semantic[key])}
    ordered = sorted(scores, key=lambda key: -scores[key])
    vectors = ordered[:_VECTOR_WINDOW]
    fused = rrf_fuse([literal, words.order, bm25, vectors], [2., 1., .65, 1.35], k=10)
    events = {row["event_id"]: row for row in rows}
    # Repeated visits near the top must not become their own background.
    repeats = _repetitions(vectors, events)
    tail = _Tail.estimate([scores[key] for key in ordered if key not in repeats])
    plausible = {key for key in vectors if scores[key] >= tail.clue}
    direct: Ranked = []
    clues: Ranked = []
    for key, _ in fused:
        exact = key in words.literal or key in words.distinctive
        similar = key in plausible
        if not exact and not similar:
            continue
        reasons: tuple[str, ...] = ("terms",) if exact or words.hits[key] else ()
        if similar:
            reasons += ("semantic",)
        if exact or scores[key] >= tail.strong:
            direct.append((key, reasons))
        else:
            clues.append((key, (*reasons, "possible")))
    return _diverse(direct, events, words) + _diverse(clues, events, words)[:_CLUE_LIMIT]
