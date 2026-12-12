"""Memory retrieval API routes."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import HTTPException, status

from magi.memory.evidence.recall import is_conversation_only
from magi.memory.hybrid_retrieval import build_query
from magi.memory.l2.assertion_display import decorate_assertion_display
from magi.identity import CANONICAL_LOCAL_USER as DEFAULT_USER_ID

from . import dependencies
from .helpers import memory_t
from .router import memory_router
from .schemas import RetrievalRequest


@memory_router.post("/search")
async def search_memory(request: RetrievalRequest):
    retrieval_service = dependencies._resolve_hybrid_retrieval_service()
    if retrieval_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t(
                "memory.errors.hybrid_retrieval_uninitialized",
                "Hybrid retrieval service not initialized",
            ),
        )

    payload = await retrieval_service.query(
        build_query(
            query=request.query,
            user_id=request.user_id or DEFAULT_USER_ID,
            session_id=request.session_id,
            time_range=request.time_range,
            query_mode=request.query_mode,
            source_filters=request.source_filters,
            domain_filters=request.domain_filters,
            limit=request.limit,
            include_conversation=request.include_conversation,
            archive_cursor=request.archive_cursor,
        )
    )
    response = asdict(payload)
    for event in response.get("l1_events", []):
        if is_conversation_only(event):
            event["conversation_only"] = True
    memory = dependencies._resolve_unified_memory()
    l2 = getattr(memory, "l2", None)
    locations = [
        (group, index)
        for group, items in response.items() if isinstance(items, list)
        for index, item in enumerate(items)
        if isinstance(item, dict) and (group == "l2_assertions" or "assertion_id" in item)
    ]
    facts = await decorate_assertion_display(
        getattr(l2, "db_path", None), [response[group][index] for group, index in locations]
    )
    for (group, index), fact in zip(locations, facts, strict=True):
        response[group][index] = fact
    return response
