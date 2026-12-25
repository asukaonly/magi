"""L1 event memory retrieval handler."""

from __future__ import annotations

import logging
from typing import Any, Optional

from .candidate_pool import review_candidates
from .handler_base import rrf_fuse
from .l1_execution import L1ExecutionMixin
from .l1_graph_spreading import L1GraphSpreadingMixin
from .l1_paths import L1SearchPathMixin, search_scope
from .vector_window import L1VectorWindow
from .models import IntentDecision, L1Conditions, RetrievalConfig, RetrievalQuery, TimeRange
from .planned_mentions import prior_dated_statements
from .retained_scope import RetainedSourceScope
from .protocols import L1StoreProtocol

logger = logging.getLogger(__name__)


class L1Handler(L1ExecutionMixin):
    """Execute L1 event store queries with triple-path RRF fusion."""

    layer_name = "L1"

    def __init__(
        self,
        l1_store: L1StoreProtocol,
        config: Optional[RetrievalConfig] = None,
        *,
        l2_store: Any = None,
        l1_retrieval_scopes: list[str] | None = None,
        retained_scope: RetainedSourceScope | None = None,
    ) -> None:
        super().__init__(l1_store, config)
        self._l2_store = l2_store
        self._retained_scope = retained_scope
        self._l1_retrieval_scopes = (
            list(l1_retrieval_scopes) if l1_retrieval_scopes is not None else None
        )

    def with_config(self, config: RetrievalConfig) -> "L1Handler":
        """Return a new L1Handler sharing stores but with *config*."""
        return L1Handler(
            self._store,
            config,
            l2_store=self._l2_store,
            l1_retrieval_scopes=self._l1_retrieval_scopes,
            retained_scope=self._retained_scope,
        )

    async def literal_originals(
        self, request: RetrievalQuery, time_range: TimeRange | None,
    ) -> list[dict[str, Any]]:
        """Find a bounded window of originals without vectors or learned reranking."""
        conditions = L1Conditions(
            content_query=request.query, source_filters=request.source_filters,
            domain_filters=request.domain_filters, context_scope=request.context_scope,
        )
        scope = search_scope(conditions, time_range, request.session_id, request.user_id, self._l1_retrieval_scopes)
        page_size = 32
        needle = request.query.strip().casefold()

        def matches(row: dict[str, Any]) -> bool:
            return (
                self._allows_original(row)
                and (not scope["domain_filters"] or row.get("memory_domain") in scope["domain_filters"])
                and needle in str(row.get("content") or "").casefold()
            )

        # A new library often fits in one page. Reading that page first avoids
        # cold tokenizer initialization and also covers unindexed short text.
        recent = await self._store.query_events(
            session_id=scope["session_id"], user_id=scope["user_id"], source_filters=scope["source_filters"],
            start_time=scope["time_start"], end_time=scope["time_end"],
            exclude_memory_domain=scope["exclude_domain"], l1_retrieval_scopes=scope["l1_retrieval_scopes"],
            limit=page_size, include_embedding_fields=False,
        )
        hits = [row for row in recent if matches(row)]
        if hits or len(recent) < page_size:
            return hits

        # Filter after one strict page. Authorization-driven refill and broader
        # lexical fallback belong to the full search running alongside us.
        ranked = await self._store.bm25_search(request.query, limit=page_size, strict=True, scope=scope)
        keys = list(dict.fromkeys(key for key, _ in ranked))
        rows = await self._store.fetch_events(keys, **scope) if keys else []
        by_id = {row["event_id"]: row for row in rows if matches(row)}
        return [by_id[key] for key in keys if key in by_id]

    async def covers_literal_scope(
        self, request: RetrievalQuery, window: TimeRange | None, candidates: list[dict[str, Any]],
    ) -> bool:
        """Prove that another active L1 plan cannot contribute a different original."""
        needle = request.query.strip().casefold()
        if not needle or not candidates or self._retained_scope is not None:
            return False
        ids = {
            row["event_id"] for row in candidates
            if row.get("event_id") and needle in str(row.get("content") or "").casefold()
        }
        if not ids or len(ids) > min(request.limit, 5):
            return False
        # Read at most one extra row, without a keyword or an inferred intent
        # filter. This is a superset of the scope available to the expander.
        try:
            page = await self._store.query_events(
                session_id=request.session_id, user_id=request.user_id, source_filters=request.source_filters or None,
                start_time=window.start if window else None, end_time=window.event_end if window else None,
                l1_retrieval_scopes=self._l1_retrieval_scopes, limit=len(ids) + 1,
                include_embedding_fields=False,
            )
        except Exception as exc:
            logger.debug("Cannot establish active coverage: %s", type(exc).__name__)
            return False
        return len(page) == len(ids) and {row.get("event_id") for row in page} == ids

    async def prior_plan_candidates(
        self, request: RetrievalQuery, decision: IntentDecision,
    ) -> list[dict[str, Any]]:
        """Limit an alternate time axis to visible, fact-authoritative user messages."""
        if self._retained_scope or "fact_authoritative" not in (self._l1_retrieval_scopes or ()):
            return []
        return await prior_dated_statements(self._store, request, decision)

    async def rank_archived_originals(
        self, events: list[dict[str, Any]], *, query: str, vectors: L1VectorWindow | None,
    ) -> list[dict[str, Any]]:
        """Score retained originals with the L1 ranker used for active evidence."""
        events = [row for row in events if self._allows_original(row)]
        cfg = self._config
        fused = {}
        if vectors and vectors.distances and cfg.rrf_weight_vector > 0:
            eligible = {row["event_id"] for row in events}
            path = [key for key in vectors.distances if key in eligible]
            fused = dict(rrf_fuse([path], [cfg.rrf_weight_vector], k=cfg.rrf_k))
            if self.layer_name in cfg.reranker_layers:
                debug = {"paths": {"vector": path}, "weights": {"vector": cfg.rrf_weight_vector}}
                events = review_candidates(events, debug, max(1, cfg.reranker_top_k))
        return await self._reranker.rerank(
            layer=self.layer_name, results=events, query=query, fused_scores=fused,
            l1_vectors=vectors if fused else None,
        )

    def with_retained_scope(self, scope: RetainedSourceScope) -> "L1Handler":
        """Bind exact ownership to this query without changing shared handlers."""
        return L1Handler(
            self._store, self._config, l1_retrieval_scopes=self._l1_retrieval_scopes, retained_scope=scope,
        )

    def with_l1_retrieval_scopes(self, scopes: list[str] | None) -> "L1Handler":
        """Return a new L1Handler that constrains L1 evidence scopes."""
        return L1Handler(
            self._store,
            self._config,
            l2_store=self._l2_store,
            l1_retrieval_scopes=scopes,
            retained_scope=self._retained_scope,
        )


__all__ = [
    "L1Handler",
    "L1ExecutionMixin",
    "L1GraphSpreadingMixin",
    "L1SearchPathMixin",
]
