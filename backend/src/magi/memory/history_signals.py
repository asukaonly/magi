"""Comparable signals for authorized history. Similarity does not establish membership."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
import json
import re
import sqlite3
from typing import Any

import numpy as np

from ..core.persistence_errors import PersistenceUnavailableError
from ..core.sqlite import sqlite_connection_async
from ..events.source_titles import compact_source_title
from .history_objects import object_ref
from .hybrid_retrieval.answerability import extract_query_tokens
from .l2.experiences.authority import experience_cards
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, PersonalHistory, _title

Pair = tuple[str, str, tuple[str, ...], float]
Vectors = dict[str, list[list[float]]]
ESTABLISHED = frozenset({"object", "experience"})


def terms(text: str) -> set[str]:
    """Use the same language-independent and CJK tokens as recall."""
    return {word for word in extract_query_tokens(text) if len(word) > 1 and not word.isdecimal()}


def label(event: Event) -> str:
    return compact_source_title(_title(event) or event["content"][:320], event["source"]).casefold()


def content_terms(event: Event) -> set[str]:
    title = label(event)
    if event["source"].endswith("_history"):
        # Search engines and site templates append the same suffix to unrelated pages.
        title = re.split(r"\s+[|·–—-]\s+|[_|｜]", title, maxsplit=1)[0]
    words = terms(title)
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
    history: PersonalHistory, events: list[Event], query: str = "",
) -> tuple[Vectors, list[float] | None, str]:
    try:
        vectors, encoded = await history.memory.l1.history_vectors(events, query=query)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
        return {}, None, "unavailable"
    if not vectors or (query and not encoded):
        return {}, None, "unavailable"
    complete = all(
        row["event_id"] in vectors and len(vectors[row["event_id"]]) == row.get("embedding_chunk_count")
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
        rows: list[list[float]] = []
        spans = {}
        for key, blocks in vectors.items():
            if blocks:
                spans[key] = len(rows), len(rows) + len(blocks)
                rows.extend(blocks)
        matrix = np.asarray(rows, dtype=np.float32)
        if rows:
            matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)
        return cls(matrix, spans)

    def scores(self, anchor: str = "", *, query: list[float] | None = None) -> dict[str, float]:
        if not self.spans:
            return {}
        if query:
            vector = np.asarray(query, dtype=np.float32)
            values = self.chunks @ (vector / max(float(np.linalg.norm(vector)), 1e-9))
        elif anchor in self.spans:
            start, end = self.spans[anchor]
            values = (self.chunks @ self.chunks[start:end].T).max(axis=1)
        else:
            return {}
        scores = np.maximum.reduceat(values, [span[0] for span in self.spans.values()])
        return dict(zip(self.spans, scores.tolist(), strict=True))


def linked_pairs(
    events: list[Event], links: dict[str, set[tuple[str, str]]], vectors: Similarities,
    *, anchors: list[str] | None = None,
    unrelated: set[tuple[str, str]] | None = None,
) -> list[Pair]:
    """Compare direct edges only. Never close a graph transitively or link by time alone."""
    by_id = {row["event_id"]: row for row in events}
    objects = {key: object_ref(row) for key, row in by_id.items()}
    words = {key: content_terms(row) for key, row in by_id.items()}
    titles = {key: label(row) for key, row in by_id.items()}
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
        for right in (keys[index + 1:] if anchors is None else keys):
            if left == right:
                continue
            reasons = {kind for kind, _ in links.get(left, set()) & links.get(right, set())}
            if objects[left] and objects[left] == objects[right]:
                reasons.add("object")
            if unrelated and ESTABLISHED.isdisjoint(reasons) and (
                (left, right) in unrelated or (right, left) in unrelated
            ):
                continue
            shared = words[left] & words[right]
            overlap = len(shared) / max(1, min(len(words[left]), len(words[right])))
            similar = scores.get(right, 0.0)
            nearby = abs(by_id[left]["timestamp"] - by_id[right]["timestamp"]) <= 300
            distinct_tracks = (
                by_id[left]["source"] == by_id[right]["source"] == "netease_music"
                and objects[left] != objects[right]
            )
            if distinct_tracks and not reasons.intersection({"experience", "episode"}):
                continue
            # A common page template, a shared artist or a busy minute is not evidence.
            phrase = any(len(word) >= 4 and word in titles[right] for word in words[left] if not word.isascii())
            phrase |= any(len(word) >= 4 and word in titles[left] for word in words[right] if not word.isascii())
            lexical = phrase or (len(shared) >= 2 and overlap >= 0.4)
            if not (reasons.intersection({"object", "experience", "episode"})
                    or (lexical and (nearby or similar >= 0.72 or overlap >= 0.65 or phrase))
                    or ("entity" in reasons and (shared or similar >= 0.75))
                    or (similar >= 0.91 and (shared or nearby))):
                continue
            if shared or phrase:
                reasons.add("terms")
            if similar >= 0.72:
                reasons.add("semantic")
            if nearby:
                reasons.add("nearby")
            score = max(
                1.0 if "object" in reasons else 0.0,
                0.98 if "experience" in reasons else 0.0,
                0.86 if "episode" in reasons else 0.0,
                0.82 if phrase else 0.0,
                0.80 if lexical and overlap >= 0.65 else 0.0,
                min(similar, 0.96),
            )
            pairs.append((left, right, tuple(sorted(reasons)), score))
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
