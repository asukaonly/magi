"""Benchmark-facing reader that queries memory without chat rendering."""

from __future__ import annotations

from typing import Any

from ..hybrid_retrieval import build_query
from ..hybrid_retrieval.answerability import extract_query_tokens
from ..hybrid_retrieval.model_egress import apply_llm_egress_privacy
from ..hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .contracts import EvalMemoryQuery, EvalMemoryQueryResult, require_eval_timestamp
from .namespace import require_eval_namespace
from .trace import build_eval_query_result


class EvalMemoryReader:
    """Read memory through the retrieval layer using eval namespaces as scope."""

    def __init__(self, retrieval_service: Any, *, l1_store: Any | None = None) -> None:
        self._retrieval_service = retrieval_service
        self._l1_store = l1_store

    async def query_memory(
        self, query: EvalMemoryQuery, *, is_local_llm: bool | None = None
    ) -> EvalMemoryQueryResult:
        request = build_query(
            query=query.query,
            user_id=require_eval_namespace(query.namespace),
            reference_utc=require_eval_timestamp(query.query_timestamp) if query.query_timestamp is not None else None,
            query_mode=None if query.mode in {"auto", "l1_only"} else query.mode,
            limit=query.top_k,
            is_local_llm=is_local_llm,
        )
        if query.mode == "l1_only":
            payload = await self._query_l1_only(request)
        else:
            payload = await self._retrieval_service.query(request)
        return build_eval_query_result(payload)

    async def _query_l1_only(self, request: RetrievalQuery) -> RetrievalPayload:
        if self._l1_store is None:
            raise RuntimeError("L1 store is required for l1_only eval queries")

        events = await self._l1_store.query_events(
            user_id=request.user_id,
            limit=max(request.limit * 10, 50),
        )
        payload = apply_llm_egress_privacy(
            request=request,
            payload=RetrievalPayload(l1_events=events, trace={
                "intent_source": "eval_l1_only",
                "query_mode": "l1_only",
                "candidate_count": len(events),
            }),
        )
        terms = set(extract_query_tokens(request.query))
        ranked = [
            (len(terms.intersection(extract_query_tokens(row["content"]))), row)
            for row in payload.l1_events if row.get("event_id") and row.get("content")
        ]
        ranked.sort(key=lambda pair: (pair[0], pair[1]["timestamp"]), reverse=True)
        payload.l1_events = [
            {**event, "score": score, "metadata": {"retrieval_mode": "l1_only"}}
            for score, event in ranked[:request.limit] if score or not terms
        ]
        return payload
