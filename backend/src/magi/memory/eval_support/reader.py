"""Benchmark-facing reader that queries memory without chat rendering."""

from __future__ import annotations

from typing import Any

from ..hybrid_retrieval import build_query
from ..hybrid_retrieval.answerability import extract_query_tokens
from .contracts import EvalMemoryQuery, EvalMemoryQueryResult
from .trace import build_eval_hit, build_eval_query_result


class EvalMemoryReader:
    """Read memory through the retrieval layer using eval namespaces as scope."""

    def __init__(self, retrieval_service: Any, *, l1_store: Any | None = None) -> None:
        self._retrieval_service = retrieval_service
        self._l1_store = l1_store

    async def query_memory(
        self, query: EvalMemoryQuery, *, is_local_llm: bool | None = None
    ) -> EvalMemoryQueryResult:
        if query.mode == "l1_only":
            return await self._query_l1_only(query)

        request = build_query(
            query=query.query,
            user_id=query.namespace,
            session_id=None,
            reference_utc=query.query_timestamp,
            query_mode=None if query.mode == "auto" else query.mode,
            source_filters=[],
            domain_filters=[],
            limit=query.top_k,
            is_local_llm=is_local_llm,
        )
        payload = await self._retrieval_service.query(request)
        return build_eval_query_result(payload)

    async def _query_l1_only(self, query: EvalMemoryQuery) -> EvalMemoryQueryResult:
        if self._l1_store is None:
            raise RuntimeError("L1 store is required for l1_only eval queries")

        candidate_limit = max(int(query.top_k) * 10, 50)
        events = await self._l1_store.query_events(
            user_id=query.namespace,
            limit=candidate_limit,
        )
        terms = set(extract_query_tokens(query.query))
        ranked = [
            (len(terms.intersection(extract_query_tokens(row["content"]))), row)
            for row in events if row.get("event_id") and row.get("content")
        ]
        ranked.sort(key=lambda pair: (pair[0], pair[1]["timestamp"]), reverse=True)
        hits = [
            build_eval_hit({**event, "score": score, "metadata": {"retrieval_mode": "l1_only"}})
            for score, event in ranked[:query.top_k] if score or not terms
        ]
        return EvalMemoryQueryResult(
            hits=hits,
            trace={
                "intent_source": "eval_l1_only",
                "query_mode": "l1_only",
                "candidate_count": len(events),
            },
        )
