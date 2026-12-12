"""L1 event memory retrieval handler."""

from __future__ import annotations

from typing import Any, Optional

from .handler_base import RRFSearchHandler
from .l1_execution import L1ExecutionMixin
from .l1_graph_spreading import L1GraphSpreadingMixin
from .l1_paths import L1SearchPathMixin
from .models import RetrievalConfig
from .retained_scope import RetainedSourceScope
from .protocols import L1StoreProtocol


class L1Handler(
    L1ExecutionMixin,
    L1GraphSpreadingMixin,
    L1SearchPathMixin,
    RRFSearchHandler,
):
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

    async def rank_archived_originals(
        self, events: list[dict[str, Any]], *, query: str,
    ) -> list[dict[str, Any]]:
        """Score retained originals with the L1 ranker used for active evidence."""
        if self._retained_scope:
            events = [row for row in events if self._retained_scope.allows(row)]
        return await self._reranker.rerank(layer=self.layer_name, results=events, query=query, fused_scores={})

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
