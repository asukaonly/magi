"""Shared RRF fusion utilities for hybrid retrieval layer handlers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from copy import copy
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .models import RetrievalConfig, TimeRange
from .reranker import build_retrieval_reranker

logger = logging.getLogger(__name__)

Rows = list[dict[str, Any]]
SourceCheck = Callable[[Rows], Awaitable[Rows]]
Hydrate = Callable[[list[str]], Awaitable[Rows]]


def rrf_fuse(
    ranked_lists: Sequence[Sequence[str]],
    weights: Sequence[float],
    k: int = 60,
) -> List[Tuple[str, float]]:
    """Reciprocal Rank Fusion over multiple ranked ID lists.

    score(d) = sum(w_r / (k + rank_r(d)))

    where rank_r(d) is 1-based position in ranked list r.

    Returns (id, score) pairs sorted by descending score.
    """
    scores: Dict[str, float] = {}
    for ranked_ids, weight in zip(ranked_lists, weights, strict=True):
        for rank_1based, doc_id in enumerate(ranked_ids, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + weight / (k + rank_1based)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


class RRFSearchHandler:
    """Template for handlers that fuse BM25, vector, and keyword paths via RRF.

    Subclasses override the three search paths and the hydration step.
    """

    layer_name: str = "?"
    id_field: str
    _source_check: SourceCheck | None = None

    def __init__(self, store: Any, config: Optional[RetrievalConfig] = None) -> None:
        self._store = store
        self._config = config or RetrievalConfig()
        self._reranker = build_retrieval_reranker(self._config)

    @property
    def store(self) -> Any:
        """Read-only access to the underlying store instance."""
        return self._store

    def with_config(self, config: RetrievalConfig) -> "RRFSearchHandler":
        """Return a new handler sharing the same store but with *config*."""
        return self.__class__(self._store, config)

    def with_source_check(self, check: SourceCheck) -> "RRFSearchHandler":
        """Bind a request-local lineage verifier without mutating the shared handler."""
        handler = copy(self)
        handler._source_check = check
        return handler

    def _path_limit(self, limit: int) -> int:
        # Scoped paths read ranked IDs. The result budget applies only after
        # full source verification, so an excluded prefix cannot consume it.
        if self._source_check is not None:
            return -1
        return max(limit * self._config.rrf_over_fetch_multiplier, self._config.rrf_over_fetch_minimum)

    async def _verified_paths(
        self, paths: list[list[str]], hydrate: Hydrate, check: SourceCheck, limit: int
    ) -> list[list[str]]:
        """Fill each path with verified IDs, reading derivative bodies in bounded pages."""
        accepted: set[str] = set()
        checked: set[str] = set()
        filtered: list[list[str]] = []
        for path in paths:
            selected: list[str] = []
            for start in range(0, len(path), 64):
                batch = path[start:start + 64]
                pending = [key for key in batch if key not in checked]
                if pending:
                    verified = await check(await hydrate(pending))
                    checked.update(pending)
                    accepted.update(row[self.id_field] for row in verified)
                selected.extend(key for key in batch if key in accepted)
                if len(selected) >= limit:
                    break
            filtered.append(selected[:limit])
        return filtered

    async def _rrf_execute(
        self,
        *,
        content_query: str,
        limit: int,
        bm25_coro,
        vector_coro,
        keyword_coro,
        hydrate_coro_fn: Hydrate,
        time_range: Optional[TimeRange] = None,
        fetch_k_multiplier: float = 1.0,
        fused_score_adjuster: Optional[
            Callable[[List[Dict[str, Any]], Dict[str, float]], Dict[str, float]]
        ] = None,
    ) -> List[Dict[str, Any]]:
        """Shared RRF fusion skeleton used by all subclasses."""
        if not content_query:
            return []

        cfg = self._config
        base_fetch_k = max(limit * cfg.rrf_over_fetch_multiplier, cfg.rrf_over_fetch_minimum)
        fetch_k = max(base_fetch_k, int(round(base_fetch_k * max(fetch_k_multiplier, 1.0))))

        results_or_errors = await asyncio.gather(
            bm25_coro, vector_coro, keyword_coro, return_exceptions=True,
        )

        bm25_ids: List[str] = results_or_errors[0] if isinstance(results_or_errors[0], list) else []
        vec_ids: List[str] = results_or_errors[1] if isinstance(results_or_errors[1], list) else []
        kw_ids: List[str] = results_or_errors[2] if isinstance(results_or_errors[2], list) else []

        for i, res in enumerate(results_or_errors):
            if isinstance(res, BaseException):
                logger.warning("%s search path %d failed: %s", self.layer_name, i, res)

        if not bm25_ids and not vec_ids and not kw_ids:
            return []

        paths = [bm25_ids, vec_ids, kw_ids]
        if self._source_check is not None:
            paths = await self._verified_paths(paths, hydrate_coro_fn, self._source_check, base_fetch_k)
        fused = rrf_fuse(
            paths,
            [cfg.rrf_weight_bm25, cfg.rrf_weight_vector, cfg.rrf_weight_keyword],
            k=cfg.rrf_k,
        )

        top_ids = [doc_id for doc_id, _ in fused[:fetch_k]]
        if not top_ids:
            return []

        results = await hydrate_coro_fn(top_ids)
        if self._source_check is not None:
            results = await self._source_check(results)

        if time_range and results:
            results = self._filter_by_time(results, time_range)

        fused_scores = dict(fused)
        if fused_score_adjuster is not None and results:
            try:
                fused_scores = fused_score_adjuster(results, fused_scores)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(
                    "%s fused_score_adjuster failed: %s", self.layer_name, exc
                )

        reranked = await self._reranker.rerank(
            layer=self.layer_name,
            results=results,
            query=content_query,
            fused_scores=fused_scores,
        )
        return reranked[:limit]

    @staticmethod
    def _filter_by_time(
        results: List[Dict[str, Any]],
        time_range: TimeRange,
    ) -> List[Dict[str, Any]]:
        """Default time-range filter using timestamp/created_at."""
        filtered = []
        for result in results:
            timestamp = result.get("timestamp") or result.get("created_at")
            if timestamp is None:
                filtered.append(result)
                continue
            if time_range.start and timestamp < time_range.start:
                continue
            if time_range.end and timestamp > time_range.end:
                continue
            filtered.append(result)
        return filtered


__all__ = ["RRFSearchHandler", "rrf_fuse"]
