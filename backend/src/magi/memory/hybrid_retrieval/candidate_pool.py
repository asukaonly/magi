"""Bounded multi-path candidate admission for L1 retrieval."""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def merge_reviewed_matches(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retain the best review of the same evidence across primary and expanded plans."""
    positions: dict[str, int] = {}
    merged: list[dict[str, Any]] = []
    for event in events:
        key = str(event.get("event_id") or "")
        if not key or key not in positions:
            if key:
                positions[key] = len(merged)
            merged.append(event)
            continue
        prior = merged[positions[key]]
        backend = event.get("reranker_backend")
        if backend not in {"heuristic", "cross_encoder"} or event.get("content") != prior.get("content"):
            continue
        if prior.get("reranker_backend") == "noop" or (
            backend == prior.get("reranker_backend")
            and float(event.get("retrieval_score") or 0) > float(prior.get("retrieval_score") or 0)
        ):
            # Never replace authority, correction labels, or original data with search output.
            fields = ("retrieval_score", "retrieval_trace", "reranker_backend", "reranker_score")
            merged[positions[key]] = {**prior, **{k: event[k] for k in fields if k in event}}
    return merged


def protected_head(
    ordered: list[str], paths: Mapping[str, Sequence[str]], weights: dict[str, float], size: int,
) -> list[str]:
    """Reserve a quarter of a full window per primary channel, filling the rest by RRF."""
    if len(ordered) <= size or size < 2:
        return ordered
    allowed = set(ordered)
    protected: set[str] = set()
    for name in ("vector", "bm25"):
        if weights.get(name, 0) <= 0:
            continue
        count = 0
        for candidate in paths.get(name, ()):
            if candidate in allowed:
                protected.add(candidate)
                count += 1
                if count >= max(1, size // 4):
                    break
    head = set(protected)
    for candidate in ordered:
        if len(head) >= size:
            break
        head.add(candidate)
    # RRF order remains the tie-breaker inside both partitions.
    return [key for key in ordered if key in head] + [key for key in ordered if key not in head]


def review_candidates(
    events: list[dict[str, Any]], path_debug: dict[str, Any], size: int,
) -> list[dict[str, Any]]:
    """Keep path positions relative to eligible results, even after source/time filtering."""
    paths, weights = path_debug["paths"], path_debug["weights"]
    by_id = {str(item["event_id"]): item for item in events}
    positions: dict[str, dict[str, int]] = {}
    for name, path in paths.items():
        if weights.get(name, 0) > 0:
            positions[name] = {
                key: rank for rank, key in enumerate((key for key in path if key in by_id), 1)
            }
    order = protected_head(list(by_id), paths, weights, size)
    return [
        {**by_id[key], "_path_ranks": {name: ranks[key] for name, ranks in positions.items() if key in ranks}}
        if index < size else by_id[key]
        for index, key in enumerate(order)
    ]


def prefer_qualified_lead(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one qualified clue ahead of undifferentiated vector neighbors.

    A singleton archive has no distance spread. Never manufacture a score
    for it or override independent evidence and cross-encoder decisions.
    """
    start = 0
    for index, event in enumerate(events):
        if event.get("reranker_backend") == "heuristic":
            if event.get("retrieval_source") == "archive_lead":
                if start == index or float(event.get("retrieval_score") or 0) <= 0:
                    break
                return events[:start] + [event] + events[start:index] + events[index + 1:]
            if (event.get("retrieval_trace") or {}).get("unseparated_neighbor"):
                continue
        start = index + 1
    return events
