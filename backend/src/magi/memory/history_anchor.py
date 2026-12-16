"""Explicit one-hop discovery from a selected original, independent of query ranking."""
from __future__ import annotations

import asyncio
from array import array
from dataclasses import dataclass, field
from heapq import nlargest

import numpy as np

from .history_index import link_blocks
from .history_links import LinkBlock, score_candidates
from .history_link_vectors import AnchorVectors
from .history_ranking import Ranked
from .history_scan import HistoryScan
from .history_signals import (
    NEIGHBOR_LIMIT, Pair, Similarities, Vectors, _neighbor_cutoff, _reading_page, describe, linked_pairs, read_vectors,
)
from .l1.embeddings.search import HistoryVectorSession
from .history_relations import AnchorRelations
from .personal_history import Event


def _matches(pairs: list[Pair]) -> Ranked:
    """Keep a busy activity window from crowding out other connections."""
    direct: Ranked = []
    context: Ranked = []
    clues: Ranked = []
    for _, key, reasons, _ in pairs:
        if "possible" in reasons:
            clues.append((key, reasons))
        elif "episode" in reasons and set(reasons) <= {"episode", "nearby", "semantic"}:
            context.append((key, reasons))
        else:
            direct.append((key, reasons))
    return direct + context[:3] + clues[:5]


def _reverse_scores(
    batch: Vectors, targets: Vectors, populations: dict[str, array],
) -> None:
    vectors = Similarities.build({**batch, **targets})
    for key in targets:
        scores = vectors.scores(key)
        populations[key].extend(scores[k] for k in batch if k != key and k in scores)


@dataclass(slots=True)
class _Neighbors:
    """Only scores above the global order statistic can require a reverse pass."""

    population: array = field(default_factory=lambda: array("f"))
    top: dict[str, float] = field(default_factory=dict)

    def add(self, vectors: Similarities, origin: str) -> None:
        self.add_scores(vectors.scores(origin), origin)

    def add_scores(self, scores: dict[str, float], origin: str) -> None:
        scores = scores.copy()
        scores.pop(origin, None)
        self.population.extend(scores.values())
        scores.update(self.top)
        self.top = {key: scores[key] for key in nlargest(NEIGHBOR_LIMIT, scores, key=scores.__getitem__)}

    def leaders(self) -> dict[str, float]:
        cutoff = _neighbor_cutoff(np.frombuffer(self.population, dtype=np.float32))
        return {key: score for key, score in self.top.items() if score > cutoff}


async def _reciprocal(
    scan: HistoryScan, session: HistoryVectorSession, anchor: Event, neighbors: _Neighbors,
) -> list[Pair]:
    """Only verify the global leading neighbors, never independently per batch."""
    origin = anchor["event_id"]
    left = _reading_page(anchor)
    if not left:
        return []
    leaders = await asyncio.to_thread(neighbors.leaders)
    if not leaders:
        return []
    rows = await scan.history.originals(list(leaders), include_archived=scan.archived)
    candidates = [
        row for row in rows if (right := _reading_page(row))
        and left[:3] == right[:3] and left[3] != right[3]
    ]
    if not candidates:
        return []
    targets, _, _ = await read_vectors(scan.history, candidates, session=session)
    if not targets:
        return []
    populations = {key: array("f") for key in targets}
    async for page in scan.batches(origin):
        batch, _, _ = await read_vectors(scan.history, page, session=session)
        await asyncio.to_thread(_reverse_scores, batch, targets, populations)
    result: list[Pair] = []
    for key, population in populations.items():
        if len(population) != len(neighbors.population):
            continue
        if leaders[key] > await asyncio.to_thread(_neighbor_cutoff, np.frombuffer(population, dtype=np.float32)):
            result.append((origin, key, ("possible", "semantic"), leaders[key]))
    return result


async def related_to(
    scan: HistoryScan, session: HistoryVectorSession, anchor: Event, limit: int,
) -> tuple[Ranked, set[str]]:
    """Compare an original against every governed page, then merge across page boundaries."""
    origin = anchor["event_id"]
    coverage: set[str] = set()
    pairs: dict[str, Pair] = {}
    neighbors = _Neighbors() if _reading_page(anchor) else None
    relations = await AnchorRelations.load(scan, anchor)
    probe, words = describe(anchor)
    query = None
    async for page in link_blocks(scan):
        if isinstance(page, LinkBlock):
            if query is None:
                query = await AnchorVectors.load(scan, session, anchor)
            ids = [row.key for row in page.records]
            if not anchor.get("archived") and origin not in ids:
                ids.append(origin)
            links = await relations.links(ids)
            selected = await asyncio.to_thread(page.candidates, probe, words, links)
            candidates = None if neighbors else [row.key for row, _, _ in selected]
            scores, state = await query.score(scan, session, page, candidates)
            if neighbors:
                await asyncio.to_thread(neighbors.add_scores, scores, origin)
            edges = await asyncio.to_thread(score_candidates, probe, selected, links, relations.rejected, scores)
        else:
            # Mixed archive and custom policy scopes require authoritative rows.
            rows = [anchor, *(row for row in page if row["event_id"] != origin)]
            links = await relations.links([r["event_id"] for r in rows if not r.get("archived")])
            raw, _, state = await read_vectors(scan.history, rows, session=session)
            vectors = await asyncio.to_thread(Similarities.build, raw)
            if neighbors:
                await asyncio.to_thread(neighbors.add, vectors, origin)
            edges = await asyncio.to_thread(
                linked_pairs, rows, links, vectors, anchors=[origin], unrelated=relations.rejected,
            )
        coverage.add(state)
        pairs.update((edge[1], edge) for edge in edges)
        # Only the best results in each display tier can reach the reader.
        if len(pairs) > limit * 2:
            ordered = sorted(pairs.values(), key=lambda edge: -edge[3])
            keep = dict(_matches(ordered)[:limit])
            pairs = {key: edge for key, edge in pairs.items() if key in keep}

    if neighbors and neighbors.top and not scan.partial:
        for edge in await _reciprocal(scan, session, anchor, neighbors):
            if tuple(sorted(edge[:2])) not in relations.rejected:
                pairs.setdefault(edge[1], edge)
    if query is not None:
        await query.verify(scan)
    await relations.verify()
    ranked = _matches(sorted(pairs.values(), key=lambda pair: -pair[3]))[:limit]
    return ranked, coverage
