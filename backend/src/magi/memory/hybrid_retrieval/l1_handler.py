"""L1 event memory retrieval handler."""

from __future__ import annotations

from typing import Any, Optional

from .candidate_pool import review_candidates
from .handler_base import rrf_fuse
from .l1_execution import L1ExecutionMixin
from .l1_graph_spreading import L1GraphSpreadingMixin
from .l1_paths import L1SearchPathMixin
from .vector_window import L1VectorWindow
from .models import IntentDecision, RetrievalConfig, RetrievalQuery
from .planned_mentions import prior_dated_statements
from .retained_scope import RetainedSourceScope
from .protocols import L1StoreProtocol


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
