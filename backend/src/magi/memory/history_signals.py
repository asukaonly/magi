"""Comparable signals for authorized history. Similarity does not establish membership."""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import re
import sqlite3
from typing import Any, NamedTuple
import unicodedata

import numpy as np

from ..core.persistence_errors import PersistenceUnavailableError
from ..core.sqlite import sqlite_connection_async
from ..events.source_titles import compact_source_title
from .embedding.local_cosine import normalize_rows, query_scores
from .embedding.ports import LocalVector
from .history_objects import is_page, object_ref, page_scope
from .source_recall import recall_profile
from .hybrid_retrieval.answerability import extract_query_tokens
from .l1.embeddings.search import HistoryVectorSession
from .l2.experiences.authority import experience_cards
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, PersonalHistory, _title

Pair = tuple[str, str, tuple[str, ...], float]
Vectors = dict[str, list[LocalVector]]
NEIGHBOR_LIMIT = 24
PHRASE_LENGTH = 4
ESTABLISHED = frozenset({"object", "experience"})


def terms(text: str, segments: dict[str, list[str]] | None = None) -> set[str]:
    """Use the same language-independent and CJK tokens as recall."""
    return {word for word in extract_query_tokens(text, segments=segments) if len(word) > 1 and not word.isdecimal()}


def label(event: Event) -> str:
    return compact_source_title(_title(event) or event["content"][:320], event["source"]).casefold()


def _content_title(title: str, page: bool) -> str:
    if page:
        # Search engines and site templates append the same suffix to unrelated pages.
        title = re.split(r"\s+[|·–—-]\s+|[_|｜]", title, maxsplit=1)[0]
    return title


def content_terms(event: Event) -> set[str]:
    return _words(_content_title(label(event), is_page(event)))


def _words(title: str, segments: dict[str, list[str]] | None = None) -> set[str]:
    words = terms(title, segments)
    # Keep multi-script names intact even if segmentation split them into single characters.
    words.update(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]{3,}", title))
    return words


async def memberships(history: PersonalHistory, ids: list[str]) -> dict[str, set[tuple[str, str]]]:
    """Use direct active memberships only. A shared time span is not membership."""
    result: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for offset in range(0, len(ids), 500):
        links = await history.memory.l1.get_event_entity_ids(ids[offset:offset + 500])
        for key, entities in links.items():
            result[key].update(("entity", value) for value in entities if value and value != f"user:{history.user_id}")
    if not getattr(history.memory.l2, "db_path", None) or not ids:
        return result
    async with sqlite_connection_async(history.memory.l2.db_path, profile="readonly") as db:
        rows = await db.execute_fetchall(
            """SELECT episode_id,event_id FROM episode_events JOIN episodes USING(episode_id)
               WHERE event_id IN (SELECT value FROM json_each(?)) AND status='active'
                 AND membership_role!='excluded'""", (json.dumps(ids),),
        )
    for episode, key in rows:
        result[key].add(("episode", episode))
    allowed = set(ids)
    for card in await experience_cards(history, event_ids=ids):
        if allowed.issuperset(card["source_event_ids"]):
            for key in card["source_event_ids"]:
                result[key].add(("experience", card["experience_id"]))
    return result


async def read_vectors(
    history: PersonalHistory, events: list[Event], query: str = "", *, session: HistoryVectorSession | None = None,
) -> tuple[Vectors, list[float] | None, str]:
    try:
        vectors, encoded = await history.memory.l1.history_vectors(events, query=query, session=session)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
        return {}, None, "unavailable"
    if not vectors or (query and not encoded):
        return {}, None, "unavailable"
    complete = all(
        row["event_id"] in vectors and (row.get("archived") or len(vectors[row["event_id"]]) == row.get("embedding_chunk_count"))
        for row in events
    )
    return vectors, encoded, "available" if complete else "partial"


@dataclass
class Similarities:
    """One normalized matrix for a bounded scope. Reduce by best matching chunk."""
    chunks: Any
    spans: dict[str, tuple[int, int]]

    @classmethod
    def build(cls, vectors: Vectors) -> Similarities:
        rows: list[LocalVector] = []
        spans = {}
        for key, blocks in vectors.items():
            if blocks:
                spans[key] = len(rows), len(rows) + len(blocks)
                rows.extend(blocks)
        matrix = np.asarray(rows, dtype=np.float32)
        if rows:
            normalize_rows(matrix)
        return cls(matrix, spans)

    def scores(self, anchor: str = "", *, query: list[float] | None = None) -> dict[str, float]:
        if not self.spans:
            return {}
        if query:
            values = query_scores(self.chunks, query)
        elif anchor in self.spans:
            start, end = self.spans[anchor]
            # A long anchor must not allocate the entire pairwise product.
            values = np.full(len(self.chunks), -np.inf, dtype=np.float32)
            for offset in range(start, end, 64):
                block = self.chunks[offset:min(offset + 64, end)]
                np.maximum(values, (self.chunks @ block.T).max(axis=1), out=values)
        else:
            return {}
        scores = np.maximum.reduceat(values, [span[0] for span in self.spans.values()])
        return dict(zip(self.spans, scores.tolist(), strict=True))


def _reading_page(row: Event) -> tuple[str, str, str, str] | None:
    """Restrict cross-script comparison to titled pages in one browser profile."""
    scope = page_scope(row)
    if (not scope or recall_profile(row).get("relation") != "reading"
            or not _title(row) or not object_ref(row)):
        return None
    scripts = Counter(
        unicodedata.name(char, "").partition(" ")[0]
        for char in _content_title(label(row), True) if char.isalpha()
    )
    if not scripts:
        return None
    script, count = scripts.most_common(1)[0]
    if not script or count < 3 or count * 2 <= sum(scripts.values()):
        return None
    return (*scope, script)


def _neighbor_cutoff(values: np.ndarray) -> float:
    """Compare a pair with the same median and leading tail in each direction."""
    if len(values) < 16:
        return float("inf")
    limit = min(NEIGHBOR_LIMIT, 1 + len(values) // 100)
    median, last = (len(values) - 1) // 2, len(values) - 1 - limit
    ordered = np.partition(values, [median, last])
    baseline = max(0.0, float(ordered[median]))
    return max(float(ordered[last]), baseline + max(0.01, (1 - baseline) * 0.4))


def _leading_neighbors(scores: dict[str, float], anchor: str) -> set[str]:
    """Require a small leading tail, separated even on high-background indexes."""
    others = {key: score for key, score in scores.items() if key != anchor}
    cutoff = _neighbor_cutoff(np.fromiter(others.values(), dtype=np.float64))
    return {key for key, score in others.items() if score > cutoff}


def _cross_script_neighbors(
    anchor: str, by_id: dict[str, Event], scores: dict[str, float], vectors: Similarities,
) -> set[str]:
    """An explicit lookup may suggest reciprocal neighbors, never equivalence."""
    left = _reading_page(by_id[anchor])
    if left is None:
        return set()
    peers = set()
    for key in _leading_neighbors(scores, anchor):
        if key not in by_id:
            continue
        right = _reading_page(by_id[key])
        if not right or left[:3] != right[:3] or left[3] == right[3]:
            continue
        if anchor in _leading_neighbors(vectors.scores(key), key):
            peers.add(key)
    return peers


class LinkInput(NamedTuple):
    """Scope-independent evidence, without raw metadata, membership or decisions."""

    key: str
    timestamp: float
    title: str
    ref: tuple[str, str] | None
    distinct_source: str | None
    page: bool
    term_count: int

    @classmethod
    def project(cls, event: Event) -> LinkInput:
        """Collect all inputs needed for later tokenization without keeping the event."""
        source = event["source"] if recall_profile(event).get("relation") == "distinct" else None
        return cls(
            event["event_id"], event["timestamp"], label(event), object_ref(event), source, is_page(event), 0,
        )

    def tokenize(self, segments: dict[str, list[str]] | None = None) -> tuple[LinkInput, set[str]]:
        words = _words(_content_title(self.title, self.page), segments)
        return self._replace(term_count=len(words)), words


def describe(event: Event, segments: dict[str, list[str]] | None = None) -> tuple[LinkInput, set[str]]:
    return LinkInput.project(event).tokenize(segments)


def is_phrase(word: str) -> bool:
    return len(word) >= PHRASE_LENGTH and not word.isascii()


def contains_phrase(words: set[str], title: str) -> bool:
    return any(is_phrase(word) and word in title for word in words)


def _relations(a: LinkInput, b: LinkInput, links: dict[str, set[tuple[str, str]]]) -> set[str]:
    reasons: set[str] = set()
    if a.key in links and b.key in links:
        # A website entity identifies the host, not the subject of two pages.
        reasons = {
            kind for kind, value in links[a.key] & links[b.key]
            if kind != "entity" or not value.startswith("site:")
        }
    if a.ref and a.ref == b.ref:
        reasons.add("object")
    return reasons


def _score(reasons: set[str], similar: float, *, phrase: bool, strong_terms: bool) -> float:
    return max(
        1.0 if "object" in reasons else 0.0,
        0.98 if "experience" in reasons else 0.0,
        0.86 if "episode" in reasons else 0.0,
        0.82 if phrase else 0.0,
        0.80 if strong_terms else 0.0,
        min(similar, 0.96),
    )


def pair_ceiling(
    a: LinkInput, b: LinkInput, links: dict[str, set[tuple[str, str]]], similar: float,
) -> float:
    """Grant every possible term bonus before tokenization, ignoring vetoes."""
    phrase = not a.title.isascii() and not b.title.isascii()
    return _score(_relations(a, b, links), similar, phrase=phrase, strong_terms=True)


def match_pair(
    a: LinkInput, b: LinkInput, links: dict[str, set[tuple[str, str]]],
    unrelated: set[tuple[str, str]] | None, shared: int, phrase: bool, similar: float,
    peer: bool = False,
) -> Pair | None:
    """Use the same evidence, feedback and scores for streaming and bounded reviews."""
    reasons = _relations(a, b, links)
    if unrelated and ESTABLISHED.isdisjoint(reasons) and (
        (a.key, b.key) in unrelated or (b.key, a.key) in unrelated
    ):
        return None
    if (a.distinct_source is not None and a.distinct_source == b.distinct_source
            and a.ref != b.ref and not reasons.intersection({"experience", "episode"})):
        return None
    nearby = abs(a.timestamp - b.timestamp) <= 300
    overlap = shared / max(1, min(a.term_count, b.term_count))
    lexical = phrase or (shared >= 2 and overlap >= 0.4)
    supported = (nearby and bool(shared)) if a.page and b.page else (bool(shared) or nearby)
    if not (reasons.intersection({"object", "experience", "episode"})
            or (lexical and (nearby or similar >= 0.72 or overlap >= 0.65 or phrase))
            or ("entity" in reasons and (shared or similar >= 0.75))
            or (similar >= 0.91 and supported)):
        if not peer:
            return None
        reasons.add("possible")
    if shared or phrase:
        reasons.add("terms")
    if similar >= 0.72 or peer:
        reasons.add("semantic")
    if nearby:
        reasons.add("nearby")
    score = _score(reasons, similar, phrase=phrase, strong_terms=lexical and overlap >= 0.65)
    return a.key, b.key, tuple(sorted(reasons)), score


def linked_pairs(
    events: list[Event], links: dict[str, set[tuple[str, str]]], vectors: Similarities,
    *, anchors: list[str] | None = None,
    unrelated: set[tuple[str, str]] | None = None,
    explicit_anchor: bool = False,
) -> list[Pair]:
    """Compare direct edges only. Never close a graph transitively or link by time alone."""
    by_id = {row["event_id"]: row for row in events}
    records = {key: describe(row) for key, row in by_id.items()}
    pairs = []
    keys = list(by_id)
    # A single BLAS operation for small review windows avoids a matrix multiply per event.
    matrix = (vectors.chunks @ vectors.chunks.T
              if anchors is None and 0 < len(vectors.chunks) <= 800 else None)
    for index, left in enumerate(keys if anchors is None else anchors):
        if matrix is not None and left in vectors.spans:
            start, end = vectors.spans[left]
            values = matrix[start:end].max(axis=0)
            reduced = np.maximum.reduceat(values, [v[0] for v in vectors.spans.values()])
            scores = dict(zip(vectors.spans, reduced.tolist(), strict=True))
        else:
            scores = vectors.scores(left)
        peers = (
            _cross_script_neighbors(left, by_id, scores, vectors)
            if explicit_anchor and anchors == [left] and scores else set()
        )
        for right in (keys[index + 1:] if anchors is None else keys):
            if left == right:
                continue
            a, terms_a = records[left]
            b, terms_b = records[right]
            phrase = contains_phrase(terms_a, b.title) or contains_phrase(terms_b, a.title)
            edge = match_pair(
                a, b, links, unrelated, len(terms_a & terms_b), phrase,
                scores.get(right, 0.0), right in peers,
            )
            if edge:
                pairs.append(edge)
    return sorted(pairs, key=lambda pair: -pair[3])


async def related_pairs(history: PersonalHistory, events: list[Event]) -> list[Pair]:
    """Return pair evidence for a bounded, pre-authorized review sample."""
    if len(events) > 500:
        raise ValueError("Review sample exceeds the pair comparison budget")
    rows = [row for row in events if row.get("correction_status") == "uncorrected" and history.allowed(row)]
    if len(rows) < 2:
        return []
    ids = [row["event_id"] for row in rows]
    links = await memberships(history, ids)
    vectors, _, _ = await read_vectors(history, rows)
    path = getattr(history.memory.l2, "db_path", None)
    unrelated = await OrganizationStore(path, history.user_id).unrelated_pairs(ids) if path else set()
    return await asyncio.to_thread(linked_pairs, rows, links, Similarities.build(vectors), unrelated=unrelated)
